"""Shared DJ2 save receipt for the owner console and hourly backup worker."""

from omk.labs.recovery.recovery_console import ConsoleError

DJ2_SAVE_COMMAND = "save-all flush"
DJ2_SAVE_TIMEOUT = 60
DJ2_SAVE_MARKER = "OMK_DJ2_SAVE_V1 main_thread=true"


def confirm_dj2_save(reply: str) -> str:
    """Return the vanilla save output only after DJ2Fix confirms the main thread."""
    message, marker, tail = reply.partition(DJ2_SAVE_MARKER)
    if (
        not marker
        or tail.strip()
        or "OMK_DJ2_SAVE_" in message
        or "Saving failed" in message
        or "Flushing completed" not in message
        or not message.rstrip().endswith("Saved the world")
    ):
        raise ConsoleError("DJ2 did not confirm a completed main-thread world save")
    return message.rstrip()
