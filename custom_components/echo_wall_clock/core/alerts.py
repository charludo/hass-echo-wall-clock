from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from .protocol import GadgetInfo

TOKEN_DIGITS = 10


class Kind(StrEnum):
    TIMER = "timer"
    ALARM = "alarm"
    REMINDER = "reminder"


@dataclass
class Alert:
    # `alert_id` is the caller's; `token` the clock's, always generated here. The
    # clock reads tokens as numbers, so any other token collides with all others.
    alert_id: str
    token: str
    kind: Kind
    at: datetime
    label: str | None = None

    def as_dict(self) -> dict:
        return {
            "alert_id": self.alert_id,
            "token": self.token,
            "kind": self.kind.value,
            "at": self.at.isoformat(),
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Alert:
        return cls(
            alert_id=data["alert_id"],
            token=data["token"],
            kind=Kind(data["kind"]),
            at=datetime.fromisoformat(data["at"]),
            label=data["label"],
        )


@dataclass
class ClockState:
    alerts: dict[str, Alert] = field(default_factory=dict)
    pending_deletes: set[str] = field(default_factory=set)
    indicator: bool = False
    info: GadgetInfo | None = None

    def new_token(self) -> str:
        taken = {a.token for a in self.alerts.values()} | self.pending_deletes
        while (token := str(secrets.randbelow(10**TOKEN_DIGITS)).zfill(TOKEN_DIGITS)) in taken:
            pass
        return token

    def as_dict(self) -> dict:
        return {
            "alerts": [a.as_dict() for a in self.alerts.values()],
            "pending_deletes": sorted(self.pending_deletes),
            "indicator": self.indicator,
            "info": self.info.as_dict() if self.info else None,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ClockState:
        alerts = [Alert.from_dict(a) for a in data["alerts"]]
        return cls(
            alerts={a.alert_id: a for a in alerts},
            pending_deletes=set(data["pending_deletes"]),
            indicator=data["indicator"],
            info=GadgetInfo.from_dict(data["info"]) if data["info"] else None,
        )
