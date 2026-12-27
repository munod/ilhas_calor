from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ilhas_calor.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    shutil.copytree(PROJECT_ROOT / "data" / "reference", data_dir / "reference")
    web_dir = tmp_path / "web_dist"
    web_dir.mkdir()
    return Settings(
        _env_file=None,
        data_dir=data_dir,
        web_dir=web_dir,
        demo_sensors=True,
        inmet_token="",
        redemet_api_key="",
        cors_origins="",
        request_timeout_s=5.0,
        refresh_minutes=0,
    )


def alerta_page_html(rows: list[tuple[str, str, str, str]]) -> str:
    """Monta uma página mínima no formato do relatório meteorológico do Alerta Rio.

    Cada linha é (dia, hora, temperatura, umidade).
    """
    body = []
    for day, time_text, temperature, humidity in rows:
        body.append(
            "<tr>"
            f"<td>{day}</td><td>{time_text}</td><td>-</td><td>-</td>"
            f"<td>{temperature}</td><td>-</td><td>{humidity}</td>"
            "</tr>"
        )
    return (
        "<html><body><table>"
        "<tr><th>Dia</th><th>Hora</th><th>Direção Vento</th><th>Velocidade Vento</th>"
        "<th>Temperatura</th><th>Pressão</th><th>Umidade</th></tr>"
        + "".join(body)
        + "</table></body></html>"
    )
