"""Wake the worker on IOKit power events. The worker always re-reads the lid."""
import ctypes as c

Pointer = c.c_void_p
UInt = c.c_uint32
Callback = c.CFUNCTYPE(None, Pointer, UInt, UInt, Pointer)


def bind(lib, name, result, *arguments):
    function = getattr(lib, name)
    function.restype = result
    function.argtypes = arguments
    return function


class Observer:
    def __init__(self, changed):
        self.changed = changed
        self.callback = Callback(self._notify)
        self.port = None
        self.notification = UInt()
        self.service = 0

    def _notify(self, *_):
        self.changed.set()

    def start(self):
        io = self.io = c.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        match = bind(io, "IOServiceMatching", Pointer, c.c_char_p)(b"IOPMrootDomain")
        if not match:
            raise OSError("No power domain")
        self.service = bind(io, "IOServiceGetMatchingService", UInt, UInt, Pointer)(0, match)
        self.port = bind(io, "IONotificationPortCreate", Pointer, UInt)(0)
        if not self.service or not self.port:
            raise OSError("No power notification port")
        source = bind(io, "IONotificationPortGetRunLoopSource", Pointer, Pointer)(self.port)
        if not source:
            raise OSError("No run loop source")
        loop = bind(cf, "CFRunLoopGetMain", Pointer)()
        common = Pointer.in_dll(cf, "kCFRunLoopCommonModes")
        bind(cf, "CFRunLoopAddSource", None, Pointer, Pointer, Pointer)(loop, source, common)
        register = bind(io, "IOServiceAddInterestNotification", UInt, Pointer, UInt,
                        c.c_char_p, Callback, Pointer, c.POINTER(UInt))
        if register(self.port, self.service, b"IOGeneralInterest", self.callback,
                    None, c.byref(self.notification)):
            raise OSError("Lid notification registration failed")

    def close(self):
        if self.notification.value:
            self.io.IOObjectRelease(self.notification)
            self.notification = UInt()
        if self.service:
            self.io.IOObjectRelease(self.service)
            self.service = 0
        if self.port:
            bind(self.io, "IONotificationPortDestroy", None, Pointer)(self.port)
            self.port = None
