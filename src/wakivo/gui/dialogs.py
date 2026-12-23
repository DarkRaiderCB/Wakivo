"""Native sheets for the menu-bar app, invoked on the main thread."""
from AppKit import (NSAlert, NSAlertFirstButtonReturn, NSApplication, NSButton,
                    NSTextField, NSView)

from .control import duration
from .policy import Policy


def dialog(title, message, fields=None):
    alert = NSAlert.alloc().init()
    alert.setMessageText_(title)
    alert.setInformativeText_(message)
    alert.addButtonWithTitle_("OK")
    controls = {}
    if fields:
        alert.addButtonWithTitle_("Cancel")
        view = NSView.alloc().initWithFrame_(((0, 0), (440, len(fields)*29)))
        for index, (key, (label, value)) in enumerate(fields.items()):
            y = (len(fields)-index-1)*29
            if isinstance(value, bool):
                field = NSButton.checkboxWithTitle_target_action_(label, None, None)
                field.setState_(int(value))
                field.setFrame_(((0, y), (440, 25)))
            else:
                caption = NSTextField.labelWithString_(label)
                caption.setFrame_(((0, y), (208, 23)))
                view.addSubview_(caption)
                field = NSTextField.alloc().initWithFrame_(((210, y), (230, 25)))
                field.setStringValue_(str(value))
            controls[key] = field
            view.addSubview_(field)
        alert.setAccessoryView_(view)
    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    if alert.runModal() != NSAlertFirstButtonReturn:
        return None
    return {k: bool(v.state()) if isinstance(v, NSButton) else str(v.stringValue())
            for k, v in controls.items()}


def custom():
    result = dialog("Keep awake for", "Combine days, hours and minutes, e.g. 1d 2h 30m.",
                    {"duration": ("Duration", "1h")})
    if result:
        return duration(result["duration"])


def preferences(seconds, p):
    fields = {
        "default": ("Default time (1d 2h 30m)", f"{seconds}s"),
        "closed": ("Prevent sleep with the lid closed", p.closed),
        "eco_lid": ("Low Power Mode when closed", p.eco_lid),
        "eco_at": ("Low Power below %", p.eco_at),
        "stop_at": ("End session below %", p.stop_at),
        "thermal": ("Low Power at serious heat, stop at critical heat", p.thermal),
        "lock": ("Lock when closed", p.lock),
        "dark": ("Dim screen and keyboard when closed", p.dark),
        "mute": ("Mute when closed", p.mute),
        "freeze": ("Pause bundle IDs", p.freeze),
        "protect": ("Protect bundle IDs", p.protect),
    }
    values = dialog("Session settings",
        "Closed-lid mode enables heat protection. Zero uses 40% and 10% on battery "
        "in this mode and disables thresholds otherwise. Separate app IDs with commas. "
        "Power changes require the native helper and confirmation for up to four hours. "
        "A login agent retries restoration. Keep the Mac ventilated.", fields)
    if values:
        seconds = duration(values.pop("default"))
        for key in ("eco_at", "stop_at"):
            values[key] = int(values[key])
        return seconds, Policy(**values)
