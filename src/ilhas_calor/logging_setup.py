"""Configuração central de logs: console + arquivo rotativo, com redaction de segredos.

Formato de cada linha (UTC):
    2026-12-27T23:45:00Z INFO [pid=12345] ilhas_calor.pipeline: Build iniciado...

- ``ILHAS_LOG_LEVEL`` (padrão ``INFO``) controla o nível; ``--debug`` nos comandos força ``DEBUG``.
- ``ILHAS_LOG_FILE`` (padrão ``logs/ilhas.log``, relativo a ``data_dir``) define o arquivo;
  vazio, ``-``, ``none`` ou ``off`` desativam o arquivo.
- Rotação por tamanho: ``ILHAS_LOG_MAX_MB`` (padrão 10) × ``ILHAS_LOG_BACKUPS`` (padrão 5).
- ``httpx``/``httpcore``/``rasterio`` ficam sempre em WARNING: URLs de REDEMET/INMET carregam
  segredos. Ainda assim, qualquer ocorrência conhecida de ``REDEMET_API_KEY``/``INMET_TOKEN``
  (e parâmetros ``api_key=``/``token=``) é substituída por ``***`` antes de chegar ao console,
  ao arquivo ou a qualquer handler.
"""

from __future__ import annotations

import logging
import re
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .config import Settings

LOG_FORMAT = "%(asctime)s %(levelname)s [pid=%(process)d] %(name)s: %(message)s"
LOG_DATEFMT = "%Y-%m-%dT%H:%M:%SZ"

# Loggers que nunca devem ir a DEBUG: podem incluir URLs completas com tokens/chaves.
ALWAYS_WARNING_LOGGERS = ("httpx", "httpcore", "rasterio", "rasterio.session", "urllib3")

_PARAM_RE = re.compile(r"(?i)\b(api_key|apikey|token|access_token|authorization)=([^&\s]+)")


class SecretRedactor:
    """Substitui segredos conhecidos e parâmetros sensíveis por ``***``."""

    def __init__(self, secrets: list[str] | tuple[str, ...] = ()) -> None:
        unique = {str(secret) for secret in secrets if secret and len(str(secret)) >= 3}
        self._secrets = tuple(sorted(unique, key=len, reverse=True))

    def redact(self, text: str) -> str:
        if not text:
            return text
        redacted = text
        for secret in self._secrets:
            redacted = redacted.replace(secret, "***")
        return _PARAM_RE.sub(lambda match: f"{match.group(1)}=***", redacted)


class SecretRedactionFilter(logging.Filter):
    """Redige a mensagem do ``LogRecord`` antes de qualquer handler (inclusive terceiros)."""

    def __init__(self, redactor: SecretRedactor) -> None:
        super().__init__()
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - formatação inválida de terceiros
            return True
        redacted = self.redactor.redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = None
        return True


class RedactingFormatter(logging.Formatter):
    """Formatter UTC que redige também o traceback e campos extras."""

    def __init__(self, redactor: SecretRedactor, fmt: str = LOG_FORMAT, datefmt: str = LOG_DATEFMT) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt)
        self.redactor = redactor
        self.converter = time.gmtime

    def format(self, record: logging.LogRecord) -> str:
        return self.redactor.redact(super().format(record))


def settings_redactor(settings: Settings) -> SecretRedactor:
    return SecretRedactor(
        [settings.redemet_api_key, settings.inmet_token, *settings.sensor_secret_values()]
    )


def _resolve_level(settings: Settings, debug: bool) -> tuple[int, str, bool]:
    """Retorna (nível numérico, nome canônico, se o nome original era inválido)."""
    requested = "DEBUG" if debug else str(settings.log_level or "INFO").strip().upper()
    value = logging.getLevelName(requested)
    if isinstance(value, int):
        return value, requested, False
    return logging.INFO, "INFO", True


def _remove_previous_handlers(root: logging.Logger) -> None:
    for handler in list(root.handlers):
        if getattr(handler, "_ilhas_handler", False):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:  # pragma: no cover - fechamento defensivo
                pass


def configure_logging(
    settings: Settings,
    *,
    debug: bool = False,
    stream=None,
    console: bool = True,
) -> dict:
    """Configura o logging raiz de forma idempotente.

    Retorna um resumo (``level``, ``file``, ``max_mb``, ``backups``, ``warnings``) para o
    banner do ``ilhas serve``. Pode ser chamada mais de uma vez (CLI, testes) sem duplicar
    handlers; handlers de terceiros (pytest, uvicorn em reload) são preservados.
    """
    root = logging.getLogger()
    level, level_name, invalid_level = _resolve_level(settings, debug)
    _remove_previous_handlers(root)
    root.setLevel(level)

    redactor = settings_redactor(settings)
    formatter = RedactingFormatter(redactor)
    redaction_filter = SecretRedactionFilter(redactor)
    warnings: list[str] = []

    if invalid_level:
        warnings.append(
            f"ILHAS_LOG_LEVEL inválido ({settings.log_level!r}); usando INFO. "
            "Valores aceitos: DEBUG, INFO, WARNING, ERROR, CRITICAL."
        )

    if console:
        stream_handler = logging.StreamHandler(stream or sys.stdout)
        stream_handler.setLevel(level)
        stream_handler.setFormatter(formatter)
        stream_handler.addFilter(redaction_filter)
        stream_handler._ilhas_handler = True  # type: ignore[attr-defined]
        root.addHandler(stream_handler)

    log_path: Path | None = settings.log_file_path
    file_attached: Path | None = None
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            max_bytes = max(1, int(settings.log_max_mb)) * 1024 * 1024
            backups = max(0, int(settings.log_backups))
            file_handler = RotatingFileHandler(
                log_path,
                maxBytes=max_bytes,
                backupCount=backups,
                encoding="utf-8",
                delay=True,
            )
            file_handler.setLevel(level)
            file_handler.setFormatter(formatter)
            file_handler.addFilter(redaction_filter)
            file_handler._ilhas_handler = True  # type: ignore[attr-defined]
            root.addHandler(file_handler)
            file_attached = log_path
        except OSError as exc:
            warnings.append(
                f"Não foi possível abrir o arquivo de log {log_path} ({type(exc).__name__}); seguindo só no console."
            )

    # Segredos nunca entram em DEBUG, mesmo quando o modo debug está ativo.
    for name in ALWAYS_WARNING_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

    for warning in warnings:
        logging.getLogger("ilhas_calor.logging_setup").warning("%s", warning)

    return {
        "level": level_name,
        "file": str(file_attached) if file_attached is not None else None,
        "max_mb": max(1, int(settings.log_max_mb)),
        "backups": max(0, int(settings.log_backups)),
        "warnings": warnings,
    }


__all__ = [
    "LOG_DATEFMT",
    "LOG_FORMAT",
    "RedactingFormatter",
    "SecretRedactionFilter",
    "SecretRedactor",
    "configure_logging",
    "settings_redactor",
]
