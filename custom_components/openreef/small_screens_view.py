"""The one address a small screen's key opens."""
from __future__ import annotations

from collections.abc import Mapping

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from . import small_screens


class SmallScreenView(HomeAssistantView):
    """OpenReef checks its own key here, so no Home Assistant login is needed or looked at."""

    url = "/api/openreef/screen/v1/{name}"
    name = "api:openreef:screen"
    requires_auth = False
    cors_allowed = False

    def __init__(self, hass: HomeAssistant, actions: Mapping[str, tuple[str, small_screens.Action]]) -> None:
        self.hass, self.actions = hass, actions

    async def get(self, request: web.Request, name: str) -> web.Response:
        status, answer = await small_screens.async_answer(
            self.hass, self.actions, request.method, name, request.headers.get(small_screens.HEADER, ""),
            request.content.read, request.remote)
        return self.json(answer, status, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    post = get
