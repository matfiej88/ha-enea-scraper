"""The Enea Scraper integration."""
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.const import Platform
from homeassistant.helpers.event import async_track_time_interval
from datetime import timedelta

from .coordinator import EneaDataUpdateCoordinator
from .entity_utils import create_api_client_from_config_entry

PLATFORMS = [Platform.SENSOR]

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Enea from a config entry."""
    eneaApiClient = create_api_client_from_config_entry(entry, hass)

    coordinator = EneaDataUpdateCoordinator(
        hass,
        eneaApiClient,
        entry,
        update_interval=timedelta(days=1),
    )

    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await eneaApiClient.close()
        raise

    hass.data.setdefault("enea", {})
    hass.data["enea"][entry.entry_id] = coordinator

    entry.async_on_unload(async_track_time_interval(
        hass, coordinator.async_keep_alive, timedelta(minutes=10)
    ))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    coordinator = hass.data["enea"].get(entry.entry_id)
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        if coordinator:
            await coordinator.api_client.close()
        hass.data["enea"].pop(entry.entry_id, None)

    return unload_ok
