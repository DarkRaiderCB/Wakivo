"""CoreAudio mute by stable output UID. Never redirect a restore to another output."""
import ctypes as c
from functools import cache


def code(text):
    return int.from_bytes(text.encode("ascii"), "big")


class Address(c.Structure):
    _fields_ = [(name, c.c_uint32) for name in ("selector", "scope", "element")]


@cache
def library():
    return c.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")


def property_data(device, selector, data, scope="glob", write=False):
    address = Address(code(selector), code(scope), 0)
    size = c.c_uint32(c.sizeof(data))
    if write:
        status = library().AudioObjectSetPropertyData(
            device, c.byref(address), 0, None, size, c.byref(data))
    else:
        status = library().AudioObjectGetPropertyData(
            device, c.byref(address), 0, None, c.byref(size), c.byref(data))
    if status:
        raise OSError("Audio device property unavailable")
    return size.value


def uid(device):
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ref = c.c_void_p()
    property_data(device, "uid ", ref)
    if not ref.value:
        raise OSError("Missing audio UID")
    try:
        buf = c.create_string_buffer(4096)
        if not cf.CFStringGetCString(ref, buf, len(buf), 0x08000100):
            raise OSError("Unreadable audio UID")
        return buf.value.decode()
    finally:
        cf.CFRelease(ref)


def default_uid():
    device = c.c_uint32()
    property_data(1, "dOut", device)
    return uid(device.value)


def find(output):
    devices = (c.c_uint32 * 256)()
    count = property_data(1, "dev#", devices) // c.sizeof(c.c_uint32)
    for device in devices[:count]:
        try:
            if uid(device) == output:
                return device
        except OSError:
            continue
    raise OSError("Reconnect the original audio device")


def writable_output():
    output = default_uid()
    device = find(output)
    address = Address(code("mute"), code("outp"), 0)
    writable = c.c_ubyte()
    status = library().AudioObjectIsPropertySettable(
        device, c.byref(address), c.byref(writable))
    if status or not writable.value:
        raise OSError("No writable mute control")
    return output


def mute(output, value=None):
    device = find(output)
    if value is None:
        state = c.c_uint32()
        property_data(device, "mute", state, "outp")
        return bool(state.value)
    if type(value) is not bool or uid(device) != output:
        raise ValueError("Audio output changed")
    property_data(device, "mute", c.c_uint32(value), "outp", write=True)
