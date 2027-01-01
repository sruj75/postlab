class Refused(Exception):
    """The script asked for something that can't be done. The message is what it's told."""


def in_short(e: Exception) -> str:
    return getattr(e, "message", None) or getattr(e, "strerror", None) or str(e)
