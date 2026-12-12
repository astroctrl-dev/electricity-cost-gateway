from pathlib import Path
from datetime import datetime, timedelta, timezone
from contextlib import AsyncExitStack
import logging

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .arva_provider import ArvaProvider
from .arva_session import open_arva_fetcher
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


class ArvaCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, profile, config_entry):
        self.fetcher = None
        self.provider = None
        self.profile = profile
        self.config_entry = config_entry
        super().__init__(hass, _LOGGER, name=DOMAIN,
                         update_interval=timedelta(days=1))
        self._session_stack = None

    async def async_setup(self):
        stack = AsyncExitStack()
        try:
            self.fetcher = await stack.enter_async_context(open_arva_fetcher())
            self.provider = ArvaProvider(
                self.fetcher,
                Path(self.hass.config.path(".storage", "arva-tariff.json")))
            await self.provider.restore()
        except BaseException:
            await stack.aclose()
            self.fetcher = None
            raise
        self._session_stack = stack
        self.update_interval = timedelta(days=1)

    async def async_close(self):
        if self._session_stack is not None:
            await self._session_stack.aclose()
            self._session_stack = None
            self.fetcher = None

    async def _async_update_data(self):
        self.update_interval = timedelta(days=1)
        state = await self.provider.refresh()
        return state
