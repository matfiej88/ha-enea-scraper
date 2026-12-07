"""Config flow for Enea Scraper."""
import voluptuous as vol
import datetime
from homeassistant import config_entries
from homeassistant.const import CONF_USERNAME, CONF_PASSWORD, CONF_ID
from .const import TIMEZONE
import logging

_LOGGER = logging.getLogger(__name__)

class EneaConfigFlow(config_entries.ConfigFlow, domain="enea"):
    """Handle a config flow for Enea Scraper."""

    async def async_step_user(self, user_input=None):
        """Handle the initial step."""
        errors = {}
        if user_input is not None:
            # Validate credentials and fetch point_of_delivery_id
            try:
                from .api import EneaApiClient
                async with EneaApiClient(
                    user_input[CONF_USERNAME],
                    user_input[CONF_PASSWORD]
                ) as client:
                    # This will login and fetch the ID
                    await client.async_login()
                    pod_id = await client.async_fetch_point_of_delivery_id()

                    # Add the fetched ID to user_input
                    user_input[CONF_ID] = pod_id

                return self.async_create_entry(title="Enea Energy Meter", data=user_input)
            except Exception as e:
                _LOGGER.error(f"Failed to validate credentials or fetch ID: {e}")
                errors["base"] = "auth"

        data_schema = vol.Schema({
            vol.Required(CONF_USERNAME): str,
            vol.Required(CONF_PASSWORD): str,
        })

        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors
        )

    @staticmethod
    def async_get_options_flow(config_entry):
        """Return the options flow."""
        return EneaOptionsFlowHandler()


class EneaOptionsFlowHandler(config_entries.OptionsFlow):
    """Enea options flow."""

    async def async_step_init(self, user_input=None):
        """Manage the options."""
        errors = {}
        if user_input is not None:
            action = user_input.get("action")

            if action == "force_update":
                try:
                    await self._async_force_update()
                except Exception:
                    _LOGGER.exception("Enea refresh failed")
                    errors["base"] = "import_failed"
                else:
                    return self.async_create_entry(title="", data={})

            elif action == "force_reimport":
                try:
                    await self._async_force_reimport()
                except Exception:
                    _LOGGER.exception("Enea recheck failed")
                    errors["base"] = "import_failed"
                else:
                    return self.async_create_entry(title="", data={})

            elif action == "import_historical":
                return await self.async_step_historical_date()

            if not errors:
                return self.async_create_entry(title="", data={})

        data_schema = vol.Schema({
            vol.Optional("action"): vol.In({
                "force_update": "Force Update - Refresh data immediately",
                "force_reimport": "Check the last 7 days for missing statistics",
                "import_historical": "Import Historical Data - Import data from a specific date"
            })
        })

        return self.async_show_form(
            step_id="init",
            data_schema=data_schema,
            errors=errors,
            description_placeholders={
                "title": "Enea Integration Actions"
            }
        )

    async def _async_force_update(self):
        """Force update - trigger coordinator to fetch missing data immediately."""
        coordinator = self.hass.data["enea"][self.config_entry.entry_id]
        await coordinator.async_request_refresh()
        if not coordinator.last_update_success:
            raise RuntimeError("Enea refresh failed")

    async def async_step_historical_date(self, user_input=None):
        """Handle historical data import date selection."""
        errors = {}

        if user_input is not None:
            start_date_str = user_input.get("start_date")
            if start_date_str:
                try:
                    # Parse date string to datetime.date object
                    start_date = datetime.datetime.strptime(start_date_str, '%Y-%m-%d').date()
                except ValueError:
                    errors["start_date"] = "invalid_date"
                else:
                    if start_date >= datetime.datetime.now(TIMEZONE).date():
                        errors["start_date"] = "invalid_date"
                    else:
                        try:
                            await self._async_import_historical_data(start_date)
                        except Exception:
                            _LOGGER.exception("Historical Enea import failed")
                            errors["base"] = "import_failed"
                        else:
                            return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id="historical_date",
            data_schema=self._get_historical_date_schema(),
            errors=errors,
            description_placeholders={
                "title": "Historical Data Import",
                "description": "Rebuild statistics from this date through yesterday, including existing hours. Use YYYY-MM-DD."
            }
        )

    def _get_historical_date_schema(self):
        """Get the historical date schema."""
        return vol.Schema({
            vol.Required("start_date", default="2019-12-20"): str,
        })

    async def _async_force_reimport(self):
        """Recheck recent data without overwriting existing statistics."""
        today = datetime.datetime.now(TIMEZONE).date()
        await self._async_refresh_data_for_period(
            today - datetime.timedelta(days=7), today - datetime.timedelta(days=1)
        )

    async def _async_import_historical_data(self, start_date):
        """Import historical data from the specified start date."""
        today = datetime.datetime.now(TIMEZONE).date()
        await self._async_refresh_data_for_period(
            start_date, today - datetime.timedelta(days=1), rebuild=True
        )

    async def _async_refresh_data_for_period(self, start_date, end_date, *, rebuild=False):
        """Fetch data for a date range and push to sensors.

        Args:
            start_date: Start date (inclusive)
            end_date: End date (inclusive)
        """
        from .utils import EneaDataFetcher
        from .entity_utils import (
            create_api_client_from_config_entry,
            find_enea_sensor_entities,
            get_entity_component_sensor
        )

        # Create API client and fetch data
        async with create_api_client_from_config_entry(self.config_entry) as client:
            fetcher = EneaDataFetcher(client)

            _LOGGER.info(f"Fetching data from {start_date} to {end_date}")
            daily_data_dict = await fetcher.fetch_for_date_range(
                start_date, end_date, fail_on_gap=True
            )

        if not daily_data_dict:
            raise ValueError(f"No data fetched for period {start_date} to {end_date}")

        # Get sensors and push data
        enea_sensors = await find_enea_sensor_entities(self.hass, self.config_entry)

        if not enea_sensors:
            raise ValueError("No Enea sensors found in entity registry")

        from homeassistant.components.recorder import get_instance

        coordinator = self.hass.data["enea"][self.config_entry.entry_id]
        async with coordinator.import_lock:
            recorder = get_instance(self.hass)
            await recorder.async_block_till_done()
            plans = []
            for sensor_entity_id in enea_sensors:
                sensor = get_entity_component_sensor(self.hass, sensor_entity_id)
                if not sensor or not hasattr(sensor, "async_prepare_statistics"):
                    raise ValueError(f"Could not find sensor object for {sensor_entity_id}")
                statistics = await sensor.async_prepare_statistics(
                    sensor_entity_id, daily_data_dict, rebuild=rebuild
                )
                plans.append((sensor, sensor_entity_id, statistics))
            # Validate both sensors before queuing either import.
            for sensor, sensor_entity_id, statistics in plans:
                sensor.async_write_statistics(sensor_entity_id, statistics)
            await recorder.async_block_till_done()
