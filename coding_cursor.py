"""Shared validation for opaque provider Interaction cursor components."""

MAX_INTERACTION_ID_LENGTH = 256
MAX_CONTINUATION_TOKEN_LENGTH = 8192


def valid_cursor_component(value, *, maximum):
    """Validate bounded opaque strings without normalizing their contents."""
    if type(maximum) is not int or maximum < 1:
        return False
    return (
        isinstance(value, str)
        and 0 < len(value) <= maximum
        and not any(ord(char) < 0x20 or 0x7f <= ord(char) <= 0x9f for char in value)
    )
