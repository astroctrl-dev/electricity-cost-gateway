import asyncio

from .presentation import name_language


async def async_setup(hass, config):
    return True


async def async_setup_entry(hass, entry):
    from .const import DOMAIN, PLATFORM
    from .coordinator import ArvaCoordinator
    coordinator = ArvaCoordinator(hass, entry.data["tax_profile"], entry)
    await coordinator.async_setup()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    try:
        await coordinator.async_config_entry_first_refresh()
        language = name_language(entry, hass.config.language)
        await hass.config_entries.async_forward_entry_setups(entry, [PLATFORM])
    except BaseException:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        await coordinator.async_close()
        raise
    _listen_for_name_changes(hass, entry, coordinator, language)
    return True


def _listen_for_name_changes(hass, entry, coordinator, language):
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.const import EVENT_CORE_CONFIG_UPDATE
    from .const import PLATFORM

    lock = asyncio.Lock()

    async def refresh_names():
        nonlocal language
        async with lock:
            selected = name_language(entry, hass.config.language)
            if selected == language or entry.state != ConfigEntryState.LOADED:
                return
            # Re-register names via the entity platform. Keep the provider,
            # its request budget, and the coordinator's first refresh intact.
            # Losing the last sensor listener would cancel the scheduled poll.
            remove_listener = coordinator.async_add_listener(lambda: None)
            try:
                if await hass.config_entries.async_unload_platforms(entry, [PLATFORM]):
                    await hass.config_entries.async_forward_entry_setups(entry, [PLATFORM])
                    language = selected
            finally:
                remove_listener()

    async def options_changed(hass, updated_entry):
        await refresh_names()

    async def core_config_changed(event):
        await refresh_names()

    entry.async_on_unload(entry.add_update_listener(options_changed))
    entry.async_on_unload(hass.bus.async_listen(EVENT_CORE_CONFIG_UPDATE, core_config_changed))


async def async_unload_entry(hass, entry):
    from .const import DOMAIN, PLATFORM
    if not await hass.config_entries.async_unload_platforms(entry, [PLATFORM]):
        return False
    await hass.data[DOMAIN][entry.entry_id].async_close()
    hass.data[DOMAIN].pop(entry.entry_id, None)
    return True
