"""Native sheets for the menu-bar app, invoked on the main thread."""
from string import ascii_uppercase
from AppKit import NSPopUpButton
from . import shortcut
from Foundation import NSObject
from AppKit import (NSTabView, NSTabViewItem, NSAlert, NSAlertFirstButtonReturn, NSApplication, NSButton,
                    NSTextField, NSView)

from .control import duration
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
            if key in ("modifiers", "letter"):
                field = NSPopUpButton.alloc().initWithFrame_pullsDown_(frame, False)
                choices = shortcut.MODIFIERS if key == "modifiers" else ascii_uppercase
                field.addItemsWithTitles_(list(choices))
                field.selectItemWithTitle_(value)
            else:
                field = NSTextField.alloc().initWithFrame_(frame)
                field.setStringValue_(str(value))
                if key in ("eco_at", "stop_at"):
                    field.setPlaceholderString_("40% with lid mode" if key == "eco_at"
                                                else "10% with lid mode")
        controls[key] = field
        view.addSubview_(field)
    if hint:
        note = NSTextField.wrappingLabelWithString_(hint)
        note.setFrame_(((8, 6), (410, 58)))
        view.addSubview_(note)
    return view


class WakivoHelperAction(NSObject):
    def manage_(self, sender):
        self.callback()


def settings_tabs(fields, controls, manager=None):
    tabs = NSTabView.alloc().initWithFrame_(((0, 0), (456, 300)))
    groups = [
        ("◷  Timer", ("default", "modifiers", "letter", "glass_lock"),
         "Glass counts up for indefinite sessions. Use your shortcut to exit, "
         "even after time runs out. For security, lock your Mac with ⌃⌘Q."),
        ("▱  Lid", ("closed", "eco_lid", "lock", "dark", "mute"),
         "Start with the lid open. Keep your Mac ventilated. Lock, dim and mute "
         "are skipped with an external display."),
        ("⚡  Power", ("eco_at", "stop_at", "thermal"),
         "Blank on battery uses 40% and 10% in closed-lid mode, or off otherwise. "
         "Closed-lid mode always protects against heat."),
        ("▦  Apps", ("freeze", "protect"),
         "Enter comma-separated bundle IDs, such as com.apple.Music. "
         "Protected apps stay running when the lid closes."),
    ]
    for title, keys, hint in groups:
        tab = NSTabViewItem.alloc().initWithIdentifier_(keys[0])
        tab.setLabel_(title)
        view = form({k: fields[k] for k in keys}, controls, hint, 248)
        if keys[0] == "eco_at" and manager is not None:
            button = NSButton.buttonWithTitle_target_action_("Power Helper…", manager, b"manage:")
            button.setFrame_(((6, 83), (160, 32)))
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
    alert.addButtonWithTitle_("OK")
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
    return {k: str(v.titleOfSelectedItem()) if isinstance(v, NSPopUpButton)
            else bool(v.state()) if isinstance(v, NSButton) else str(v.stringValue())
            for k, v in controls.items()}


def custom():
    result = dialog("Keep awake for", "Combine days, hours and minutes, e.g. 1d 2h 30m.",
                    {"duration": ("Duration", "1h")})
    if result:
        return duration(result["duration"])


def preferences(seconds, p, keys=shortcut.DEFAULT, guard=False, manage=None):
    fields = {
        "default": ("Default timer", readable(seconds)),
        "modifiers": ("Exit Glass timer", keys[0]),
        "letter": ("Plus key", keys[1]),
        "glass_lock": ("Lock Mac on other keys, clicks or scrolling in Glass", guard),
        "closed": ("Prevent sleep with the lid closed", p.closed),
        "eco_lid": ("Low Power Mode when closed", p.eco_lid),
        "eco_at": ("Low Power below (%)", str(p.eco_at or "")),
        "stop_at": ("Stop below (%)", str(p.stop_at or "")),
        "thermal": ("Low Power at serious heat, stop at critical heat", p.thermal),
        "lock": ("Lock when closed", p.lock),
        "dark": ("Dim screen and keyboard when closed", p.dark),
        "mute": ("Mute when closed", p.mute),
        "freeze": ("Pause on close", p.freeze),
        "protect": ("Never pause", p.protect),
    }
    message = "Closed-lid wake and Low Power Mode require Power Helper in the Power tab."
    values = dialog("Session settings", message, fields, manage)
    if values:
        seconds = duration(values.pop("default"))
        for key in ("eco_at", "stop_at"):
            values[key] = int(values[key].strip() or "0")
        keys = shortcut.validated((values.pop("modifiers"), values.pop("letter")))
        guard = values.pop("glass_lock")
        return seconds, Policy(**values), keys, guard
