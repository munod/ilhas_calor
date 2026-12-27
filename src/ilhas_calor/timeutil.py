from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("America/Sao_Paulo")


def to_local(value: datetime) -> datetime:
    """Converte para o fuso de São Paulo. Datetimes sem fuso são tratados como locais."""
    if value.tzinfo is None:
        return value.replace(tzinfo=LOCAL_TZ)
    return value.astimezone(LOCAL_TZ)


def to_utc(value: datetime) -> datetime:
    """Converte para UTC. Datetimes sem fuso são tratados como horário local do Rio."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=LOCAL_TZ)
    return value.astimezone(UTC)


def floor_hour(value: datetime) -> datetime:
    value = to_local(value)
    return value.replace(minute=0, second=0, microsecond=0)


def parse_iso_local(value: str) -> datetime:
    """Interpreta ISO 8601; sem offset assume America/Sao_Paulo."""
    text = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    return to_local(parsed)


def snapshot_time_id(value: datetime) -> str:
    return to_local(value).strftime("%Y%m%dT%H%M")


def local_iso(value: datetime) -> str:
    return to_local(value).isoformat(timespec="seconds")


def minutes_apart(a: datetime, b: datetime) -> float:
    return abs((to_utc(a) - to_utc(b)).total_seconds()) / 60.0


def time_bucket(value: datetime, minutes: int) -> datetime:
    """Arredonda para baixo para um múltiplo de `minutes` dentro da hora."""
    value = to_local(value)
    minute = (value.minute // minutes) * minutes
    return value.replace(minute=minute, second=0, microsecond=0)


def add_minutes(value: datetime, minutes: int) -> datetime:
    return value + timedelta(minutes=minutes)
