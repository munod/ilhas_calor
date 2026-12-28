from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest

from ilhas_calor.config import Settings
from ilhas_calor.logging_setup import configure_logging


def _settings(tmp_path: Path, **overrides) -> Settings:
    defaults = dict(
        _env_file=None,
        data_dir=tmp_path / "data",
        web_dir=tmp_path / "web",
        refresh_minutes=0,
        demo_sensors=True,
        inmet_token="",
        redemet_api_key="",
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _ilhas_handlers() -> list[logging.Handler]:
    return [h for h in logging.getLogger().handlers if getattr(h, "_ilhas_handler", False)]


def _cleanup_logging() -> None:
    root = logging.getLogger()
    for handler in _ilhas_handlers():
        root.removeHandler(handler)
        handler.close()
    root.setLevel(logging.WARNING)


def _flush_handlers() -> None:
    for handler in _ilhas_handlers():
        handler.flush()


@pytest.fixture(autouse=True)
def _restore_logging():
    previous_level = logging.getLogger().level
    yield
    _cleanup_logging()
    logging.getLogger().setLevel(previous_level)


def test_configure_logging_writes_rotating_file_with_format_and_levels(tmp_path: Path) -> None:
    settings = _settings(tmp_path, log_file="logs/test.log", log_level="INFO", log_max_mb=1, log_backups=2)
    info = configure_logging(settings, console=False)
    log_path = settings.log_file_path
    assert log_path == settings.data_dir / "logs" / "test.log"
    assert info["level"] == "INFO"
    assert info["file"] == str(log_path)
    assert info["max_mb"] == 1 and info["backups"] == 2
    handlers = _ilhas_handlers()
    assert len(handlers) == 1
    assert isinstance(handlers[0], RotatingFileHandler)
    assert handlers[0].maxBytes == 1 * 1024 * 1024
    assert handlers[0].backupCount == 2

    logger = logging.getLogger("ilhas_calor.teste")
    logger.debug("mensagem de debug oculta no INFO")
    logger.info("coleta concluída com %d pontos", 14)
    _flush_handlers()

    text = log_path.read_text(encoding="utf-8")
    assert "INFO [pid=" in text
    assert "ilhas_calor.teste: coleta concluída com 14 pontos" in text
    assert "mensagem de debug oculta" not in text
    assert re.search(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z INFO \[pid=\d+\]", text, re.MULTILINE)

    # Reconfigurar não duplica handlers; debug=True força DEBUG.
    info_debug = configure_logging(settings, debug=True, console=False)
    assert info_debug["level"] == "DEBUG"
    assert len(_ilhas_handlers()) == 1
    logger.debug("agora visível em debug")
    _flush_handlers()
    text = log_path.read_text(encoding="utf-8")
    assert "DEBUG [pid=" in text
    assert "agora visível em debug" in text


def test_configure_logging_redacts_known_secrets_params_and_tracebacks(tmp_path: Path) -> None:
    secret_redemet = "chave-redemet-super-secreta-123"
    secret_inmet = "token-inmet-secreto-xyz"
    secret_sensor_a = "token-sensor-secreto-aaa"
    secret_sensor_b = "token-sensor-secreto-bbb"
    settings = _settings(
        tmp_path,
        log_level="DEBUG",
        redemet_api_key=secret_redemet,
        inmet_token=secret_inmet,
        sensor_token=secret_sensor_a,
        sensor_tokens=f"esp32-01:{secret_sensor_b}",
        log_file="logs/redacao.log",
    )
    configure_logging(settings, console=False)
    logger = logging.getLogger("ilhas_calor.teste.redacao")
    logger.info("GET https://api-redemet.decea.mil.br/mensagens/metar/SBGL?api_key=%s&data_ini=1", secret_redemet)
    logger.info("INMET https://apitempo.inmet.gov.br/token/estacao/2026-12-27/2026-12-27/A652/%s", secret_inmet)
    logger.info("parâmetro genérico token=abc123XYZ e api_key=outro-segredo")
    logger.info("sensor recusou token %s e o mapa %s", secret_sensor_a, secret_sensor_b)
    try:
        raise RuntimeError(f"falha em https://exemplo.test/x?api_key={secret_redemet}")
    except RuntimeError:
        logger.exception("erro ao consultar fonte")
    _flush_handlers()

    text = settings.log_file_path.read_text(encoding="utf-8")
    assert secret_redemet not in text
    assert secret_inmet not in text
    assert secret_sensor_a not in text
    assert secret_sensor_b not in text
    assert "abc123XYZ" not in text
    assert "outro-segredo" not in text
    assert "api_key=***" in text
    assert "token=***" in text
    assert "RuntimeError" in text  # traceback preservado, mas redigido
    assert text.count("***") >= 4


def test_configure_logging_can_disable_file_and_handles_invalid_level(tmp_path: Path) -> None:
    settings = _settings(tmp_path, log_file="-", log_level="NAO_EXISTE")
    info = configure_logging(settings, console=False)
    assert settings.log_file_path is None
    assert info["file"] is None
    assert info["level"] == "INFO"
    assert info["warnings"]
    assert _ilhas_handlers() == []

    custom = _settings(tmp_path, log_file="/tmp/opencode/ilhas_log_absoluto.log")
    assert custom.log_file_path == Path("/tmp/opencode/ilhas_log_absoluto.log")


def test_httpx_and_httpcore_never_go_to_debug(tmp_path: Path) -> None:
    settings = _settings(tmp_path, log_level="DEBUG", log_file="logs/debug.log")
    configure_logging(settings, debug=True, console=False)
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING
    assert logging.getLogger("rasterio").level == logging.WARNING
