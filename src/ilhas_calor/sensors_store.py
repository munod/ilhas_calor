"""Armazenamento de sensores próprios em CSV e utilidades de ingestão.

A ingestão HTTP (`POST /api/sensors/observations`) e a importação manual usam o mesmo arquivo
`data/sensors.csv` (formato longo). A escrita é feita sob lock de arquivo (`data/.sensors.lock`)
para não colidir com a leitura do pipeline; duplicatas exatas da mesma estação/instante não são
acrescentadas e valores corrigidos para a mesma chave são acrescentados (o último válido vence,
como no parser de importação).
"""

from __future__ import annotations

import csv
import fcntl
import logging
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime

from .config import Settings
from .timeutil import LOCAL_TZ, to_utc

logger = logging.getLogger(__name__)

SENSOR_CSV_HEADER: tuple[str, ...] = (
    "station_id",
    "name",
    "latitude",
    "longitude",
    "observed_at",
    "temperature_c",
    "humidity_pct",
)
REQUIRED_SENSOR_COLUMNS = frozenset(SENSOR_CSV_HEADER[:-1])


class SensorStoreError(RuntimeError):
    """Erro de armazenamento/consistência do CSV de sensores."""


@contextmanager
def sensor_file_lock(settings: Settings, *, exclusive: bool = True):
    """Lock interprocessos do CSV de sensores (compartilhado na leitura, exclusivo na escrita)."""
    path = settings.sensors_lock_file
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _utc_key(value: str | None) -> datetime | None:
    """Converte observed_at (com offset, Z ou sem offset = America/Sao_Paulo) em instante UTC."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    return to_utc(parsed)


def _format_number(value: float | None) -> str:
    if value is None:
        return ""
    # Até 6 casas: preserva coordenadas (~0,1 m) e evita falso "updated" por arredondamento.
    number = round(float(value), 6)
    text = f"{number:.6f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-0") else "0"


def _same_number(left: str | None, right: float | None) -> bool:
    if right is None:
        return left is None or str(left).strip() == ""
    try:
        return abs(float(str(left).replace(",", ".")) - float(right)) <= 1e-6
    except (TypeError, ValueError):
        return False


def _same_reading(existing: dict[str, str], reading: dict) -> bool:
    return (
        (existing.get("name") or "").strip() == str(reading["name"]).strip()
        and _same_number(existing.get("latitude"), reading["latitude"])
        and _same_number(existing.get("longitude"), reading["longitude"])
        and _same_number(existing.get("temperature_c"), reading["temperature_c"])
        and _same_number(existing.get("humidity_pct"), reading.get("humidity_pct"))
    )


def append_sensor_reading(settings: Settings, reading: dict) -> tuple[str, dict]:
    """Acrescenta uma leitura ao CSV de sensores de forma atômica e idempotente.

    ``reading`` deve conter station_id, name, latitude, longitude, observed_at (aware),
    temperature_c e humidity_pct (ou None). Retorna (status, detalhes), com status:
    ``created``, ``updated`` (mesma estação/instante com valores diferentes; o último vence)
    ou ``duplicate`` (conteúdo idêntico, nada é escrito).
    """
    path = settings.sensors_file
    path.parent.mkdir(parents=True, exist_ok=True)
    observed_utc = reading["observed_at"]
    if not isinstance(observed_utc, datetime) or observed_utc.tzinfo is None:
        raise SensorStoreError("observed_at precisa ser um datetime com fuso horário.")
    observed_utc = to_utc(observed_utc)
    observed_text = observed_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
    canonical = {
        "station_id": str(reading["station_id"]).strip(),
        "name": str(reading.get("name") or reading["station_id"]).strip(),
        "latitude": float(reading["latitude"]),
        "longitude": float(reading["longitude"]),
        "observed_at": observed_utc,
        "temperature_c": float(reading["temperature_c"]),
        "humidity_pct": None if reading.get("humidity_pct") is None else float(reading["humidity_pct"]),
    }
    row = {
        "station_id": canonical["station_id"],
        "name": canonical["name"],
        "latitude": _format_number(canonical["latitude"]),
        "longitude": _format_number(canonical["longitude"]),
        "observed_at": observed_text,
        "temperature_c": _format_number(canonical["temperature_c"]),
        "humidity_pct": _format_number(canonical["humidity_pct"]),
    }

    with sensor_file_lock(settings, exclusive=True):
        existing_rows = 0
        needs_header = not path.exists() or path.stat().st_size == 0
        has_same = False
        has_different = False
        if not needs_header:
            try:
                with path.open("r", encoding="utf-8-sig", newline="") as handle:
                    reader = csv.DictReader(handle)
                    headers = set(reader.fieldnames or [])
                    missing = REQUIRED_SENSOR_COLUMNS - headers
                    if missing:
                        raise SensorStoreError(
                            "Cabeçalho inválido em sensors.csv; colunas ausentes: "
                            + ", ".join(sorted(missing))
                        )
                    for existing in reader:
                        existing_rows += 1
                        if (existing.get("station_id") or "").strip() != canonical["station_id"]:
                            continue
                        existing_utc = _utc_key(existing.get("observed_at"))
                        if existing_utc is None or existing_utc != observed_utc:
                            continue
                        if _same_reading(existing, canonical):
                            has_same = True
                        else:
                            has_different = True
            except OSError as exc:
                raise SensorStoreError(f"Não foi possível ler {path}: {type(exc).__name__}") from exc

        if has_different:
            status = "updated"
        elif has_same:
            status = "duplicate"
        else:
            status = "created"
        if status != "duplicate":
            try:
                with path.open("a", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=list(SENSOR_CSV_HEADER))
                    if needs_header:
                        writer.writeheader()
                    writer.writerow(row)
                    handle.flush()
            except OSError as exc:
                raise SensorStoreError(f"Não foi possível gravar em {path}: {type(exc).__name__}") from exc
            existing_rows += 1

    details = {
        "file_rows": existing_rows,
        "stored": status != "duplicate",
    }
    return status, details


class SlidingWindowRateLimiter:
    """Limitador simples em memória por chave (estação): janela deslizante de 60 s."""

    def __init__(self, limit_per_minute: int, window_seconds: float = 60.0) -> None:
        self.limit = max(0, int(limit_per_minute))
        self.window_seconds = float(window_seconds)
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> tuple[bool, float]:
        """Retorna (permitido, segundos_sugeridos_para_retry)."""
        if self.limit <= 0:
            return True, 0.0
        instant = time.monotonic() if now is None else float(now)
        with self._lock:
            events = self._events.setdefault(key, deque())
            cutoff = instant - self.window_seconds
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self.limit:
                retry_after = max(0.0, self.window_seconds - (instant - events[0]))
                return False, retry_after
            events.append(instant)
            if len(self._events) > 2048:
                stale = [name for name, queue in self._events.items() if not queue or queue[-1] <= cutoff]
                for name in stale:
                    self._events.pop(name, None)
            return True, 0.0


__all__ = [
    "REQUIRED_SENSOR_COLUMNS",
    "SENSOR_CSV_HEADER",
    "SensorStoreError",
    "SlidingWindowRateLimiter",
    "append_sensor_reading",
    "sensor_file_lock",
]
