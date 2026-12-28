#!/usr/bin/env python3
"""Ponte USB serial → API de ingestão de sensores.

Lê linhas `ILHAS_SENSOR {json}` emitidas pelo firmware `firmware/esp32_sensor` na porta
serial e envia cada leitura por HTTP POST para `/api/sensors/observations`, acrescentando
`observed_at` (UTC do host), nome e coordenadas. O token nunca é impresso.

Exemplos:
    uv run python tools/serial_sensor_bridge.py --count 1
    uv run python tools/serial_sensor_bridge.py --port /dev/ttyUSB0 --api-url http://127.0.0.1:8765/api/sensors/observations
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import serial

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "ILHAS_SENSOR "


def _token_from_env_file(path: Path) -> str | None:
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() in ("ILHAS_SENSOR_TOKEN", "SENSOR_TOKEN"):
            value = value.strip().strip('"').strip("'")
            return value or None
    return None


def _resolve_token(cli_token: str | None) -> str | None:
    if cli_token:
        return cli_token
    env_token = os.environ.get("ILHAS_SENSOR_TOKEN") or os.environ.get("SENSOR_TOKEN")
    if env_token:
        return env_token.strip()
    return _token_from_env_file(ROOT / ".env")


def _utc_now_iso() -> str:
    return datetime.now(tz=UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Ponte serial → POST /api/sensors/observations")
    parser.add_argument("--port", default=os.environ.get("ILHAS_SERIAL_PORT", "/dev/ttyUSB0"))
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument(
        "--api-url",
        default=os.environ.get("ILHAS_SENSOR_API_URL", "http://127.0.0.1:8765/api/sensors/observations"),
    )
    parser.add_argument("--token", default=None, help="Token do sensor; padrão: ILHAS_SENSOR_TOKEN ou .env")
    parser.add_argument("--count", type=int, default=0, help="Número de leituras a enviar (0 = contínuo)")
    parser.add_argument("--timeout", type=float, default=45.0, help="Espera máxima por leitura (s)")
    parser.add_argument("--name", default="ESP32 fake (teste USB)")
    parser.add_argument("--lat", type=float, default=-22.9068)
    parser.add_argument("--lon", type=float, default=-43.1729)
    parser.add_argument("--station-id", default=None, help="Sobrescreve o station_id emitido pelo firmware")
    parser.add_argument("--observed-at", default=None, help="Horário ISO fixo (padrão: agora em UTC)")
    parser.add_argument("--dry-run", action="store_true", help="Mostra o payload sem enviar")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    token = _resolve_token(args.token)
    if not args.dry_run and not token:
        print("Erro: token ausente. Defina ILHAS_SENSOR_TOKEN (ou .env) ou passe --token.", file=sys.stderr)
        return 2
    if args.count < 0:
        print("Erro: --count deve ser >= 0.", file=sys.stderr)
        return 2

    print(f"[bridge] abrindo {args.port} @ {args.baud} bps; API: {args.api_url}")
    ser = serial.Serial(args.port, args.baud, timeout=0.5)
    sent = 0
    failures = 0
    try:
        with httpx.Client(timeout=10.0) as client:
            wait_started = time.monotonic()
            while args.count == 0 or sent < args.count:
                raw = ser.readline()
                if not raw:
                    if args.count and time.monotonic() - wait_started > args.timeout:
                        print(
                            f"Erro: nenhuma leitura ILHAS_SENSOR recebida em {args.timeout:.0f}s.",
                            file=sys.stderr,
                        )
                        return 1
                    continue
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                if not line.startswith(PREFIX):
                    print(f"[serial] {line}")
                    continue
                try:
                    reading = json.loads(line[len(PREFIX) :])
                    station_id = str(args.station_id or reading["station_id"])
                    temperature = float(reading["temperature_c"])
                    humidity = reading.get("humidity_pct")
                except (ValueError, KeyError, TypeError) as exc:
                    print(f"[bridge] linha inválida ignorada ({type(exc).__name__}): {line[:120]}")
                    continue
                payload = {
                    "station_id": station_id,
                    "name": args.name,
                    "latitude": args.lat,
                    "longitude": args.lon,
                    "observed_at": args.observed_at or _utc_now_iso(),
                    "temperature_c": temperature,
                }
                if humidity is not None:
                    payload["humidity_pct"] = float(humidity)
                if args.dry_run:
                    print("[dry-run] " + json.dumps(payload, ensure_ascii=False))
                    sent += 1
                    wait_started = time.monotonic()
                    continue
                try:
                    response = client.post(
                        args.api_url,
                        json=payload,
                        headers={"X-Sensor-Token": token or ""},
                    )
                except httpx.HTTPError as exc:
                    failures += 1
                    print(f"[bridge] falha HTTP ({type(exc).__name__}); leitura não enviada")
                    wait_started = time.monotonic()
                    continue
                try:
                    body = response.json()
                except ValueError:
                    body = {}
                status_text = body.get("status") or body.get("detail") or response.text[:160]
                print(
                    f"[bridge] POST {response.status_code} · {station_id} · "
                    f"T={temperature:.1f} °C · {status_text}"
                )
                if response.status_code not in (200, 201):
                    failures += 1
                sent += 1
                wait_started = time.monotonic()
    except serial.SerialException as exc:
        print(f"Erro de porta serial: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n[bridge] interrompido")
    finally:
        ser.close()
    if args.count and failures:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
