"""Energy statistics sensors for Enea."""
from __future__ import annotations

from datetime import datetime, timezone
import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType, StatisticMetaData
from homeassistant.components.recorder.statistics import async_import_statistics, statistics_during_period
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy
from homeassistant.core import callback
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .statistics import build_statistics

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data["enea"][entry.entry_id]
    async_add_entities([
        EneaConsumptionSensor(coordinator),
        EneaEnergyReturnedSensor(coordinator),
    ])


class EneaBaseSensor(CoordinatorEntity, SensorEntity):
    """A sensor whose hourly statistics come from the Enea portal."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_icon = "mdi:flash"

    def __init__(self, coordinator, data_key, name):
        super().__init__(coordinator)
        self._data_key = data_key
        self._attr_name = name
        self._attr_unique_id = f"enea_{coordinator.config_entry.entry_id}_{data_key}"

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(async_at_started(self.hass, self._import_initial_data))

    @callback
    def _import_initial_data(self, _hass):
        if self.coordinator.last_update_success and self.coordinator.data:
            self.hass.async_create_task(self.async_import_statistics_direct(
                self.entity_id, self.coordinator.data
            ))

    @callback
    def _handle_coordinator_update(self):
        super()._handle_coordinator_update()
        if self.coordinator.last_update_success and self.coordinator.data:
            self.hass.async_create_task(self.async_import_statistics_direct(
                self.entity_id, self.coordinator.data
            ))

    @property
    def native_value(self):
        """Do not generate current-day statistics from a delayed reading."""
        return None

    async def async_import_statistics_direct(self, statistic_id, daily_data_dict):
        async with self.coordinator.import_lock:
            recorder = get_instance(self.hass)
            # Recorder imports are queued, so wait before reading or releasing the lock.
            await recorder.async_block_till_done()
            statistics = await self.async_prepare_statistics(statistic_id, daily_data_dict)
            self.async_write_statistics(statistic_id, statistics)
            await recorder.async_block_till_done()

    async def async_prepare_statistics(self, statistic_id, daily_data_dict, *, rebuild=False):
        """Prepare and validate an import without writing to the recorder."""
        readings = [reading for day in daily_data_dict.values() for reading in day]
        if not readings:
            return []
        recorder = get_instance(self.hass)
        existing = await recorder.async_add_executor_job(
            statistics_during_period, self.hass,
            datetime(1970, 1, 1, tzinfo=timezone.utc), None,
            {statistic_id}, "hour", {"energy": "kWh"}, {"sum"},
        )
        return build_statistics(readings, existing.get(statistic_id, []), self._data_key, rebuild=rebuild)

    @callback
    def async_write_statistics(self, statistic_id, statistics):
        """Queue a prepared import on the recorder thread."""
        if not statistics:
            return
        metadata = StatisticMetaData(
            has_mean=False, has_sum=True, name=self._attr_name, source="recorder",
            statistic_id=statistic_id, unit_of_measurement=self.native_unit_of_measurement,
            unit_class="energy", mean_type=StatisticMeanType.NONE,
        )
        async_import_statistics(self.hass, metadata, statistics)
        _LOGGER.info("Queued %s statistics for %s", len(statistics), statistic_id)


class EneaConsumptionSensor(EneaBaseSensor):
    def __init__(self, coordinator):
        super().__init__(coordinator, "consumed", "Enea Energy Consumed")


class EneaEnergyReturnedSensor(EneaBaseSensor):
    def __init__(self, coordinator):
        super().__init__(coordinator, "returned", "Enea Energy Returned")
