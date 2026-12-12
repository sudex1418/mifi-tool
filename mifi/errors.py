"""Typed errors. Nothing is swallowed silently: every failure is classified."""


class MifiError(Exception):
    """Base class for every expected failure of the tool."""


class AdbDown(MifiError):
    """adb cannot see the device (unplugged, unauthorized, or rebooting)."""


class ApiDead(MifiError):
    """The admin web server answers nothing useful (empty body / non-ok reply)."""


class UssdError(MifiError):
    """USSD could not be sent or its result could not be read."""
