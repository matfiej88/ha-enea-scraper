"""Common utilities for sensor entities."""
import logging
from .api import EneaApiClient
from homeassistant.const import CONF_ID
from homeassistant.helpers import entity_registry as er
from .const import CONF_EBOK_SESSION, CONF_SSO_COOKIES, CONF_USER_AGENT

_LOGGER = logging.getLogger(__name__)

def create_api_client_from_config_entry(config_entry, hass=None):
    """Create an EneaApiClient instance from a config entry."""
    def save_cookies(cookies):
        if hass:
            hass.config_entries.async_update_entry(
                config_entry, data={**config_entry.data, CONF_SSO_COOKIES: cookies}
            )

    def save_ebok_session(session):
        if hass:
            hass.config_entries.async_update_entry(
                config_entry, data={**config_entry.data, CONF_EBOK_SESSION: session}
            )

    return EneaApiClient(
        config_entry.data.get(CONF_SSO_COOKIES),
        config_entry.data.get(CONF_USER_AGENT),
        config_entry.data.get(CONF_ID),
        on_cookies_changed=save_cookies,
        ebok_session=config_entry.data.get(CONF_EBOK_SESSION),
        on_ebok_session_changed=save_ebok_session,
    )


async def find_enea_sensor_entities(hass, config_entry):
    """Find all Enea sensor entities for a config entry."""
    entity_registry = er.async_get(hass)
    enea_sensors = []

    for entity in entity_registry.entities.values():
        if (entity.domain == "sensor" and
            entity.unique_id and
            entity.unique_id.startswith(f"enea_{config_entry.entry_id}")):
            enea_sensors.append(entity.entity_id)

    return enea_sensors


def get_entity_component_sensor(hass, entity_id):
    """Get sensor entity component by entity_id."""
    entity_component = hass.data.get("entity_components", {}).get("sensor")
    if entity_component:
        return entity_component.get_entity(entity_id)
    return None
