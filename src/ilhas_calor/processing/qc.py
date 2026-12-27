from __future__ import annotations

import math

from ..models import Observation

MIN_TEMPERATURE_C = -10.0
MAX_TEMPERATURE_C = 55.0


def sanitize_observation(obs: Observation) -> Observation | None:
    """Descarta temperaturas não finitas ou fora da faixa física plausível."""
    if not math.isfinite(obs.temperature_c):
        return None
    if not (MIN_TEMPERATURE_C <= obs.temperature_c <= MAX_TEMPERATURE_C):
        return None
    return obs
