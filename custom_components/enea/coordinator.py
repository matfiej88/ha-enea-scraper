"""Data update coordinator for Enea integration."""
import asyncio
import datetime
import logging
from datetime import timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import get_last_statistics
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_EBOK_SESSION, CONF_SSO_COOKIES, CONF_USER_AGENT, TIMEZONE
from .entity_utils import find_enea_sensor_entities
from .utils import EneaDataFetcher
from .api import EneaAuthError

_LOGGER = logging.getLogger(__name__)


class EneaDataUpdateCoordinator(DataUpdateCoordinator):
    """Fetch complete days and retry unavailable data on subsequent updates."""

    def __init__(self, hass: HomeAssistant, api_client, entry, update_interval: timedelta):
        super().__init__(hass, _LOGGER, config_entry=entry, name="Enea Sensor", update_interval=update_interval)
        self.api_client = api_client
        self.data_fetcher = EneaDataFetcher(api_client)
        self.import_lock = asyncio.Lock()

    async def _async_update_data(self):
        today = datetime.datetime.now(TIMEZONE).date()
        end_date = today - timedelta(days=1)
        try:
            if not self.config_entry.data.get(CONF_USER_AGENT) or not (
                self.config_entry.data.get(CONF_SSO_COOKIES)
                or self.config_entry.data.get(CONF_EBOK_SESSION)
            ):
                raise EneaAuthError("Sign in to Moja Enea in a browser and provide its session")
            start_date, has_stats = await self._get_data_fetch_start_date(today)
            if start_date > end_date:
                return {}
            _LOGGER.info("Fetching Enea data from %s to %s", start_date, end_date)
            return await self.data_fetcher.fetch_for_date_range(
                start_date, end_date, stop_on_empty=has_stats
            )
        except EneaAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except Exception as err:
            raise UpdateFailed(f"Error fetching Enea data: {err}") from err

    async def async_keep_alive(self, _now):
        """Refresh the SSO and eBOK sessions between daily data imports."""
        try:
            await self.api_client.async_keep_alive()
        except EneaAuthError as err:
            _LOGGER.warning("Enea needs a new browser session: %s", err)
            self.config_entry.async_start_reauth(self.hass)
        except Exception:
            _LOGGER.exception("Enea session keep-alive failed")

    async def _get_data_fetch_start_date(self, today):
        """Resume at the last recorded day, including it for partial-day retries."""
        ids = await find_enea_sensor_entities(self.hass, self.config_entry)
        starts = []
        has_stats = False
        for statistic_id in ids:
            result = await get_instance(self.hass).async_add_executor_job(
                get_last_statistics, self.hass, 1, statistic_id, False, {"sum"}
            )
            stats = result.get(statistic_id, [])
            if stats:
                has_stats = True
                timestamp = stats[0]["start"]
                if isinstance(timestamp, (int, float)):
                    last = datetime.datetime.fromtimestamp(timestamp, TIMEZONE)
                else:
                    last = timestamp.astimezone(TIMEZONE)
                # Revisit the previous day as well, so delayed readings can
                # replace placeholders from older versions of the integration.
                starts.append(last.date() - timedelta(days=1))
            else:
                starts.append(today - timedelta(days=7))
        if not starts:
            starts.append(today - timedelta(days=7))
        return min(starts), has_stats
