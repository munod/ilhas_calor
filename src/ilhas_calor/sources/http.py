from __future__ import annotations

import httpx

from ..config import Settings


def make_client(settings: Settings) -> httpx.Client:
    return httpx.Client(
        timeout=settings.request_timeout_s,
        follow_redirects=True,
        headers={
            "User-Agent": settings.user_agent,
            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.7",
        },
    )


def response_text(response: httpx.Response) -> str:
    encoding = response.encoding or "utf-8"
    try:
        return response.content.decode(encoding, errors="replace")
    except LookupError:
        return response.content.decode("utf-8", errors="replace")
