"""A menu-bar / tray front end, for people who would rather not use a shell.

Deliberately smaller than the CLI. Anyone who wants to bind a hold to a
specific process already knows what a PID is and is served by `wakivo --pid`;
everyone else wants two things -- keep this awake for a while, or keep it
awake until I say otherwise -- and a picker they do not have to understand.

No power logic lives here. The menu builds a Trigger and hands it to
HoldController, which is the same path the CLI takes to the same backends.
"""

from __future__ import annotations

import json
import sys
import threading
from contextlib import contextmanager

from ..backends import BackendError, Wants
from ..session import HoldController
from ..triggers import IndefiniteTrigger, TimerTrigger
from . import control, icon as artwork
from .policy import Policy, save
from .power import scope

DURATIONS: tuple[tuple[str, int], ...] = (
    ("15 minutes", 15 * 60),
    ("30 minutes", 30 * 60),
    ("1 hour", 60 * 60),
    ("2 hours", 2 * 60 * 60),
    ("4 hours", 4 * 60 * 60),
)

# Only the countdown needs this; a hold that is open-ended never changes text.
REFRESH_SECONDS = 30

# Which menu entry is marked as running. Durations identify themselves by their
# length, so this needs to be something no duration can equal.
OPEN_ENDED = "open-ended"


class TrayApp:
    def __init__(self, backend=None, name: str = "wakivo") -> None:
        import pystray

        self._pystray = pystray
        # backend is injectable so tests can drive the menu without touching
        # real power state.
        self.changed = threading.Event()
        self.default = 3600
        self._glass = None
        self._panel = None
        self._managing = False
        self._check_helper_update = False
        self._helper_outdated = False
        self._helper_probe = threading.Lock()
        self.policy = Policy()
        self._controller = HoldController(backend=backend, on_change=self._changed)
        self._keep_display = False
        self._choice: int | str | None = None
        self._warning = None
        self.power_ready = False
        self._error: str | None = None
        self._stopping = threading.Event()
        # What the tray is currently showing, so _refresh can skip work.
        self._shown_icon: tuple | None = None
        self._shown: tuple | None = None
        self._batching = 0
        # pystray's win32 backend derives a window class name from this plus
        # the object's address, and an Icon that never runs never unregisters
        # it. Two Icons in one process can then collide, so the name is
        # settable -- tests make one per case.
        self._icon = pystray.Icon(
            name,
            artwork.render(active=False),
            "wakivo",
            menu=self._build_menu(),
        )

    # -- menu ---------------------------------------------------------------

    def _build_menu(self):
        item = self._pystray.MenuItem
        menu = self._pystray.Menu

        # Marked rather than disabled. Extending a hold is a normal thing to
        # want, and greying the other durations out would make it a two-step
        # job -- stop, reopen, pick -- with the machine unprotected in between.
        # So they stay live, and the mark says which one is running.
        durations = menu(
            *(
                item(
                    label,
                    self._hold_for(seconds),
                    checked=lambda _, seconds=seconds: self._choice == seconds,
                    radio=True,
                )
                for label, seconds in DURATIONS
            )
        )

        extra, display, settings = [], [], []
        if sys.platform == "darwin":
            from .helper import SETUP_LABEL
            extra = [
                item(lambda _: self._timer_label(), self._default),
                item("Set a custom timer…", self._custom),
            ]
            display = [
                item("Lock Mac & Keep Awake", self._secure,
                     enabled=lambda _: self._is_active()),
                item(lambda _: self._glass_label(), self._show_saver,
                     enabled=lambda _: self._can_show_saver()),
            ]
            settings = [
                item("⚙  Session settings…", self._settings),
                item(SETUP_LABEL, self._helper),
                item("Check for app updates…", self._updates),
            ]
        return menu(
            item(lambda _: self._status_text(), None, enabled=False),
            menu.SEPARATOR,
            *extra,
            item(lambda _: self._warning or "Notice", None, enabled=False,
                 visible=lambda _: bool(self._warning)),
            item("Choose a timer", durations),
            item(
                lambda _: self._open_label(),
                self._hold_open_ended,
                checked=lambda _: self._choice == OPEN_ENDED,
                radio=True,
            ),
            item("End session", self._stop, enabled=lambda _: self._is_active()),
            menu.SEPARATOR,
            item(
                "Also keep the display on",
                self._toggle_display,
                checked=lambda _: self._keep_display,
            ),
            *display,
            menu.SEPARATOR,
            *settings,
            item("Quit Wakivo", self._quit),
        )

    def _timer_label(self):
        duration = control.readable(self.default)
        status = self._controller.status()
        if status.active:
            if status.remaining is None:
                return f"Switch to a {duration} timer"
            return f"Restart timer for {duration}"
        return f"Keep awake for {duration}"

    def _open_label(self):
        if scope(self.policy):
            return f"Keep awake without a timer · {self.policy.approval_hours}h max"
        return "Keep awake without a timer"

    def _glass_label(self):
        status = self._controller.status()
        if not status.active:
            return "Full-screen timer · Start a session first"
        if not status.display:
            return "Full-screen timer · Turn on “Also keep the display on”"
        if status.remaining is None:
            return "◴  Show full-screen stopwatch"
        return "◴  Show full-screen countdown"

    def _status_text(self) -> str:
        if self._error is not None:
            return self._error
        status = self._controller.status()
        if not status.active:
            return "Idle · No active session"
        if self.policy.closed and not self.power_ready:
            return "Keep the lid open while Wakivo checks sleep settings…"
        if status.remaining is not None:
            return f"Awake, {_humanize(status.remaining)} left"
        if scope(self.policy):
            return f"Awake without a timer · Up to {self.policy.approval_hours}h"
        return "Awake until you end the session"

    def _is_active(self) -> bool:
        return self._controller.status().active

    # -- actions ------------------------------------------------------------

    def _changed(self):
        if not self._is_active() or not self.policy.closed:
            self.power_ready = False
        self.changed.set()
        self._refresh()

    def warn(self, message):
        if _defer_to_main_thread(self.warn, message):
            return
        self._warning = message
        self._refresh()

    def remote(self, line):
        if scope(self.policy) and line.split() != ["status"]:
            raise ValueError("Manage protected sessions from the menu bar")
        match line.split():
            case ["status"]:
                pass
            case ["start"]:
                self._default()
            case ["start", value]:
                self._hold_for(control.duration(value))()
            case ["extend", value]:
                seconds = control.duration(value)
                self._controller.extend(seconds)
                self._choice = None
                self._refresh()
            case ["stop"]:
                self._stop()
            case _:
                raise ValueError("Use start [TIME], extend TIME, status or stop")
        if self._error:
            raise ValueError(self._error)
        result = self._status_text()
        if self._warning:
            result += f" ({self._warning})"
        return result

    def _default(self, icon=None, item=None):
        self._hold_for(self.default)()

    def _custom(self, icon=None, item=None):
        from . import dialogs
        try:
            seconds = dialogs.custom()
            if seconds:
                self._hold_for(seconds)()
        except ValueError as error:
            dialogs.dialog("Invalid duration", str(error))

    def _can_show_saver(self):
        status = self._controller.status()
        return status.active and status.display and status.remaining != 0

    def _secure(self, icon=None, item=None):
        if self._is_active():
            from . import mac, dialogs
            try:
                mac.lock_screen()
            except (OSError, AttributeError):
                dialogs.dialog("Could not lock your Mac", "Press Control + Command + Q to lock manually.")

    def _show_saver(self, icon=None, item=None):
        if self._can_show_saver():
            from . import saver
            if self._glass is not None and self._glass.clock is not None:
                self._glass.focus()
                return
            self._glass = saver.show(self._controller)

    def _helper(self, icon=None, item=None):
        from . import helper
        if self._managing:
            return
        self._managing = True
        try:
            helper.manage(self._is_active)
        finally:
            self._managing = False
            if self._panel is not None:
                self._refresh_helper_notice()

    def _settings(self, icon=None, item=None):
        from . import dialogs, recovery
        try:
            result = dialogs.preferences(self.default, self.policy, self._helper)
            if result:
                seconds, policy = result
                save(recovery.PREFS, {"default": seconds, "policy": vars(policy)})
                self.default, self.policy = seconds, policy
                self._shown = None
                self._changed()
        except (ValueError, OSError) as error:
            dialogs.dialog("Settings unchanged", str(error))

    def _updates(self, icon=None, item=None):
        from .dialogs import dialog
        def check():
            _defer_to_main_thread(dialog, "Wakivo updates", control.release_message())
        threading.Thread(target=check, daemon=True).start()

    def _hold_for(self, seconds: int):
        def action(_icon=None, _item=None) -> None:
            self._start(TimerTrigger(seconds), seconds)

        return action

    def _hold_open_ended(self, _icon=None, _item=None) -> None:
        self._start(IndefiniteTrigger(), OPEN_ENDED)

    def _start(self, trigger, choice: int | str) -> None:
        if self._managing:
            self._error = "Wait for setup to finish before starting a session."
            return
        if sys.platform == "darwin" and scope(self.policy):
            from ..native import setup
            hours = self.policy.approval_hours
            active = self._is_active()
            if hours > 4:
                state = setup.status(required_hours=hours)
            else:
                state = setup.READY if active else setup.status()
            if state == setup.UPGRADE:
                self._error = setup.UPGRADE
                self._refresh()
                return
            if state != setup.READY and not (active and state == setup.BUSY):
                self._error = "Session not started. Check Closed-Lid & Battery Saver Setup."
                self._refresh()
                return
            limit = hours * 3600
            if isinstance(trigger, IndefiniteTrigger):
                trigger = IndefiniteTrigger(timeout=limit)
            elif trigger.seconds > limit:
                trigger = TimerTrigger(limit)
                choice = limit
        # Cleared first: starting the hold notifies, and that refresh would
        # otherwise redraw the menu still showing the previous error.
        self._error = None
        with self._batched():
            try:
                self._controller.start(
                    trigger, Wants(system=True, display=self._keep_display)
                )
                self._choice = choice
            except BackendError as error:
                # Surfaced in the menu rather than a dialog: there is no window
                # to attach one to, and a tray app that silently does nothing
                # is the worst outcome.
                self._error = f"Failed: {error}"

    def _stop(self, _icon=None, _item=None) -> None:
        self._error = None
        with self._batched():
            self._controller.stop()

    def _toggle_display(self, _icon=None, _item=None) -> None:
        self._keep_display = not self._keep_display
        # Re-take an active hold so the change applies now rather than next
        # time, which is what a checkbox implies.
        status = self._controller.status()
        if status.active:
            # Keeps whichever entry was marked; the hold is the same one, it is
            # only being re-taken so the display flag applies now.
            if status.remaining is not None:
                self._start(TimerTrigger(status.remaining), self._choice)
            else:
                self._start(IndefiniteTrigger(), self._choice)
        self._refresh()

    def _quit(self, _icon=None, _item=None) -> None:
        if self._glass is not None:
            self._glass.dismiss()
        self._controller.stop()
        self._stopping.set()
        self._icon.stop()

    # -- plumbing -----------------------------------------------------------

    @contextmanager
    def _batched(self):
        """Collapse the redraws of a multi-step action into one.

        Replacing a hold goes active → idle → active, because the controller
        releases the old one before taking the new. Drawing each step blinks
        the icon and rebuilds the menu three times for what the user
        experiences as a single click.
        """
        self._batching += 1
        try:
            yield
        finally:
            self._batching -= 1
        self._refresh()

    def _refresh(self) -> None:
        """Push state to the tray, but only what actually changed.

        Both of these are expensive in a way nothing else here is: rebuilding
        the NSMenu and the NSImage happens inside the toolkit, on the UI
        thread, and it is what makes a click feel slow. Everything on our side
        of the line is microseconds.

        Being a no-op when nothing changed also means callers need not reason
        about whether the controller already notified -- calling this twice
        costs nothing.
        """
        if _defer_to_main_thread(self._refresh):
            return
        if self._batching:
            return

        active = self._is_active()
        if not active:
            # Covers a timer running out on its own as well as Stop.
            self._choice = None
        # Ink is recomputed rather than cached so a light/dark switch is picked
        # up by the next tick, without watching for theme notifications.
        ink = _ink()
        # Everything the menu renders, so a checkbox change is not missed just
        # because the status line happens to read the same.
        shown = (active, self._status_text(), self._keep_display, self._choice, self._warning,
                 self._helper_outdated)

        try:
            if (active, ink) != self._shown_icon:
                self._icon.icon = artwork.render(active=active, ink=ink)
                self._mark_template_image()
                self._shown_icon = (active, ink)
            if shown != self._shown:
                self._shown = shown
                if self._panel is not None:
                    self._panel.refresh()
                else:
                    self._icon.update_menu()
        except Exception:
            # A refresh failing must never take the app down, and the cache
            # must not claim a state we failed to draw.
            self._shown_icon = None
            self._shown = None

    def _refresh_helper_notice(self):
        # Menu opens only refresh the footer. Only startup can request a prompt.
        threading.Thread(target=self._check_installed_helper, args=(False,),
                         name="wakivo-helper-check", daemon=True).start()

    def _check_installed_helper(self, prompt=True):
        from ..native import setup
        if self._is_active() or self._managing or self._stopping.is_set():
            return
        if not self._helper_probe.acquire(blocking=False):
            return
        try:
            state = setup.status(check_update=True)
        finally:
            self._helper_probe.release()
        if state in (setup.BUSY, setup.PENDING, setup.UNKNOWN):
            return  # Keep the last verified result until the helper is idle.
        if prompt:
            self._check_helper_update = False
        self._apply_helper_notice(state == setup.OUTDATED, prompt)

    def _apply_helper_notice(self, outdated, prompt):
        if _defer_to_main_thread(self._apply_helper_notice, outdated, prompt):
            return
        if self._stopping.is_set():
            return
        self._helper_outdated = outdated
        self._refresh()
        if outdated and prompt:
            self._offer_helper_update()

    def _offer_helper_update(self):
        from AppKit import NSApplication
        from . import helper
        if self._stopping.is_set():
            return
        if self._is_active() or self._managing or NSApplication.sharedApplication().modalWindow():
            self._check_helper_update = True
            return
        self._managing = True
        try:
            helper.offer_update(self._is_active)
        finally:
            self._managing = False
            if self._panel is not None:
                self._refresh_helper_notice()

    def _tick(self) -> None:
        while not self._stopping.wait(REFRESH_SECONDS):
            if self._check_helper_update:
                self._check_installed_helper()
            if self._controller.status().remaining is not None:
                self._refresh()

    def _mark_template_image(self) -> None:
        """Replace pystray's low-resolution bitmap with a native template.

        Private toolkit attributes are guarded so older macOS versions and
        changed toolkit internals can still use the raster fallback.
        """
        if sys.platform != "darwin":
            return
        try:
            status_item = getattr(self._icon, "_status_item", None)
            if status_item is not None:
                image = artwork.render_macos(active=self._is_active())
                if image is not None:
                    self._icon._icon_image = image
                    status_item.button().setImage_(image)
                    return
            image = getattr(self._icon, "_icon_image", None)
            if image is not None:
                image.setTemplate_(True)
        except Exception:
            pass

    def _on_ready(self, icon) -> None:
        if _defer_to_main_thread(self._on_ready, icon):
            return
        if sys.platform == "darwin" and hasattr(icon, "_status_item"):
            from .panel import attach
            self._panel = attach(self, icon)
            self._check_helper_update = True
            threading.Thread(target=self._check_installed_helper, name="wakivo-helper-check",
                             daemon=True).start()
        icon.visible = True
        # The NSImage does not exist until the icon is on screen, so this is
        # the first moment the template flag can be set.
        self._mark_template_image()

    def run(self) -> None:
        threading.Thread(target=self._tick, name="wakivo-tick", daemon=True).start()
        _use_accessory_activation_policy()
        _release_own_console()
        monitor = observer = None
        if sys.platform == "darwin":
            from . import lid, recovery
            observer = lid.Observer(self.changed)
            try:
                observer.start()
            except (OSError, AttributeError):
                self.warn("Wakivo is checking the lid every few seconds.")
            try:
                if recovery.PREFS.exists():
                    data = json.loads(recovery.PREFS.read_text())
                    self.default = control.duration(str(data["default"]))
                    self.policy = Policy.from_saved(data["policy"])
            except (OSError, KeyError, ValueError, TypeError):
                self.warn("Could not load your session settings")
            monitor = threading.Thread(target=recovery.Monitor(self).run, daemon=True)
            monitor.start()
            threading.Thread(target=control.serve, args=(self,), daemon=True).start()
        try:
            self._icon.run(setup=self._on_ready)
        finally:
            self._stopping.set()
            self.changed.set()
            self._controller.stop()
            if observer:
                observer.close()
            if monitor:
                monitor.join(timeout=10)


def _defer_to_main_thread(callback, *args) -> bool:
    if sys.platform != "darwin" or threading.current_thread() is threading.main_thread():
        return False
    from PyObjCTools.AppHelper import callAfter

    # Never wait here: the main thread may be joining the session worker.
    callAfter(callback, *args)
    return True


def _release_own_console() -> None:
    """Drop a console window that exists only because we were launched.

    Launching from the Start menu leaves an empty terminal sitting behind the
    tray icon for as long as the app runs. Rather than chase which layer
    allocated it -- the shortcut, the launcher shim, or the interpreter --
    hand it back.

    Only when we are the sole process attached to it. Typing `wakivo-gui` in a
    terminal shares that terminal with the shell, and detaching from it there
    would be rude and confusing.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        processes = (ctypes.c_uint32 * 4)()
        attached = kernel32.GetConsoleProcessList(processes, 4)
        if attached == 1:
            kernel32.FreeConsole()
    except Exception:
        pass


def _ink() -> tuple[int, int, int, int]:
    """The colour to draw the icon in.

    macOS always gets black, because the image is marked as a template and the
    system recolours it. Windows has no equivalent, so the taskbar theme has to
    be read and matched -- and it defaults to dark, hence white when unknown.
    """
    if sys.platform != "win32":
        return artwork.BLACK
    return artwork.BLACK if _windows_taskbar_is_light() else artwork.WHITE


def _windows_taskbar_is_light() -> bool:
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
        return bool(value)
    except (OSError, ImportError):
        return False


def _humanize(seconds: float) -> str:
    """Coarser than the CLI's formatter, which is the point.

    The menu refreshes every 30 seconds, so a ticking seconds counter would be
    wrong most of the time it is on screen. "1h 20m" is what someone glancing
    at a menu bar actually wants.
    """
    total = int(seconds + 0.5)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours and minutes:
        return f"{hours}h {minutes}m"
    if hours:
        return f"{hours}h"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def _use_accessory_activation_policy() -> None:
    """Keep the app out of the macOS Dock and the ⌘-Tab switcher.

    A Python process that creates an NSApplication becomes a regular app by
    default, which for something living in the menu bar is wrong.
    """
    if sys.platform != "darwin":
        return
    try:
        from AppKit import NSApplication, NSApplicationActivationPolicyAccessory

        NSApplication.sharedApplication().setActivationPolicy_(
            NSApplicationActivationPolicyAccessory
        )
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    """Entry point proper. Platform and extras are checked in `gui/__init__`."""
    try:
        TrayApp().run()
    except BackendError as error:
        print(f"wakivo: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
