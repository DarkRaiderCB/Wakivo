"""Native sheets for the menu-bar app, invoked on the main thread."""
from Foundation import NSObject
from AppKit import (NSTabView, NSTabViewItem, NSAlert, NSAlertFirstButtonReturn, NSApplication, NSButton,
                    NSTextField, NSView)

from .control import duration
from .helper import SETUP_LABEL
from .policy import Policy


def form(fields, controls, hint="", height=None):
    height = height or len(fields) * 36
    view = NSView.alloc().initWithFrame_(((0, 0), (430, height)))
    for index, (key, (label, value)) in enumerate(fields.items()):
        y = height - (index+1)*36
        if isinstance(value, bool):
            field = NSButton.checkboxWithTitle_target_action_(label, None, None)
            field.setState_(int(value))
            field.setFrame_(((8, y), (412, 26)))
        else:
            caption = NSTextField.labelWithString_(label)
            caption.setFrame_(((8, y), (175, 23)))
            view.addSubview_(caption)
            frame = ((184, y), (235, 25))
            field = NSTextField.alloc().initWithFrame_(frame)
            field.setStringValue_(str(value))
            if key in ("eco_at", "stop_at"):
                field.setPlaceholderString_("40% in closed-lid mode" if key == "eco_at"
                                            else "10% in closed-lid mode")
        controls[key] = field
        view.addSubview_(field)
    if hint:
        note = NSTextField.wrappingLabelWithString_(hint)
        note.setFrame_(((8, 4), (420, 66)))
        view.addSubview_(note)
    return view


class WakivoHelperAction(NSObject):
    def manage_(self, sender):
        self.callback()


def settings_tabs(fields, controls, manager=None):
    tabs = NSTabView.alloc().initWithFrame_(((0, 0), (482, 348)))
    groups = [
        ("◷  Timer", ("default",),
         "Enter a time like 45m or 1h 30m. Click the full-screen timer or press Esc to close it. "
         "Closing the timer leaves the session running."),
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
        view = form({k: fields[k] for k in keys}, controls, hint, 294)
        if keys[0] in ("closed", "eco_at") and manager is not None:
            button = NSButton.buttonWithTitle_target_action_(SETUP_LABEL, manager, b"manage:")
            button.setFrame_(((6, 74), (320, 32)))
            view.addSubview_(button)
        tab.setView_(view)
        tabs.addTabViewItem_(tab)
    return tabs


def readable(seconds):
    hours, remainder = divmod(int(seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    return " ".join(f"{n}{unit}" for n, unit in
                    ((hours, "h"), (minutes, "m"), (secs, "s")) if n)


def dialog(title, message, fields=None, manage=None):
    alert = NSAlert.alloc().init()
    alert.setMessageText_(title)
    alert.setInformativeText_(message)
    primary = "OK"
    if fields:
        primary = "Save settings" if "default" in fields else "Start timer"
    alert.addButtonWithTitle_(primary)
    controls = {}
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
    if alert.runModal() != NSAlertFirstButtonReturn:
        return None
    return {k: bool(v.state()) if isinstance(v, NSButton) else str(v.stringValue())
            for k, v in controls.items()}


def custom():
    result = dialog("How long should your Mac stay awake?", "Try 45m, 1h 30m or 2d.",
                    {"duration": ("Duration", "1h")})
    if result:
        return duration(result["duration"])


def preferences(seconds, p, manage=None):
    fields = {
        "default": ("Default duration", readable(seconds)),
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
    message = "To keep your Mac awake with the lid closed or use Low Power Mode, choose Setup under Lid closed or Battery & heat."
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
