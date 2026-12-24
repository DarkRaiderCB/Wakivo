"""Transient macOS quick controls. Edits update the same open popover."""
import AppKit as A
import objc

from .app import DURATIONS, OPEN_ENDED, _humanize
from .helper import SETUP_LABEL
from .control import duration


class WakivoPanel(A.NSObject):
    @objc.python_method
    def configure(self, app):
        self.app = app
        self.actions = []
        self.popover = A.NSPopover.alloc().init()
        self.popover.setBehavior_(A.NSPopoverBehaviorTransient)
        controller = A.NSViewController.alloc().init()
        width, height = 428, 492
        view = A.NSView.alloc().initWithFrame_(((0, 0), (width, height)))
        controller.setView_(view)
        self.popover.setContentViewController_(controller)
        self.popover.setContentSize_((width, height))

        def place(control, top, left=14, w=400, h=30):
            control.setFrame_(((left, height - top - h), (w, h)))
            view.addSubview_(control)
            return control

        def button(title, action, top, left=14, w=400, *, close=False, check=False):
            factory = (A.NSButton.checkboxWithTitle_target_action_ if check
                       else A.NSButton.buttonWithTitle_target_action_)
            control = factory(title, self, b"choose:")
            control.setTag_(len(self.actions))
            self.actions.append((action, close))
            return place(control, top, left, w)

        def divider(top):
            line = A.NSBox.alloc().init()
            line.setBoxType_(A.NSBoxSeparator)
            place(line, top, h=1)

        self.status = place(A.NSTextField.wrappingLabelWithString_(""), 14, h=36)
        self.status.setFont_(A.NSFont.boldSystemFontOfSize_(14))
        self.start = button("", app._default, 52)
        self.presets = {}
        for i, (_, seconds) in enumerate(DURATIONS):
            self.presets[seconds] = button(_humanize(seconds), app._hold_for(seconds),
                                          87, 14 + i * 80, 80)
        self.custom = place(A.NSTextField.alloc().init(), 124, 18, 260, 24)
        self.custom.setPlaceholderString_("Custom, e.g. 1h 30m")
        self.custom.setAccessibilityLabel_("Custom duration")
        self.custom.setTarget_(self)
        self.custom.setAction_(b"startCustom:")
        self.custom_start = button("Start timer", self.start_custom, 121, 282, 132)
        self.indefinite = button(app._open_label(), app._hold_open_ended,
                                 158, w=280, check=True)
        self.end = button("End session", app._stop, 158, 296, 118)
        divider(195)
        self.display = button("Also keep the display on", app._toggle_display, 200, check=True)
        self.glass = button("", app._show_saver, 233, close=True)
        self.lock = button("Lock Mac & Keep Awake", app._secure, 267, close=True)
        divider(305)
        button("Session settings…", app._settings, 314, close=True)
        button(SETUP_LABEL, app._helper, 348, close=True)
        button("Check for app updates…", app._updates, 382, w=268, close=True)
        button("Quit Wakivo", app._quit, 382, 282, 132, close=True)
        self.note = place(A.NSTextField.wrappingLabelWithString_(""), 419, h=46)
        self.note.setFont_(A.NSFont.systemFontOfSize_(12))
        self.update = button("Helper out of date · Update helper…", app._offer_helper_update,
                             452, close=True)
        self.refresh()
        return self

    def startCustom_(self, sender):
        self.start_custom()

    @objc.python_method
    def start_custom(self):
        try:
            seconds = duration(str(self.custom.stringValue()))
        except ValueError:
            self.note.setHidden_(False)
            self.note.setTextColor_(A.NSColor.systemOrangeColor())
            self.note.setStringValue_("Enter a duration such as 45m or 1h 30m.")
            self.custom.selectText_(None)
            return
        self.app._hold_for(seconds)()

    @objc.python_method
    def refresh(self):
        app = self.app
        active = app._is_active()
        self.status.setStringValue_(app._status_text())
        self.start.setTitle_(app._timer_label())
        self.end.setEnabled_(active)
        self.lock.setEnabled_(active)
        self.display.setState_(int(app._keep_display))
        self.indefinite.setTitle_(app._open_label())
        self.indefinite.setState_(int(app._choice == OPEN_ENDED))
        for seconds, button in self.presets.items():
            button.setTitle_(("✓ " if app._choice == seconds else "") + _humanize(seconds))
        self.glass.setEnabled_(app._can_show_saver())
        self.glass.setTitle_(app._glass_label() if app._can_show_saver() else "Show full-screen timer")
        tip = ("Click outside to close this menu." if app._can_show_saver()
               else "To see the full-screen timer, start a session and keep the display on.")
        outdated = app._helper_outdated
        self.update.setHidden_(not outdated)
        self.update.setEnabled_(not active)
        self.update.setTitle_("Helper out of date · End session to update" if active
                              else "Helper out of date · Update helper…")
        self.note.setHidden_(outdated and not app._warning)
        self.note.setFrame_(((14, 40 if outdated else 22), (400, 36 if outdated else 46)))
        self.note.setToolTip_(app._warning)
        self.note.setStringValue_(app._warning or tip)
        self.note.setTextColor_(A.NSColor.systemOrangeColor() if app._warning
                                else A.NSColor.secondaryLabelColor())

    def toggle_(self, sender):
        if self.popover.isShown():
            self.popover.performClose_(sender)
        else:
            self.refresh()
            self.app._refresh_helper_notice()
            A.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            self.popover.showRelativeToRect_ofView_preferredEdge_(
                sender.bounds(), sender, A.NSRectEdgeMinY)

    def choose_(self, sender):
        action, close = self.actions[sender.tag()]
        if close:
            self.popover.performClose_(sender)
        if sender == self.indefinite and self.app._choice == OPEN_ENDED:
            self.app._stop()
        else:
            action()
        if not close and sender != self.custom_start:
            self.refresh()


def attach(app, icon):
    panel = WakivoPanel.alloc().init().configure(app)
    button = icon._status_item.button()
    icon.menu = None
    button.setTarget_(panel)
    button.setAction_(b"toggle:")
    return panel
