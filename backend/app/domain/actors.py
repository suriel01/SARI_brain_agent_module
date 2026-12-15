"""Who may run which physical tool."""
from dataclasses import dataclass, field

from .actions import ACTIVATE_SIREN, ALL_TOOLS


# Channels where an authenticated human (not a language model) confirms a proposal with the PIN.
HUMAN_CONFIRM_CHANNELS = frozenset({"rest", "telegram"})


def has_permission(user: dict, flag: str) -> bool:
    """An admin holds every permission; anyone else needs the flag set on their user record."""
    return user.get("role") == "admin" or bool(user.get(flag))


@dataclass(frozen=True)
class Actor:
    """Who is asking for a physical action, and through which channel."""

    name: str
    channel: str
    can_control_hardware: bool
    allowed_tools: frozenset = field(default=frozenset(ALL_TOOLS))

    @classmethod
    def from_user(cls, user: dict, channel: str) -> "Actor":
        return cls(
            name=str(user.get("username") or user.get("sub") or "unknown"),
            channel=channel,
            can_control_hardware=has_permission(user, "can_control_hardware"),
        )

    @classmethod
    def node(cls, node_id: str) -> "Actor":
        """An authenticated vision node may raise the alarm, never silence it or touch gates."""
        return cls(name=f"node:{node_id}", channel="node", can_control_hardware=True, allowed_tools=frozenset(ACTIVATE_SIREN))

    @classmethod
    def system(cls, name: str) -> "Actor":
        """The alarm itself (an entry delay ran out): may raise the siren, nothing else."""
        return cls(name=f"system:{name}", channel="system", can_control_hardware=True,
                   allowed_tools=frozenset(ACTIVATE_SIREN))

    def may_change_alarm_mode(self) -> bool:
        """Only a human with hardware permission arms or disarms; nodes and the system never do."""
        return self.can_control_hardware and self.channel not in ("node", "system")

    def may_confirm(self, tool_name: str) -> bool:
        """Confirming a proposed physical action is a human decision: REST or Telegram, never LLM/MCP/chat."""
        return self.channel in HUMAN_CONFIRM_CHANNELS and self.may_run(tool_name)

    def may_run(self, tool_name: str) -> bool:
        return self.can_control_hardware and tool_name in self.allowed_tools
