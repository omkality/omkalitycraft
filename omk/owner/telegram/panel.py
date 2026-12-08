"""Remember the owner panel's Telegram message across service restarts."""

from omk.owner.admin import AdminError, _private_path, _read_json, _write_private


class PanelState:
    """Persist only the message ID for the configured bot and private chat."""

    def __init__(self, private, identity):
        self.private = private
        self.identity = identity
        self.path = _private_path(private, "telegram-panel.json")

    def load(self):
        """Read the message ID if this bot and owner previously opened a panel."""
        if not self.path.exists():
            return None
        data = _read_json(self.path, self.private)
        if (
            set(data) != {"schema", "bot_id", "owner_id", "message_id"}
            or data["schema"] != 1
            or type(data["message_id"]) is not int
            or data["message_id"] <= 0
        ):
            raise AdminError("Invalid Telegram panel state")
        if (data["bot_id"], data["owner_id"]) != (
            self.identity.bot_id,
            self.identity.owner_id,
        ):
            return None
        return data["message_id"]

    def save(self, message_id):
        """Record a newly sent panel message in the private owner directory."""
        _write_private(
            self.path,
            self.private,
            {
                "schema": 1,
                "bot_id": self.identity.bot_id,
                "owner_id": self.identity.owner_id,
                "message_id": message_id,
            },
        )
