from __future__ import annotations

import sys

import pytest

from wakivo import gui
from wakivo.backends import BackendError, Wants

from .gui_helpers import CountingIcon, wait_until
from .test_session import FakeBackend

# Skipped before pystray is imported at all: on a headless Linux runner it
# raises Xlib.error.DisplayNameError while selecting a backend, which
# importorskip does not catch, and collection fails outright.
if sys.platform not in gui.SUPPORTED_PLATFORMS:
    pytest.skip("the tray front end targets macOS and Windows", allow_module_level=True)

pystray = pytest.importorskip("pystray", reason="the GUI extra is not installed")

from wakivo.gui import icon  # noqa: E402  -- needs the extra imported above
from wakivo.gui.app import DURATIONS  # noqa: E402

@pytest.fixture
def app(request, monkeypatch):
    from wakivo.gui.app import TrayApp

    monkeypatch.setattr(pystray, "Icon", CountingIcon)
    tray = TrayApp(backend=FakeBackend(), name=f"wakivo-{request.node.name}")
    yield tray
    tray._controller.stop()
    wait_until(lambda: True)


def colours(image) -> list[tuple[int, tuple[int, int, int, int]]]:
    return image.getcolors(1 << 24) or []


@pytest.mark.parametrize("ink", [(0, 0, 0, 255), (255, 255, 255, 255)])
def test_the_icon_is_drawn_in_solid_ink(ink) -> None:
    # It was mid grey once, to survive both light and dark bars, and looked
    # washed out on each. macOS gets a template image and Windows picks a
    # colour from the taskbar theme, so neither has to be a compromise now.
    opaque = {rgba[:3] for _, rgba in colours(icon.render(True, ink=ink)) if rgba[3] > 200}
    assert opaque == {ink[:3]}


def test_the_two_icon_states_are_distinguishable() -> None:
    def coverage(image) -> int:
        return sum(count for count, rgba in colours(image) if rgba[3] > 128)

    idle, holding = icon.render(False), icon.render(True)
    assert idle.tobytes() != holding.tobytes()
    # The filled cup must be the *active* one; inverted, the tray would lie.
    assert coverage(holding) > coverage(idle)


def test_macos_draws_black_and_lets_the_system_recolour_it() -> None:
    from wakivo.gui.app import _ink
    from wakivo.gui.icon import BLACK, WHITE

    if sys.platform == "darwin":
        assert _ink() == BLACK
    else:
        assert _ink() in (BLACK, WHITE)


@pytest.mark.skipif(sys.platform != "darwin", reason="native macOS symbols")
def test_macos_uses_distinct_native_template_symbols() -> None:
    from wakivo.gui.icon import render_macos

    idle, active = render_macos(False), render_macos(True)
    for image in (idle, active):
        assert image is not None
        assert any(rep.className() == "NSSymbolImageRep" for rep in image.representations())
        assert image.isTemplate()
        assert 0 < image.size().width <= 24
        assert 0 < image.size().height <= 24
    assert bytes(idle.TIFFRepresentation()) != bytes(active.TIFFRepresentation())


@pytest.mark.skipif(sys.platform != "darwin", reason="native macOS symbols")
def test_native_image_reaches_the_status_button(app) -> None:
    from types import SimpleNamespace

    images = []
    button = SimpleNamespace(setImage_=images.append)
    app._icon._status_item = SimpleNamespace(button=lambda: button)
    app._icon._icon_image = None
    app._refresh()
    assert any(rep.className() == "NSSymbolImageRep" for rep in images[-1].representations())
    assert app._icon._icon_image is images[-1]
    idle = bytes(images[-1].TIFFRepresentation())
    app._hold_open_ended()
    assert images[-1].isTemplate()
    assert bytes(images[-1].TIFFRepresentation()) != idle


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS raster fallback")
def test_missing_symbol_keeps_the_raster_template(app, monkeypatch) -> None:
    from types import SimpleNamespace

    templates = []
    app._icon._status_item = SimpleNamespace()
    app._icon._icon_image = SimpleNamespace(setTemplate_=templates.append)
    monkeypatch.setattr(icon, "render_macos", lambda active: None)
    app._mark_template_image()
    assert templates == [True]


def test_menu_offers_only_the_two_modes(app) -> None:
    # The whole premise of the GUI is that it stays small. Anyone needing to
    # scope a hold to a process is served by the CLI.
    labels = [str(entry).splitlines()[0] for entry in app._build_menu()]
    assert "Keep awake without a timer" in labels
    assert any(label.startswith("Choose a timer") for label in labels)
    assert not any("pid" in label.lower() or "process" in label.lower() for label in labels)


def test_status_text_tracks_the_hold(app) -> None:
    assert "Idle" in app._status_text()

    app._hold_open_ended()
    assert app._status_text() == "Awake until you end the session"

    app._stop()
    assert "Idle" in app._status_text()


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (2 * 60 * 60, "Awake, 2h left"),
        (90 * 60, "Awake, 1h 30m left"),
        (15 * 60, "Awake, 15m left"),
    ],
)
def test_a_duration_shows_a_countdown(app, seconds: int, expected: str) -> None:
    # Coarse on purpose: the menu refreshes every 30s, so a seconds counter
    # would be stale for most of the time it is visible.
    app._hold_for(seconds)()
    assert app._status_text() == expected


def test_picking_a_duration_replaces_a_running_hold(app) -> None:
    backend = app._controller._backend

    app._hold_open_ended()
    app._hold_for(900)()

    assert backend.calls == ["acquire", "release", "acquire"]
    assert backend.held


def test_the_display_option_reads_as_a_modifier(app) -> None:
    # It changes nothing until a hold starts, so the label must not present
    # itself as a live state.
    labels = [str(entry).splitlines()[0] for entry in app._build_menu()]
    display = next(label for label in labels if "display" in label.lower())
    assert display.lower().startswith("also")


def test_keep_display_applies_to_the_hold_already_running(app) -> None:
    backend = app._controller._backend

    app._hold_open_ended()
    assert backend.wants[-1] == Wants(system=True, display=False)

    app._toggle_display()
    assert app._keep_display
    assert backend.wants[-1] == Wants(system=True, display=True)


def test_toggling_display_while_idle_takes_no_hold(app) -> None:
    backend = app._controller._backend
    app._toggle_display()
    assert app._keep_display
    assert backend.calls == []


def test_a_refused_backend_is_reported_in_the_menu(app) -> None:
    def refuse(wants, reason):
        raise BackendError("polkit said no")

    app._controller._backend.acquire = refuse
    app._hold_open_ended()

    assert "Failed" in app._status_text()
    assert "polkit said no" in app._status_text()
    assert not app._controller.status().active


def test_an_expired_timer_returns_the_menu_to_idle(app) -> None:
    app._hold_for(1)()
    app._controller._trigger.cancel()
    assert wait_until(lambda: "Idle" in app._status_text())


def test_quit_releases_the_hold(app) -> None:
    backend = app._controller._backend
    app._hold_open_ended()
    app._icon.stop = lambda: None
    app._quit()
    assert not backend.held


def marks(app) -> dict[str, bool]:
    """Which mutually-exclusive entries currently show as selected."""

    def walk(entries) -> dict[str, bool]:
        found: dict[str, bool] = {}
        for entry in entries:
            if entry.submenu is not None:
                found.update(walk(entry.submenu))
            elif entry.radio:
                found[str(entry).splitlines()[0]] = bool(entry.checked)
        return found

    return walk(list(app._build_menu()))


def test_nothing_is_marked_while_idle(app) -> None:
    assert not any(marks(app).values())


def test_the_running_duration_is_marked(app) -> None:
    app._hold_for(60 * 60)()
    assert marks(app)["1 hour"]
    assert not marks(app)["2 hours"]
    assert not marks(app)["Keep awake without a timer"]


def test_the_mark_moves_when_the_duration_changes(app) -> None:
    app._hold_for(60 * 60)()
    app._hold_for(2 * 60 * 60)()

    current = marks(app)
    assert current["2 hours"]
    assert not current["1 hour"]


def test_an_open_ended_hold_marks_its_own_entry(app) -> None:
    app._hold_open_ended()
    current = marks(app)
    assert current["Keep awake without a timer"]
    assert not any(current[label] for label, _ in DURATIONS)


def test_stopping_clears_the_mark(app) -> None:
    app._hold_for(900)()
    app._stop()
    assert not any(marks(app).values())


def test_an_expired_hold_clears_the_mark(app) -> None:
    app._hold_for(1)()
    app._controller._trigger.cancel()
    assert wait_until(lambda: not any(marks(app).values()))


def test_toggling_the_display_keeps_the_mark(app) -> None:
    # It re-takes the same hold, so the marked entry must not move.
    app._hold_for(2 * 60 * 60)()
    app._toggle_display()
    assert marks(app)["2 hours"]


def test_the_app_icon_is_visually_centred() -> None:
    # It is composited by ink bounds rather than canvas, because the glyph is
    # not centred within its own: the handle reaches right and the saucer sits
    # low. Invisible at 22px, obvious at the sizes a Dock or a README uses.
    from wakivo.gui.icon import APP_GROUND, render_app

    image = render_app(256)
    ink = [
        (x, y)
        for y in range(256)
        for x in range(256)
        if image.getpixel((x, y))[:3] != APP_GROUND[:3]
        and image.getpixel((x, y))[3] > 128
    ]
    xs, ys = [p[0] for p in ink], [p[1] for p in ink]
    centre_x = (min(xs) + max(xs)) / 2
    centre_y = (min(ys) + max(ys)) / 2
    assert abs(centre_x - 128) <= 2, f"horizontally off centre: {centre_x}"
    assert abs(centre_y - 128) <= 2, f"vertically off centre: {centre_y}"


def test_remote_timer_extends_without_releasing(app):
    assert "Awake" in app.remote("start 1h")
    assert "Awake" in app.remote("extend 15m")
    assert 4495 < app._controller.status().remaining <= 4500
    assert app._controller._backend.calls == ["acquire"]
    assert "Idle" in app.remote("stop")
    with pytest.raises(ValueError):
        app.remote("extend 1m")
    app._hold_open_ended()
    with pytest.raises(ValueError):
        app.remote("extend 1m")


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS socket")
def test_cli_socket_roundtrip(app, monkeypatch, capsys):
    import threading
    import tempfile
    from pathlib import Path
    from wakivo.cli import main
    from wakivo.gui import control

    with tempfile.TemporaryDirectory(dir="/tmp") as private:
        path = Path(private) / "gui.sock"
        monkeypatch.setattr(control, "endpoint", lambda: path)
        server = threading.Thread(target=control.serve, args=(app,), daemon=True)
        server.start()
        try:
            assert wait_until(path.exists)
            results = []
            def commands():
                for args in (["start", "2m"], ["extend", "1m"], ["status"], ["stop"]):
                    results.append(main(["gui", *args]))
            worker = threading.Thread(target=commands, daemon=True)
            worker.start()
            assert wait_until(lambda: not worker.is_alive())
            assert results == [0, 0, 0, 0]
            assert "3m left" in capsys.readouterr().out
        finally:
            app._stopping.set()
            server.join(timeout=3)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS dialogs")
def test_settings_and_custom_duration(app, monkeypatch, tmp_path):
    from wakivo.gui import dialogs, recovery
    import json

    def accept(title, message, fields, manage=None):
        result = {k: v for k, (_, v) in fields.items()}
        if "default" in result:
            result.update(default="2h", stop_at="15")
        else:
            result["duration"] = "1d 2h 3m"
        return result

    monkeypatch.setattr(dialogs, "dialog", accept)
    monkeypatch.setattr(recovery, "PREFS", tmp_path / "settings.json")
    app._settings()
    assert json.loads(recovery.PREFS.read_text())["policy"]["stop_at"] == 15
    assert set(json.loads(recovery.PREFS.read_text())) == {"default", "policy"}
    app._default()
    assert 7195 < app._controller.status().remaining <= 7200
    app._custom()
    assert 93775 < app._controller.status().remaining <= 93780


def test_remote_cannot_authorize_a_power_lease(app, monkeypatch):
    from wakivo.native import setup
    monkeypatch.setattr(setup, "status", lambda: setup.READY)
    from wakivo.gui.policy import Policy
    app.policy = Policy(closed=True)
    for command in ("start", "start 1m", "extend 1m"):
        with pytest.raises(ValueError, match="menu bar"):
            app.remote(command)
    assert not app._is_active()
    app._hold_for(60)()
    assert "Keep the lid open" in app.remote("status")
    with pytest.raises(ValueError, match="menu bar"):
        app.remote("stop")
    assert app._is_active()
    app._stop()
    assert not app._is_active()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS menu")
def test_glass_timer_needs_a_live_display_hold(app, monkeypatch):
    from wakivo.gui import saver
    opened = []
    monkeypatch.setattr(saver, "show", opened.append)
    app._show_saver()
    app._hold_for(3600)()
    app._show_saver()
    assert not opened
    app._toggle_display()
    app._show_saver()
    assert opened == [app._controller]
    before = app._controller.status()
    assert saver.clock_text(before, before.generation) == "1:00:00"
    app._hold_for(60)()
    assert saver.clock_text(app._controller.status(), before.generation) is None
    app._hold_open_ended()
    app._show_saver()
    assert len(opened) == 2


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS settings")
def test_settings_readable_defaults(app, monkeypatch):
    from wakivo.gui import dialogs
    from wakivo.gui.policy import Policy

    def accept(title, message, fields, manage=None):
        values = {key: value for key, (_, value) in fields.items()}
        assert values["default"] == "1h 1m 1s"
        assert values["eco_at"] == values["stop_at"] == ""
        return values

    monkeypatch.setattr(dialogs, "dialog", accept)
    for policy in (Policy(), Policy(closed=True)):
        assert dialogs.preferences(3661, policy) == (3661, policy)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS timer")
def test_cover_stays_after_stop_and_cleans_up_observer(app, monkeypatch):
    from wakivo.gui import saver
    app._toggle_display()
    app._hold_for(600)()
    options = []
    cover = saver.Cover(app._controller)
    monkeypatch.setattr(cover, "rebuild", lambda note: None)
    monkeypatch.setattr(saver.A, "NSApplication", type("App", (), {
        "sharedApplication": lambda: type("Stub", (), {
            "activateIgnoringOtherApps_": lambda self, flag: None,
            "presentationOptions": lambda self: 0,
            "setPresentationOptions_": lambda self, flags: options.append(flags)})()}))
    try:
        cover.start()
        assert cover.clock.isValid()
        app._stop()
        cover.tick(None)
        assert cover.clock.isValid()
        assert cover.value() is None
    finally:
        cover.dismiss()
    assert cover.clock is None and cover.observer is None
    assert options[0] and options[-1] == 0


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Glass clock")
def test_indefinite_clock_counts_from_session_start(app, monkeypatch):
    from wakivo.gui import saver
    from types import SimpleNamespace
    app._toggle_display()
    app._hold_open_ended()
    start = app._controller.status().started_at
    monkeypatch.setattr(saver, "time", SimpleNamespace(monotonic=lambda: start + 3661.9))
    cover = saver.Cover(app._controller)
    assert cover.elapsed and cover.value() == "1:01:01"
    app._stop()
    assert cover.value() is None


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS secure session")
def test_secure_mode_locks_only_on_explicit_action(app, monkeypatch):
    from wakivo.gui import mac
    locks = []
    monkeypatch.setattr(mac, "lock_screen", lambda: locks.append(True))
    app._secure()
    app._hold_open_ended()
    assert not locks
    app._secure()
    assert locks == [True] and app._is_active()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS helper menu")
def test_power_tab_button_routes_to_helper(app, monkeypatch):
    from wakivo.gui import dialogs, helper
    from AppKit import NSApplication, NSButton
    NSApplication.sharedApplication()
    calls = []
    def manage(active):
        calls.append(active())
        assert app._managing
        with pytest.raises(ValueError, match="setup"):
            app.remote("start")
    def inspect(title, message, fields, callback):
        target = dialogs.WakivoHelperAction.alloc().init()
        target.callback = callback
        tabs = dialogs.settings_tabs(fields, {}, target)
        view = tabs.tabViewItems()[2].view()
        button, = [v for v in view.subviews() if isinstance(v, NSButton)
                   and v.title() == "Closed-Lid & Battery Saver Setup…"]
        button.performClick_(None)
    monkeypatch.setattr(helper, "manage", manage)
    monkeypatch.setattr(dialogs, "dialog", inspect)
    app._settings()
    assert calls == [False] and not app._managing and not app._is_active()


@pytest.mark.skipif(sys.platform != "darwin", reason="native Glass exit")
@pytest.mark.parametrize("method", ["escape", "button", "click", "card"])
def test_glass_exit_closes_all_windows_without_lock(app, monkeypatch, method):
    from types import SimpleNamespace
    from wakivo.gui import mac, saver
    screen = saver.A.NSScreen.mainScreen()
    if not screen:
        pytest.skip("No screen")
    monkeypatch.setattr(mac, "lock_screen", lambda: pytest.fail("Unexpected lock"))
    app._toggle_display()
    app._hold_open_ended()
    cover = saver.Cover(app._controller)
    cover.windows = [saver.build_window(screen, cover) for _ in range(2)]
    window = cover.windows[1]
    assert window.level() == saver.A.NSNormalWindowLevel and window.isOpaque()
    assert window.frame() == screen.frame()
    cover.tick(None)
    if method == "escape":
        window.keyDown_(SimpleNamespace(keyCode=lambda: 53))
    elif method == "click":
        window.mouseDown_(None)
    elif method == "card":
        view = window.contentView()
        origin = window.card.frame().origin
        hit = view.hitTest_((origin.x + 210, origin.y + 100))
        assert hit == view
        hit.mouseDown_(None)
    else:
        button, = [v for v in window.contentView().subviews() if isinstance(v, saver.A.NSButton)]
        button.performClick_(None)
    assert not cover.windows and app._is_active()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS timer actions")
def test_menu_explains_timer_actions_and_prerequisites(app):
    assert app._timer_label() == "Keep awake for 1h"
    assert "Start a session" in app._glass_label()
    app._hold_open_ended()
    assert "Switch to" in app._timer_label()
    assert "display on" in app._glass_label()
    app._toggle_display()
    assert "stopwatch" in app._glass_label()
    app._hold_for(900)()
    assert "Restart" in app._timer_label()
    assert "countdown" in app._glass_label()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS battery settings")
def test_battery_fields_accept_percent_and_explain_invalid_input(monkeypatch):
    from wakivo.gui import dialogs
    from wakivo.gui.policy import Policy

    def fill(title, message, fields, manage):
        return dict(default="1h", eco_at=entry, stop_at="10")

    monkeypatch.setattr(dialogs, "dialog", fill)
    entry = "40%"
    assert dialogs.preferences(3600, Policy())[1] == Policy(eco_at=40, stop_at=10)
    for entry in ("%", "101%", "no"):
        with pytest.raises(ValueError, match="0 to 100"):
            dialogs.preferences(3600, Policy())


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS settings")
def test_protected_settings_follow_helper_health(monkeypatch):
    from wakivo.gui import dialogs
    from wakivo.gui.policy import Policy
    from wakivo.native import setup
    dialogs.NSApplication.sharedApplication()
    def inspect(title, message, fields, callback):
        manager = dialogs.WakivoHelperAction.alloc().init()
        controls = {}
        tabs = dialogs.settings_tabs(fields, controls, manager)
        assert tabs.numberOfTabViewItems() == 4
        assert len(manager.rows) == 3
        for state in (None, setup.ABSENT, setup.READY, setup.BUSY, setup.PENDING, setup.UNKNOWN,
                      setup.READY, setup.ABSENT):
            manager.display(state)
            for key, field in controls.items():
                needs_helper = key in ("approval_hours", "closed", "eco_lid", "eco_at", "thermal")
                assert bool(field.isEnabled()) == (not needs_helper or state == setup.READY)
            if state == setup.READY:
                controls["closed"].setState_(1)
                controls["eco_at"].setStringValue_("35")
            if state == setup.ABSENT:
                assert all(b.title() == "Install Helper…" for _, b in manager.rows)
                assert not controls["closed"].state()
                assert not controls["eco_at"].stringValue()
                assert controls["stop_at"].stringValue() == "12"
    monkeypatch.setattr(dialogs, "dialog", inspect)
    dialogs.preferences(3600, Policy(stop_at=12))


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS settings")
def test_missing_helper_cannot_start_saved_closed_lid_session(app, monkeypatch):
    from wakivo.gui.policy import Policy
    from wakivo.native import setup
    monkeypatch.setattr(setup, "status", lambda: setup.ABSENT)
    app.policy = Policy(closed=True)
    app._default()
    assert not app._is_active()
    assert "Session not started" in app._status_text()
    app.policy = Policy(stop_at=10)
    app._default()
    assert app._is_active()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS popover")
def test_panel_allows_multiple_actions_without_closing(app):
    from wakivo.gui import panel
    from types import SimpleNamespace
    panel.A.NSApplication.sharedApplication()
    menu = app._panel = panel.WakivoPanel.alloc().init().configure(app)
    original = menu.popover
    assert original.contentSize().width > 0
    closes = []
    menu.popover = SimpleNamespace(performClose_=closes.append)
    menu.start.performClick_(None)
    assert app._is_active() and not menu.glass.isEnabled()
    menu.display.performClick_(None)
    assert app._controller.status().display and menu.glass.isEnabled()
    for seconds, button in menu.presets.items():
        app._hold_for(seconds)()
        assert button.fittingSize().width <= button.frame().size.width
    assert menu.end.fittingSize().width <= menu.end.frame().size.width
    menu.presets[900].performClick_(None)
    assert app._choice == 900 and "✓" in menu.presets[900].title()
    menu.custom.setStringValue_("bad")
    menu.custom_start.performClick_(None)
    assert "Enter a duration" in menu.note.stringValue() and app._choice == 900
    menu.custom.setStringValue_("35m")
    menu.custom_start.performClick_(None)
    assert app._choice == 2100 and app._controller.status().display
    menu.indefinite.performClick_(None)
    assert "stopwatch" in menu.glass.title()
    menu.end.performClick_(None)
    assert not app._is_active() and not closes
    menu.popover = original


@pytest.mark.skipif(sys.platform != "darwin", reason="AppKit settings refresh")
def test_settings_unlock_after_verified_install_without_reopening(monkeypatch):
    from types import SimpleNamespace
    from wakivo.gui import dialogs
    from wakivo.gui.policy import Policy
    from wakivo.native import setup
    state = [setup.ABSENT]
    monkeypatch.setattr(setup, "status", lambda: state[0])

    def inspect(title, message, fields, callback):
        manager = dialogs.WakivoHelperAction.alloc().init()
        manager.callback = lambda: state.__setitem__(0, setup.READY)
        controls = {}
        tabs = dialogs.settings_tabs(fields, controls, manager)

        def modal():
            assert wait_until(lambda: manager.state == setup.ABSENT)
            assert not controls["closed"].isEnabled()
            manager.rows[0][1].performClick_(None)
            assert wait_until(lambda: controls["closed"].isEnabled())
            assert controls["eco_at"].isEnabled()
            state[0] = setup.UNKNOWN
            manager.next_check = 0
            assert wait_until(lambda: not controls["closed"].isEnabled())
            assert controls["stop_at"].isEnabled()
            assert tabs.numberOfTabViewItems() == 4

        manager.present(SimpleNamespace(runModal=modal))

    dialogs.NSApplication.sharedApplication()
    monkeypatch.setattr(dialogs, "dialog", inspect)
    dialogs.preferences(3600, Policy())


def test_timer_label_preserves_seconds_and_protected_limit(app):
    from wakivo.gui.policy import Policy
    app.default = 90
    assert app._timer_label() == "Keep awake for 1m 30s"
    app._hold_open_ended()
    assert app._open_label() == "Keep awake without a timer"
    app.policy = Policy(thermal=True)
    assert "4h" in app._open_label() and "4h" in app._status_text()
    app._stop()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS menu and confirmation client")
def test_panel_timer_survives_native_session_and_expires_on_schedule(app, monkeypatch, tmp_path):
    import threading
    import time
    import platform
    from .gui_helpers import build_confirmation_probe
    from wakivo.gui import panel, power, recovery
    from wakivo.gui.policy import Policy, Reading
    from wakivo.native import setup

    monkeypatch.setattr(power, "CLIENT", str(build_confirmation_probe(tmp_path)))
    monkeypatch.setattr(setup, "status", lambda: setup.READY)
    monkeypatch.setattr(recovery, "JOURNAL", tmp_path / "journal")
    monkeypatch.setattr(recovery.mac, "sample", lambda p: Reading(False, 90, 0))
    monkeypatch.setattr(recovery.mac, "setting", lambda key: 1)
    monkeypatch.setattr(recovery.mac, "targets", lambda *args: {})
    monkeypatch.setattr("wakivo.gui.app.REFRESH_SECONDS", 0.05)
    app.policy = Policy(closed=True)
    panel.A.NSApplication.sharedApplication()
    menu = app._panel = panel.WakivoPanel.alloc().init().configure(app)
    release_times = []
    backend = app._controller._backend
    release = backend.release

    def record_release():
        release_times.append(time.monotonic())
        release()

    monkeypatch.setattr(backend, "release", record_release)
    monitor = recovery.Monitor(app)
    workers = [threading.Thread(target=fn, daemon=True) for fn in (monitor.run, app._tick)]
    for worker in workers:
        worker.start()
    try:
        # Exercise a longer countdown on the slower hosted Intel desktop.
        # Keep the production approval timeout and wait for actual expiry.
        seconds = 58 if platform.machine() == "x86_64" else 6
        menu.presets[900].performClick_(None)
        assert wait_until(lambda: app.power_ready and "left" in menu.status.stringValue(), timeout=60)
        first = monitor.lease.child
        assert first.poll() is None and app._choice == 900
        menu.custom.setStringValue_(f"{seconds}s")
        menu.custom_start.performClick_(None)
        started = app._controller.status().started_at
        assert wait_until(lambda: first.poll() == 0 and app.power_ready and app._choice == seconds, timeout=seconds)
        second = monitor.lease.child
        assert second is not first and second.poll() is None
        # Substring checks also match 52s, 42s, etc.
        assert wait_until(lambda: menu.status.stringValue() == "Awake, 2s left", timeout=seconds)
        assert 0 < app._controller.status().remaining <= 2.5
        assert app._controller._backend.held and second.poll() is None
        assert wait_until(lambda: "Idle" in menu.status.stringValue() and second.poll() == 0)
        assert len(release_times) == 2 and release_times[-1] - started >= seconds
        assert not app._controller._backend.held and app._choice is None
        assert not app._warning and not app._error
        assert all(t is threading.main_thread() for t in app._icon.update_threads)
        assert all(worker.is_alive() for worker in workers)
    finally:
        app._controller.stop()  # Cancel an outstanding dialog if an assertion failed.
        app._stopping.set()
        app.changed.set()
        for worker in workers:
            worker.join(timeout=5)
            assert not worker.is_alive()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS menu")
def test_rapid_panel_replacements_keep_latest_timer(app):
    import threading
    from wakivo.gui import panel

    panel.A.NSApplication.sharedApplication()
    menu = app._panel = panel.WakivoPanel.alloc().init().configure(app)
    for _ in range(10):
        menu.indefinite.performClick_(None)
        assert app._controller.status().remaining is None and app._is_active()
        for seconds, button in menu.presets.items():
            button.performClick_(None)
            assert app._choice == seconds and app._controller._backend.held
    assert wait_until(lambda: "4h left" in menu.status.stringValue())
    menu.end.performClick_(None)
    assert wait_until(lambda: "Idle" in menu.status.stringValue())
    assert not app._controller._backend.held
    assert all(t is threading.main_thread() for t in app._icon.update_threads)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS helper")
def test_approval_limit_only_applies_to_protected_sessions(app, monkeypatch):
    from wakivo.gui.policy import Policy
    from wakivo.native import setup
    app.policy = Policy(approval_hours=8)
    monkeypatch.setattr(setup, "status", lambda **kw: pytest.fail("ordinary session queried helper"))
    app._hold_open_ended()
    assert app._controller._trigger._timeout is None and "until" in app._status_text()
    app._stop()
    app.policy = Policy(thermal=True, approval_hours=8)
    monkeypatch.setattr(setup, "status", lambda required_hours: setup.UPGRADE)
    app._hold_open_ended()
    assert not app._is_active() and "Reinstall" in app._status_text()
    monkeypatch.setattr(setup, "status", lambda required_hours: setup.READY)
    app._hold_open_ended()
    assert app._controller._trigger._timeout == 28800
    assert "8h" in app._open_label() and "8h" in app._status_text()
    app._hold_for(40000)()
    assert 28790 < app._controller.status().remaining <= 28800
    app._hold_for(60)()
    assert 50 < app._controller.status().remaining <= 60


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS settings")
def test_approval_picker_round_trip(monkeypatch):
    from wakivo.gui import dialogs
    from wakivo.gui.policy import Policy
    from wakivo.native import setup
    dialogs.NSApplication.sharedApplication()
    class TestApprovalPickerAction(dialogs.WakivoHelperAction):
        @dialogs.objc.python_method
        def present(self, alert):
            self.display(setup.READY)
            picker = self.controls["approval_hours"]
            assert picker.numberOfItems() == 12 and picker.titleOfSelectedItem() == "4 hours"
            picker.selectItemAtIndex_(11)
            return dialogs.NSAlertFirstButtonReturn

    monkeypatch.setattr(dialogs, "WakivoHelperAction", TestApprovalPickerAction)
    monkeypatch.setattr(setup, "status", lambda **kw: setup.READY)
    assert dialogs.preferences(3600, Policy(), lambda: None)[1].approval_hours == 12


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS helper update prompt")
def test_startup_helper_reminder_waits_for_idle_and_runs_on_main_thread(app, monkeypatch):
    import threading
    from wakivo.gui import helper
    from wakivo.native import setup
    from AppKit import NSApplication
    NSApplication.sharedApplication()
    states = iter([setup.PENDING, setup.BUSY, setup.OUTDATED])
    prompts = []
    monkeypatch.setattr(setup, "status", lambda check_update: next(states))
    monkeypatch.setattr(helper, "offer_update", lambda active: prompts.append(
        (threading.current_thread(), app._managing, active())))
    app._check_helper_update = True
    app._hold_open_ended()
    app._check_installed_helper()
    app._stop()
    for _ in range(2):
        app._check_installed_helper()
        assert app._check_helper_update and not prompts
    worker = threading.Thread(target=app._check_installed_helper)
    worker.start()
    worker.join(timeout=3)
    assert wait_until(lambda: bool(prompts))
    assert prompts == [(threading.main_thread(), True, False)]
    assert not app._check_helper_update and not app._managing


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS helper footer")
def test_helper_notice_survives_later_and_clears_after_upgrade(app, monkeypatch):
    from wakivo.gui import helper, panel
    from wakivo.native import setup
    from wakivo.gui.policy import Policy
    panel.A.NSApplication.sharedApplication()
    app.policy = Policy(thermal=True, approval_hours=12)
    menu = app._panel = panel.WakivoPanel.alloc().init().configure(app)
    assert "without a timer" in menu.indefinite.title() and "12h" in menu.indefinite.title()
    assert menu.indefinite.fittingSize().width <= menu.indefinite.frame().size.width
    assert menu.update.isHidden()
    state = setup.OUTDATED
    prompts = []
    monkeypatch.setattr(setup, "status", lambda check_update: state)
    monkeypatch.setattr(helper, "offer_update", lambda active: prompts.append(active()))
    monkeypatch.setattr(app, "_refresh_helper_notice", lambda: app._check_installed_helper(False))
    app._check_installed_helper()
    assert prompts == [False] and not menu.update.isHidden()
    assert "Helper out of date" in menu.update.title()
    assert menu.update.fittingSize().width <= menu.update.frame().size.width
    menu.custom.setStringValue_("invalid")
    menu.start_custom()
    assert not menu.note.isHidden() and not menu.update.isHidden()
    app.warn("Check settings")
    assert not menu.note.isHidden() and menu.note.frame().origin.y >= 40
    for state in (setup.OUTDATED, setup.UNKNOWN, setup.PENDING, setup.BUSY):
        app._refresh_helper_notice()
        assert prompts == [False] and not menu.update.isHidden()
    state = setup.OUTDATED
    menu.update.performClick_(None)
    assert prompts == [False, False]
    app.policy = Policy()
    app._hold_open_ended()
    assert not menu.update.isEnabled() and not menu.update.isHidden()
    app._stop()
    for state in (setup.READY, setup.OUTDATED, setup.ABSENT):
        app._refresh_helper_notice()
        assert bool(menu.update.isHidden()) == (state != setup.OUTDATED)
    assert prompts == [False, False]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS helper reminders")
def test_no_update_prompt_or_footer_without_installed_helper(app, monkeypatch, tmp_path):
    from wakivo.gui import helper, panel
    from wakivo.native import setup

    monkeypatch.setattr(setup, "BASE", tmp_path / "missing-helper")
    monkeypatch.setattr(setup, "JOB", tmp_path / "missing-job.plist")
    monkeypatch.setattr(helper, "offer_update", lambda active: pytest.fail("unexpected prompt"))
    panel.A.NSApplication.sharedApplication()
    menu = app._panel = panel.WakivoPanel.alloc().init().configure(app)
    for startup in (True, False):
        app._check_installed_helper(prompt=startup)
        assert not app._helper_outdated and menu.update.isHidden()
