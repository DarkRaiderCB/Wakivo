"""Portable preferences for the Glass timer's local exit shortcut."""
from string import ascii_uppercase

MODIFIERS = ("Control + Shift", "Option + Shift", "Command + Shift")
DEFAULT = (MODIFIERS[0], "G")


def validated(value):
    if (isinstance(value, (list, tuple)) and len(value) == 2
            and value[0] in MODIFIERS and value[1] in tuple(ascii_uppercase)):
        return tuple(value)
    return DEFAULT
