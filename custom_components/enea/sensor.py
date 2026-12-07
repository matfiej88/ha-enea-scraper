"""Energy statistics sensors for Enea."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import math

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType, StatisticMetaData
from homeassistant.components.recorder.statistics import async_import_statistics, statistics_during_period
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy
from homeassistant.core import callback
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .statistics import build_statistics, later_statistics_adjustment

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
            for day in sorted(daily_data_dict):
                readings = daily_data_dict[day]
                if not readings:
                    continue
                # Revisit overlapping days too: older versions could have
                # recorded zero placeholders before Enea published the data.
                statistics, adjustment = await self.async_prepare_day(statistic_id, readings)
                self.async_write_day(statistic_id, statistics, adjustment)
                await recorder.async_block_till_done()
                await self.async_verify_day(statistic_id, statistics, adjustment)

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

    async def async_prepare_day(self, statistic_id, readings):
        """Prepare one day's import and the offset for any later statistics."""
        recorder = get_instance(self.hass)
        first = min(reading["start"].astimezone(timezone.utc) for reading in readings)
        last = max(reading["start"].astimezone(timezone.utc) for reading in readings)

        async def query(start, end):
            data = await recorder.async_add_executor_job(
                statistics_during_period, self.hass, start, end,
                {statistic_id}, "hour", {"energy": "kWh"}, {"sum"},
            )
            return data.get(statistic_id, [])

        context = await query(first - timedelta(days=2), last + timedelta(hours=1))
        if not any(row["start"] < first.timestamp() for row in context):
            older = await query(datetime(1970, 1, 1, tzinfo=timezone.utc), first)
            if older:
                context.insert(0, older[-1])
        # Find only the next later statistic, without loading years of future
        # hourly rows for every imported day.
        search_start = last + timedelta(hours=1)
        limit = max(search_start, datetime.now(timezone.utc) + timedelta(days=1))
        window_days = 7
        later = []
        while search_start < limit:
            search_end = min(search_start + timedelta(days=window_days), limit)
            later = await query(search_start, search_end)
            if later:
                break
            search_start = search_end
            window_days *= 2
        if not later:
            later = await query(search_start, None)
        if later:
            context.append(later[0])

        statistics = build_statistics(readings, context, self._data_key, rebuild=True)
        adjustment = later_statistics_adjustment(statistics, context)
        return statistics, adjustment

    @callback
    def async_write_day(self, statistic_id, statistics, adjustment):
        """Queue one day and adjust the later cumulative sums if necessary."""
        self.async_write_statistics(statistic_id, statistics)
        if adjustment:
            start, delta = adjustment
            get_instance(self.hass).async_adjust_statistics(statistic_id, start, delta, "kWh")

    async def async_verify_day(self, statistic_id, statistics, adjustment):
        """Verify recorder writes before marking this day as completed."""
        if not statistics:
            return
        recorder = get_instance(self.hass)
        first = statistics[0]["start"]
        last = statistics[-1]["start"]
        result = await recorder.async_add_executor_job(
            statistics_during_period, self.hass, first, last + timedelta(hours=1),
            {statistic_id}, "hour", {"energy": "kWh"}, {"sum"},
        )
        recorded = {row["start"]: row.get("sum") for row in result.get(statistic_id, [])}
        for statistic in statistics:
            value = recorded.get(statistic["start"].timestamp())
            if value is None or not math.isclose(value, statistic["sum"], rel_tol=0, abs_tol=1e-6):
                raise RuntimeError(f"Recorder failed to save statistics for {statistic_id}")
        if adjustment:
            start, _ = adjustment
            result = await recorder.async_add_executor_job(
                statistics_during_period, self.hass, start, start + timedelta(hours=1),
                {statistic_id}, "hour", {"energy": "kWh"}, {"sum"},
            )
            rows = result.get(statistic_id, [])
            if not rows or rows[0].get("sum") is None or not math.isclose(
                rows[0]["sum"], statistics[-1]["sum"], rel_tol=0, abs_tol=1e-6
            ):
                raise RuntimeError(f"Recorder failed to align later statistics for {statistic_id}")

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
