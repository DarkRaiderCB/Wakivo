"""Native sheets for the menu-bar app, invoked on the main thread."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

import objc
from Foundation import NSObject, NSTimer, NSRunLoop, NSRunLoopCommonModes
from AppKit import (NSTabView, NSTabViewItem, NSAlert, NSAlertFirstButtonReturn, NSApplication, NSButton,
                    NSTextField, NSView, NSPopUpButton, NSFont)

from ..native import setup
from .control import duration, readable
from .helper import SETUP_LABEL
from .policy import MAX_APPROVAL_HOURS, Policy


def form(fields, controls, hint="", height=None):
    height = height or len(fields) * 36
    view = NSView.alloc().initWithFrame_(((0, 0), (430, height)))
    for index, (key, (label, value)) in enumerate(fields.items()):
        y = height - (index+1)*36
        if "approval_hours" in fields:
            y = {"default": 270, "approval_hours": 196}[key]
        if isinstance(value, bool):
            field = NSButton.checkboxWithTitle_target_action_(label, None, None)
            field.setState_(int(value))
            field.setFrame_(((8, y), (412, 26)))
        else:
            caption = NSTextField.labelWithString_(label)
            caption.setFrame_(((8, y), (175, 23)))
            view.addSubview_(caption)
            frame = ((184, y), (235, 25))
            if key == "approval_hours":
                field = NSPopUpButton.alloc().initWithFrame_pullsDown_(frame, False)
                field.addItemsWithTitles_(["1 hour"] + [f"{n} hours" for n in range(2, MAX_APPROVAL_HOURS + 1)])
                field.selectItemAtIndex_(value - 1)
            else:
                field = NSTextField.alloc().initWithFrame_(frame)
                field.setStringValue_(str(value))
            if key in ("eco_at", "stop_at"):
                field.setPlaceholderString_("40% in closed-lid mode" if key == "eco_at"
                                            else "10% in closed-lid mode")
        controls[key] = field
        view.addSubview_(field)
    if "approval_hours" in fields:
        for title, top in (("Timed sessions", 304), ("Keep awake without a timer", 230)):
            heading = NSTextField.labelWithString_(title)
            heading.setFont_(NSFont.boldSystemFontOfSize_(13))
            heading.setFrame_(((8, top), (410, 20)))
            view.addSubview_(heading)
        detail = NSTextField.wrappingLabelWithString_(
            "Without helper features, there’s no time limit. Choose End session to let your Mac sleep again.")
        detail.setFrame_(((8, 148), (412, 40)))
        view.addSubview_(detail)
    if hint:
        note = NSTextField.wrappingLabelWithString_(hint)
        note.setFrame_(((8, 4), (420, 66)))
        view.addSubview_(note)
    return view


PROTECTED = ("closed", "eco_lid", "eco_at", "thermal")


class WakivoHelperAction(NSObject):
    """Poll only while preferences are open, off the AppKit thread."""

    @objc.python_method
    def display(self, state):
        self.state = state
        enabled = state == setup.READY
        for key in PROTECTED:
            self.controls[key].setEnabled_(enabled)
        self.controls["approval_hours"].setEnabled_(enabled)
        if state == setup.ABSENT:
            for key in PROTECTED:
                field = self.controls[key]
                if key == "eco_at":
                    field.setStringValue_("")
                else:
                    field.setState_(0)
        message = {
            None: "Checking helper…",
            setup.ABSENT: "Install the helper to unlock the dimmed settings.",
            setup.READY: "Helper verified. All options are available.",
            setup.PENDING: "End the session and wait for settings to be restored.",
            setup.BUSY: "End the current session to change these options.",
        }.get(state, "Helper unavailable. Check setup to unlock these options.")
        for note, button in self.rows:
            note.setStringValue_(message)
            button.setTitle_("Install Helper…" if state == setup.ABSENT else SETUP_LABEL)

    @objc.python_method
    def check(self):
        self.future = self.pool.submit(setup.status)

    @objc.python_method
    def poll(self, timer):
        if self.future is not None and self.future.done():
            self.display(self.future.result())
            self.future = None
            self.next_check = monotonic() + 4
        elif self.future is None and monotonic() >= self.next_check:
            self.check()

    def manage_(self, sender):
        self.callback()
        if hasattr(self, "pool"):
            self.display(None)
            self.check()

    @objc.python_method
    def present(self, alert):
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.check()
        timer = NSTimer.timerWithTimeInterval_repeats_block_(0.15, True, self.poll)
        NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
        try:
            return alert.runModal()
        finally:
            timer.invalidate()
            self.pool.shutdown(wait=False, cancel_futures=True)


def settings_tabs(fields, controls, manager=None):
    tabs = NSTabView.alloc().initWithFrame_(((0, 0), (482, 384)))
    if manager is not None:
        manager.rows = []
        manager.controls = controls
    groups = [
        ("Session length", ("default", "approval_hours"),
         "Closed-lid wake and Low Power Mode need approval. Choose how long they can run before "
         "the session ends. A shorter timer still ends first."),
        ("▱  Lid closed", ("closed", "eco_lid", "lock", "dark", "mute"),
         "Start with the lid open. Keep your Mac ventilated. With an external display, "
         "only the stay-awake option applies here."),
        ("⚡  Battery & heat", ("eco_at", "stop_at", "thermal"),
         "Enter battery percentages. Blank or 0 uses 40% and 10% in closed-lid mode or disables the limits otherwise. "
         "Closed-lid mode always checks heat."),
        ("▦  Pause apps", ("freeze", "protect"),
         "Enter app IDs like com.apple.Music. Separate them with commas. "
         "Wakivo skips these actions with an external display."),
    ]
    for title, keys, hint in groups:
        tab = NSTabViewItem.alloc().initWithIdentifier_(keys[0])
        tab.setLabel_(title)
        view = form({k: fields[k] for k in keys}, controls, hint, 330)
        if keys[0] in ("default", "closed", "eco_at") and manager is not None:
            button = NSButton.buttonWithTitle_target_action_(SETUP_LABEL, manager, b"manage:")
            button.setFrame_(((6, 74), (320, 32)))
            view.addSubview_(button)
            note = NSTextField.labelWithString_("")
            note.setFrame_(((8, 110), (430, 24)))
            view.addSubview_(note)
            manager.rows.append((note, button))
        tab.setView_(view)
        tabs.addTabViewItem_(tab)
    if manager is not None:
        manager.display(None)
    return tabs


def dialog(title, message, fields=None, manage=None):
    alert = NSAlert.alloc().init()
    alert.setMessageText_(title)
    alert.setInformativeText_(message)
    primary = "OK"
    if fields:
        primary = "Save settings" if "default" in fields else "Start timer"
    alert.addButtonWithTitle_(primary)
    controls = {}
    manager = None
    if fields:
        alert.addButtonWithTitle_("Cancel")
        if "default" in fields:
            manager = WakivoHelperAction.alloc().init() if manage else None
            if manager is not None:
                manager.callback = manage
            view = settings_tabs(fields, controls, manager)
        else:
            view = form(fields, controls)
        alert.setAccessoryView_(view)
    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    result = manager.present(alert) if manager is not None else alert.runModal()
    if result != NSAlertFirstButtonReturn:
        return None
    values = {k: v.indexOfSelectedItem() + 1 if k == "approval_hours" else
              bool(v.state()) if isinstance(v, NSButton) else str(v.stringValue())
              for k, v in controls.items()}
    if manager is not None:
        hours = values["approval_hours"]
        if hours != fields["approval_hours"][1] and setup.status(required_hours=hours) != setup.READY:
            raise ValueError(setup.UPGRADE if hours > 4 else "Check helper setup and try again.")
        changed = any(values[k] != fields[k][1] for k in PROTECTED)
        if changed and any(values[k] for k in PROTECTED) and setup.status() != setup.READY:
            raise ValueError("The helper is no longer available. Check setup and try again.")
    return values


def custom():
    result = dialog("How long should your Mac stay awake?", "Try 45m, 1h 30m or 2d.",
                    {"duration": ("Duration", "1h")})
    if result:
        return duration(result["duration"])


def preferences(seconds, p, manage=None):
    fields = {
        "default": ("Default timer", readable(seconds)),
        "approval_hours": ("Max time with helper", p.approval_hours),
        "closed": ("Keep my Mac awake with the lid closed", p.closed),
        "eco_lid": ("Turn on Low Power Mode when I close the lid", p.eco_lid),
        "eco_at": ("Low Power Mode below", str(p.eco_at or "")),
        "stop_at": ("End session below", str(p.stop_at or "")),
        "thermal": ("Use Low Power Mode if hot. Stop if critically hot.", p.thermal),
        "lock": ("Lock my Mac when I close the lid", p.lock),
        "dark": ("Dim the screen and keyboard when I close the lid", p.dark),
        "mute": ("Mute sound when I close the lid", p.mute),
        "freeze": ("Pause when lid closes", p.freeze),
        "protect": ("Never pause", p.protect),
    }
    message = "Closed-lid wake and Low Power Mode require the optional helper."
    values = dialog("Session settings", message, fields, manage)
    if values:
        seconds = duration(values.pop("default"))
        for key in ("eco_at", "stop_at"):
            raw = values[key].strip()
            text = raw.removesuffix("%").strip()
            if raw and (not text.isdecimal() or len(text) > 3 or int(text) > 100):
                raise ValueError("Enter a battery percentage from 0 to 100.")
            values[key] = int(text or "0")
        return seconds, Policy(**values)
