"""A visual timer. Only macOS can secure the desktop."""
import math
import time

import AppKit as A
import objc


def clock_text(status, generation):
    if not status.active or not status.display or status.generation != generation:
        return None
    if status.remaining is None:
        seconds = max(0, int(time.monotonic() - status.started_at))
    elif status.remaining > 0:
        seconds = math.ceil(status.remaining)
    else:
        return None
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}"


rgb = A.NSColor.colorWithSRGBRed_green_blue_alpha_


class WakivoBackdrop(A.NSView):
    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        self.window().exitGlass_(self)

    def drawRect_(self, rect):
        gradient = A.NSGradient.alloc().initWithColors_([
            rgb(.025, .05, .12, 1), rgb(.10, .28, .39, 1), rgb(.13, .09, .25, 1)
        ])
        gradient.drawInRect_angle_(self.bounds(), 32)


class WakivoGlassCard(A.NSView):
    def hitTest_(self, point):
        # Let clicks on the labels reach the backdrop.
        return None

    def drawRect_(self, rect):
        path = A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            A.NSInsetRect(self.bounds(), 1, 1), 38, 38)
        gradient = A.NSGradient.alloc().initWithStartingColor_endingColor_(
            rgb(.95, .98, 1, .21), rgb(.53, .8, 1, .04))
        gradient.drawInBezierPath_angle_(path, -65)
        rgb(.84, .96, 1, .33).setStroke()
        path.stroke()


class WakivoTimerWindow(A.NSWindow):
    def canBecomeKeyWindow(self):
        return True

    def cancelOperation_(self, sender):
        self.exitGlass_(sender)

    def exitGlass_(self, sender):
        if self.cover:
            self.cover.dismiss()

    def keyDown_(self, event):
        if event.keyCode() == 53:
            self.exitGlass_(self)
        else:
            objc.super(WakivoTimerWindow, self).keyDown_(event)

    def mouseDown_(self, event):
        self.exitGlass_(self)


class Cover:
    def __init__(self, controller):
        self.controller = controller
        status = controller.status()
        self.generation = status.generation
        self.elapsed = status.remaining is None
        self.presentation = None
        self.windows = []
        self.clock = self.observer = None

    def start(self):
        if not self.value():
            return
        app = A.NSApplication.sharedApplication()
        self.observer = A.NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
            A.NSApplicationDidChangeScreenParametersNotification, None, None, self.rebuild)
        self.clock = A.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(1, True, self.tick)
        app.activateIgnoringOtherApps_(True)
        self.presentation = app.presentationOptions()
        app.setPresentationOptions_(self.presentation | A.NSApplicationPresentationHideDock |
                                    A.NSApplicationPresentationHideMenuBar)
        self.rebuild(None)

    def restore_presentation(self):
        if self.presentation is not None:
            A.NSApplication.sharedApplication().setPresentationOptions_(self.presentation)
            self.presentation = None

    def focus(self):
        if self.windows:
            A.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            self.windows[0].makeKeyAndOrderFront_(None)

    def value(self):
        return clock_text(self.controller.status(), self.generation)

    def rebuild(self, notification):
        if not self.clock:
            return
        old = self.windows
        self.windows = [build_window(screen, self) for screen in A.NSScreen.screens()]
        self.tick(None)
        for window in self.windows:
            window.orderFrontRegardless()
        if A.NSApplication.sharedApplication().isActive():
            self.focus()
        self.remove(old)

    def remove(self, windows):
        for window in windows:
            window.cover = None
            window.orderOut_(None)

    def dismiss(self):
        self.restore_presentation()
        if self.clock:
            self.clock.invalidate()
            self.clock = None
        if self.observer:
            A.NSNotificationCenter.defaultCenter().removeObserver_(self.observer)
            self.observer = None
        self.remove(self.windows)
        self.windows = []

    def tick(self, timer):
        value = self.value() or "Ended"
        t = A.NSDate.timeIntervalSinceReferenceDate()
        for window in self.windows:
            window.label.setStringValue_(value)
            bounds = window.contentView().bounds().size
            window.card.setFrameOrigin_(((bounds.width - 420)/2 + 32*math.sin(t/19),
                                         (bounds.height - 200)/2 + 22*math.cos(t/13)))


def show(controller):
    cover = Cover(controller)
    try:
        cover.start()
        return cover
    except Exception:
        cover.dismiss()
        raise


def build_window(screen, cover):
    value = cover.value() or "Ended"
    window = WakivoTimerWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        screen.frame(), A.NSWindowStyleMaskBorderless, A.NSBackingStoreBuffered, False)
    window.setReleasedWhenClosed_(False)
    window.cover = cover
    window.setLevel_(A.NSNormalWindowLevel)
    window.setCanHide_(True)
    window.setOpaque_(True)
    window.setHidesOnDeactivate_(False)
    window.setCollectionBehavior_(A.NSWindowCollectionBehaviorCanJoinAllSpaces |
                                  A.NSWindowCollectionBehaviorFullScreenAuxiliary |
                                  A.NSWindowCollectionBehaviorStationary |
                                  A.NSWindowCollectionBehaviorIgnoresCycle)
    view = WakivoBackdrop.alloc().initWithFrame_(window.contentView().bounds())
    window.setContentView_(view)
    card = window.card = WakivoGlassCard.alloc().initWithFrame_(((0, 0), (420, 200)))
    view.addSubview_(card)
    button = A.NSButton.buttonWithTitle_target_action_(
        "Close timer", window, b"exitGlass:")
    x = (view.bounds().size.width - 200) / 2
    button.setFrame_(((x, 36), (200, 36)))
    view.addSubview_(button)
    title = "WAKIVO    /    TIME AWAKE" if cover.elapsed else "WAKIVO    /    TIME LEFT"
    for text, size, y in ((title, 13, 150),
                          (value, 68, 62), ("Click or press Esc to close", 14, 23)):
        label = A.NSTextField.labelWithString_(text)
        label.setFrame_(((0, y), (420, size * 1.3)))
        label.setAlignment_(A.NSTextAlignmentCenter)
        label.setTextColor_(rgb(.88, .95, 1, 1))
        size = min(size, 630 / len(text))
        label.setFont_(A.NSFont.monospacedDigitSystemFontOfSize_weight_(size, 0))
        card.addSubview_(label)
        if text == value:
            window.label = label
    return window
