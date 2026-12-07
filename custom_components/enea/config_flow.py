"""Config flow for Enea Scraper."""
import voluptuous as vol
import datetime
from homeassistant import config_entries
from homeassistant.const import CONF_ID
from homeassistant.helpers import selector
from .const import CONF_EBOK_SESSION, CONF_SSO_COOKIES, CONF_USER_AGENT, TIMEZONE
from .api import EneaApiClient
from .session import parse_browser_session
import logging

_LOGGER = logging.getLogger(__name__)

class EneaConfigFlow(config_entries.ConfigFlow, domain="enea"):
    """Handle a config flow for Enea Scraper."""

    async def async_step_user(self, user_input=None):
        """Set up using a browser-authenticated Moja Enea session."""
        return await self._async_session_step("user", user_input)

    async def async_step_reauth(self, entry_data):
        """Ask for a new session when Enea authentication expires."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        return await self._async_session_step("reauth_confirm", user_input)

    async def _async_session_step(self, step_id, user_input):
        errors = {}
        if user_input is not None:
            try:
                cookies, user_agent, host = parse_browser_session(user_input["browser_curl"])
                ebok_session = cookies.get("EBOK_SESSION") if host == "ebok.enea.pl" else None
                sso_cookies = cookies if host == "moja.enea.pl" else {}
                async with EneaApiClient(sso_cookies, user_agent, ebok_session=ebok_session) as client:
                    await client.async_login()
                    pod_id = await client.async_fetch_point_of_delivery_id()
                    sso_cookies = client.sso_cookies
                    ebok_session = client.ebok_session
                data = {CONF_USER_AGENT: user_agent, CONF_ID: pod_id}
                if sso_cookies:
                    data[CONF_SSO_COOKIES] = sso_cookies
                if ebok_session:
                    data[CONF_EBOK_SESSION] = ebok_session
                if step_id == "reauth_confirm":
                    entry = self._get_reauth_entry()
                    # Preserve the selected delivery point for an existing entry.
                    data[CONF_ID] = entry.data.get(CONF_ID, pod_id)
                    return self.async_update_reload_and_abort(entry, data=data)
                return self.async_create_entry(title="Enea Energy Meter", data=data)
            except Exception as e:
                _LOGGER.error("Failed to validate Enea browser session: %s", e)
                errors["base"] = "auth"

        data_schema = vol.Schema({
            vol.Required("browser_curl"): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
        })

        return self.async_show_form(
            step_id=step_id, data_schema=data_schema, errors=errors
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
                        self._historical_progress_percent = -1
                        self._historical_task = self.hass.async_create_task(
                            self._async_import_historical_data(start_date)
                        )
                        return await self.async_step_historical_progress()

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

    async def async_step_historical_progress(self, user_input=None):
        """Keep the options flow open while the import runs in the background."""
        if not self._historical_task.done():
            return self.async_show_progress(
                step_id="historical_progress", progress_action="import_history",
                progress_task=self._historical_task,
            )
        try:
            self._historical_task.result()
        except Exception:
            _LOGGER.exception("Historical Enea import failed")
            return self.async_show_progress_done(next_step_id="historical_failed")
        return self.async_show_progress_done(next_step_id="historical_success")

    async def async_step_historical_success(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=dict(self.config_entry.options))
        return self.async_show_form(step_id="historical_success", data_schema=vol.Schema({}))

    async def async_step_historical_failed(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=dict(self.config_entry.options))
        return self.async_show_form(step_id="historical_failed", data_schema=vol.Schema({}))

    def _update_historical_progress(self, fraction):
        """Reserve the last five percent for validation and recorder writes."""
        percent = int(fraction * 95)
        if percent != self._historical_progress_percent:
            self._historical_progress_percent = percent
            self.async_update_progress(percent / 100)

    async def _async_force_reimport(self):
        """Recheck recent data without overwriting existing statistics."""
        today = datetime.datetime.now(TIMEZONE).date()
        await self._async_refresh_data_for_period(
            today - datetime.timedelta(days=7), today - datetime.timedelta(days=1)
        )

    async def _async_import_historical_data(self, start_date):
        """Fetch and commit each day, resuming after an interrupted import."""
        from homeassistant.components.recorder import get_instance
        from homeassistant.helpers.storage import Store
        from .entity_utils import find_enea_sensor_entities, get_entity_component_sensor

        today = datetime.datetime.now(TIMEZONE).date()
        end_date = today - datetime.timedelta(days=1)
        coordinator = self.hass.data["enea"][self.config_entry.entry_id]
        store = Store(self.hass, 1, f"enea_history_{self.config_entry.entry_id}")
        checkpoint = await store.async_load() or {}
        ppe = self.config_entry.data.get(CONF_ID)
        if checkpoint.get("start") != start_date.isoformat() or checkpoint.get("ppe") != ppe:
            checkpoint = {}
        try:
            last_day = datetime.date.fromisoformat(checkpoint["last_day"])
            first_day = datetime.date.fromisoformat(checkpoint["first_day"])
            if last_day < first_day or first_day < start_date or last_day > end_date:
                raise ValueError("Invalid checkpoint range")
            resume = last_day + datetime.timedelta(days=1)
        except (KeyError, TypeError, ValueError):
            checkpoint = {}
            first_day = None
            resume = start_date

        sensors = []
        for entity_id in await find_enea_sensor_entities(self.hass, self.config_entry):
            sensor = get_entity_component_sensor(self.hass, entity_id)
            if not sensor or not hasattr(sensor, "async_prepare_day"):
                raise ValueError(f"Could not find sensor object for {entity_id}")
            sensors.append((entity_id, sensor))
        if not sensors:
            raise ValueError("No Enea sensors found in entity registry")

        recorder = get_instance(self.hass)
        async with coordinator.import_lock:
            await recorder.async_block_till_done()

            async def save_day(day, readings):
                nonlocal first_day
                plans = []
                for entity_id, sensor in sensors:
                    statistics, adjustment = await sensor.async_prepare_day(entity_id, readings)
                    plans.append((entity_id, sensor, statistics, adjustment))
                for entity_id, sensor, statistics, adjustment in plans:
                    sensor.async_write_day(entity_id, statistics, adjustment)
                await recorder.async_block_till_done()
                for entity_id, sensor, statistics, adjustment in plans:
                    await sensor.async_verify_day(entity_id, statistics, adjustment)
                if first_day is None:
                    first_day = day
                # Checkpoint only after both recorder jobs have completed.
                await store.async_save({
                    "start": start_date.isoformat(), "ppe": ppe,
                    "first_day": first_day.isoformat(), "last_day": day.isoformat(),
                })

            def progress(fraction):
                if checkpoint and first_day is not None and resume <= end_date:
                    completed = (resume - first_day).days
                    remaining = (end_date - resume).days + 1
                    fraction = (completed + fraction * remaining) / (completed + remaining)
                self._update_historical_progress(fraction)

            if resume <= end_date:
                data = await coordinator.data_fetcher.fetch_for_date_range(
                    resume, end_date, continue_on_empty=True,
                    on_progress=progress, on_day=save_day,
                )
                if not data and not checkpoint:
                    raise ValueError(f"No Enea readings found from {start_date} to {end_date}")
            await store.async_remove()

    async def _async_refresh_data_for_period(self, start_date, end_date, *, rebuild=False, on_progress=None):
        """Fetch data for a date range and push to sensors.

        Args:
            start_date: Start date (inclusive)
            end_date: End date (inclusive)
        """
        from .entity_utils import (
            find_enea_sensor_entities,
            get_entity_component_sensor
        )

        coordinator = self.hass.data["enea"][self.config_entry.entry_id]
        _LOGGER.info("Fetching data from %s to %s", start_date, end_date)
        daily_data_dict = await coordinator.data_fetcher.fetch_for_date_range(
            start_date, end_date, fail_on_gap=True, on_progress=on_progress
        )

        if not daily_data_dict:
            raise ValueError(f"No data fetched for period {start_date} to {end_date}")
        if on_progress:
            self.async_update_progress(0.96)

        # Get sensors and push data
        enea_sensors = await find_enea_sensor_entities(self.hass, self.config_entry)

        if not enea_sensors:
            raise ValueError("No Enea sensors found in entity registry")

        from homeassistant.components.recorder import get_instance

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
            if on_progress:
                self.async_update_progress(0.99)
            # Validate both sensors before queuing either import.
            for sensor, sensor_entity_id, statistics in plans:
                sensor.async_write_statistics(sensor_entity_id, statistics)
            await recorder.async_block_till_done()
