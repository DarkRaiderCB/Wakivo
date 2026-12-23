"""A temporary countdown on all screens. No power or security changes."""
import math
import time

import AppKit as A
from . import shortcut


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
    def drawRect_(self, rect):
        gradient = A.NSGradient.alloc().initWithColors_([
            rgb(.025, .05, .12, 1), rgb(.10, .28, .39, 1), rgb(.13, .09, .25, 1)
        ])
        gradient.drawInRect_angle_(self.bounds(), 32)


class WakivoGlassCard(A.NSView):
    def drawRect_(self, rect):
        path = A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            A.NSInsetRect(self.bounds(), 1, 1), 38, 38)
        gradient = A.NSGradient.alloc().initWithStartingColor_endingColor_(
            rgb(.95, .98, 1, .21), rgb(.53, .8, 1, .04))
        gradient.drawInBezierPath_angle_(path, -65)
        rgb(.84, .96, 1, .33).setStroke()
        path.stroke()


def matches(event, keys):
    shift = A.NSEventModifierFlagShift
    control = A.NSEventModifierFlagControl
    option = A.NSEventModifierFlagOption
    command = A.NSEventModifierFlagCommand
    mask = shift | control | option | command
    required = (control, option, command)[shortcut.MODIFIERS.index(keys[0])] | shift
    return ((event.modifierFlags() & mask) == required
            and (event.charactersIgnoringModifiers() or "").upper() == keys[1])


class WakivoTimerWindow(A.NSWindow):
    def canBecomeKeyWindow(self):
        return True

    def performKeyEquivalent_(self, event):
        if self.cover and matches(event, self.cover.keys):
            self.cover.dismiss()
            return True
        return False

    def keyDown_(self, event):
        self.performKeyEquivalent_(event)

    def mouseDown_(self, event):
        self.makeKeyWindow()


class Cover:
    def __init__(self, controller, keys, guard=False):
        self.controller = controller
        status = controller.status()
        self.generation = status.generation
        self.elapsed = status.remaining is None
        self.guard = guard
        self.monitor = None
        self.retry_after = 0.0
        self.hint = ("Other keys, clicks or scrolling lock your Mac" if guard
                     else "Use your exit shortcut to return")
        self.keys = keys
        self.windows = []
        self.clock = self.observer = None

    def start(self):
        if not self.value():
            return
        app = A.NSApplication.sharedApplication()
        self.observer = A.NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
            A.NSApplicationDidChangeScreenParametersNotification, None, None, self.rebuild)
        self.clock = A.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(1, True, self.tick)
        if self.guard:
            mask = (A.NSEventMaskKeyDown | A.NSEventMaskLeftMouseDown |
                    A.NSEventMaskRightMouseDown | A.NSEventMaskOtherMouseDown |
                    A.NSEventMaskScrollWheel)
            self.monitor = A.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                mask, self.handle_input)
        app.activateIgnoringOtherApps_(True)
        self.rebuild(None)

    def handle_input(self, event):
        # Only our own windows. Never observe keystrokes in other applications.
        if event.window() not in self.windows:
            return event
        if event.type() == A.NSEventTypeKeyDown and matches(event, self.keys):
            self.dismiss()
            return None
        now = time.monotonic()
        if now >= self.retry_after:
            self.retry_after = now + 2
            try:
                from .mac import lock_screen
                lock_screen()
            except (ImportError, AttributeError, OSError):
                self.hint = "Lock failed. Press Control + Command + Q"
                for window in self.windows:
                    window.hint.setStringValue_(self.hint)
        return None

    def value(self):
        return clock_text(self.controller.status(), self.generation)

    def rebuild(self, notification):
        if not self.clock:
            return
        old = self.windows
        self.windows = []
        for screen in A.NSScreen.screens():
            window = build_window(screen, self)
            self.windows.append(window)
        self.tick(None)
        for window in self.windows:
            window.orderFrontRegardless()
        if self.windows and A.NSApplication.sharedApplication().isActive():
            self.windows[0].makeKeyWindow()
        self.remove(old)

    def remove(self, windows):
        for window in windows:
            window.cover = None
            window.orderOut_(None)

    def dismiss(self):
        if self.monitor is not None:
            A.NSEvent.removeMonitor_(self.monitor)
            self.monitor = None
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


def show(controller, keys, guard=False):
    cover = Cover(controller, keys, guard)
    try:
        cover.start()
    except Exception:
        cover.dismiss()
        raise


def build_window(screen, cover):
    value = cover.value() or "Ended"
    window = WakivoTimerWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        screen.frame(), A.NSWindowStyleMaskBorderless, A.NSBackingStoreBuffered, False)
    window.setReleasedWhenClosed_(False)
    window.cover = cover
    window.setLevel_(A.NSScreenSaverWindowLevel)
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
    title = "WAKIVO    /    ELAPSED" if cover.elapsed else "WAKIVO    /    TIME LEFT"
    for text, size, y in ((title, 13, 150),
                          (value, 68, 62), (cover.hint, 14, 23)):
        label = A.NSTextField.labelWithString_(text)
        label.setFrame_(((0, y), (420, size * 1.3)))
        label.setAlignment_(A.NSTextAlignmentCenter)
        label.setTextColor_(rgb(.88, .95, 1, 1))
        size = min(size, 630 / len(text))
        label.setFont_(A.NSFont.monospacedDigitSystemFontOfSize_weight_(size, 0))
        card.addSubview_(label)
        if text == cover.hint:
            window.hint = label
        if text == value:
            window.label = label
    return window
