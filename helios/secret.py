"""A wrapper for identifying values, from the moment they're parsed until they're encrypted.

It prints as <redacted> everywhere: in a log line, an f-string, an exception message or a
debugger's repr. Getting the real value takes a deliberate call to .reveal(), which only the
vault makes, to encrypt it. So a stray log of a parsed row can't leak a phone number.
"""


class Secret:
    __slots__ = ("_value",)

    def __init__(self, value: str):
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self):
        return "<redacted>"

    __str__ = __repr__

    def __format__(self, spec):
        return "<redacted>"

    def __eq__(self, other):
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self):
        return hash(self._value)

    def __bool__(self):
        return bool(self._value)

    def __reduce__(self):
        raise TypeError("a Secret cannot be pickled")
