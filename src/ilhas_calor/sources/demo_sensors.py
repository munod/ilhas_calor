"""Sensores sintéticos para demonstrar a malha de 12 pontos.

ATENÇÃO: nenhum valor gerado aqui é uma medição real. Esses pontos existem apenas
para exercitar o pipeline e a interface enquanto os sensores físicos próprios não
estão instalados. Todo sensor recebe is_demo=True e aparece marcado no mapa, no
popup e no manifesto.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from ..models import Observation, Station
from ..timeutil import LOCAL_TZ, to_local

DEMO_DESCRIPTION = "Sensor sintético de demonstração — não é uma medição real."


@dataclass(frozen=True)
class DemoSpec:
    slug: str
    name: str
    latitude: float
    longitude: float
    offset_c: float
    phase_hours: float


DEMO_SPECS: tuple[DemoSpec, ...] = (
    DemoSpec("iraja", "Irajá (demo)", -22.8339, -43.3233, 2.8, -0.8),
    DemoSpec("madureira", "Madureira (demo)", -22.8758, -43.3419, 2.4, -0.4),
    DemoSpec("campo-grande", "Campo Grande (demo)", -22.9028, -43.5619, 1.7, 0.9),
    DemoSpec("ilha-governador", "Ilha do Governador (demo)", -22.8167, -43.2044, 0.2, -0.2),
    DemoSpec("copacabana", "Copacabana (demo)", -22.9719, -43.1883, -0.8, 0.6),
    DemoSpec("tijuca", "Tijuca (demo)", -22.9250, -43.2350, -1.6, 0.3),
    DemoSpec("santa-teresa", "Santa Teresa (demo)", -22.9281, -43.1931, -1.1, 0.7),
)


def demo_stations() -> list[Station]:
    return [
        Station(
            id=f"demo-{spec.slug}",
            name=spec.name,
            latitude=spec.latitude,
            longitude=spec.longitude,
            source="demo",
            is_demo=True,
            description=DEMO_DESCRIPTION,
        )
        for spec in DEMO_SPECS
    ]


def demo_temperature(spec: DemoSpec, reference_time: datetime) -> float:
    """Curva diurna suave e determinística, apenas para demonstração."""
    local = to_local(reference_time)
    hour = local.hour + local.minute / 60.0
    diurnal = 27.4 + 4.3 * math.sin(2 * math.pi * ((hour - spec.phase_hours) - 9.5) / 24.0)
    ripple = 0.25 * math.sin(2 * math.pi * (hour + spec.phase_hours) / 8.0)
    return round(diurnal + spec.offset_c + ripple, 1)


def generate_demo_observations(reference_times: list[datetime]) -> list[Observation]:
    stations = demo_stations()
    observations: list[Observation] = []
    for reference_time in reference_times:
        local_ref = to_local(reference_time).replace(tzinfo=LOCAL_TZ)
        for spec, station in zip(DEMO_SPECS, stations, strict=True):
            observations.append(
                Observation(
                    station=station,
                    observed_at=local_ref,
                    temperature_c=demo_temperature(spec, local_ref),
                    humidity_pct=None,
                    is_demo=True,
                )
            )
    return observations
