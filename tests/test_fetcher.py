"""Tests for missing days and request failures."""
import importlib.util
from datetime import date
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "enea_utils", Path(__file__).parents[1] / "custom_components/enea/utils.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Client:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def async_download_csv(self, day):
        self.calls.append(day)
        response = self.responses[day]
        if isinstance(response, Exception):
            raise response
        return response


class FetcherTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_day_stops_before_newer_days(self):
        client = Client({"01.01.2025": [1], "02.01.2025": []})
        result = await module.EneaDataFetcher(client).fetch_for_date_range(date(2025, 1, 1), date(2025, 1, 3))
        self.assertEqual(result, {date(2025, 1, 1): [1]})
        self.assertEqual(client.calls, ["01.01.2025", "02.01.2025"])

    async def test_error_is_not_an_empty_day(self):
        client = Client({"01.01.2025": TimeoutError("timeout")})
        with self.assertRaises(TimeoutError):
            await module.EneaDataFetcher(client).fetch_for_date_range(date(2025, 1, 1), date(2025, 1, 2))

    async def test_historical_gap_is_reported(self):
        client = Client({"01.01.2025": [1], "02.01.2025": []})
        with self.assertRaises(ValueError):
            await module.EneaDataFetcher(client).fetch_for_date_range(
                date(2025, 1, 1), date(2025, 1, 3), fail_on_gap=True
            )

    async def test_history_can_finish_before_delayed_last_day(self):
        client = Client({"01.01.2025": [1], "02.01.2025": []})
        result = await module.EneaDataFetcher(client).fetch_for_date_range(
            date(2025, 1, 1), date(2025, 1, 2), fail_on_gap=True
        )
        self.assertEqual(result, {date(2025, 1, 1): [1]})

    async def test_historical_fetch_saves_each_day_and_continues_across_empty_days(self):
        client = Client({"01.01.2025": [1], "02.01.2025": [], "03.01.2025": [3]})
        saved = []

        async def save_day(day, readings):
            saved.append((day, readings, list(client.calls)))

        result = await module.EneaDataFetcher(client).fetch_for_date_range(
            date(2025, 1, 1), date(2025, 1, 3), continue_on_empty=True, on_day=save_day
        )
        self.assertEqual(result, {date(2025, 1, 1): [1], date(2025, 1, 3): [3]})
        self.assertEqual(saved[0][2], ["01.01.2025"])
        self.assertEqual(saved[1][0], date(2025, 1, 3))

    async def test_no_data_yet_can_skip_initial_empty_days(self):
        client = Client({"01.01.2025": [], "02.01.2025": [1]})
        result = await module.EneaDataFetcher(client).fetch_for_date_range(date(2025, 1, 1), date(2025, 1, 2))
        self.assertEqual(result, {date(2025, 1, 2): [1]})

    async def test_existing_series_stops_on_first_empty_day(self):
        client = Client({"01.01.2025": []})
        result = await module.EneaDataFetcher(client).fetch_for_date_range(date(2025, 1, 1), date(2025, 1, 2), stop_on_empty=True)
        self.assertEqual(result, {})
        self.assertEqual(len(client.calls), 1)

    async def test_initial_clamped_date_is_re_requested_once(self):
        client = Client({
            "20.12.2019": module.EneaDateOutOfRange(date(2019, 12, 20), date(2022, 7, 1)),
            "01.07.2022": [1],
            "02.07.2022": [2],
        })
        result = await module.EneaDataFetcher(client).fetch_for_date_range(
            date(2019, 12, 20), date(2022, 7, 2), fail_on_gap=True
        )
        self.assertEqual(result, {date(2022, 7, 1): [1], date(2022, 7, 2): [2]})
        self.assertEqual(client.calls, ["20.12.2019", "01.07.2022", "02.07.2022"])

    async def test_progress_uses_actual_start_after_clamp(self):
        client = Client({
            "20.12.2019": module.EneaDateOutOfRange(date(2019, 12, 20), date(2022, 7, 1)),
            "01.07.2022": [1],
            "02.07.2022": [2],
        })
        progress = []
        await module.EneaDataFetcher(client).fetch_for_date_range(
            date(2019, 12, 20), date(2022, 7, 2),
            fail_on_gap=True, on_progress=progress.append,
        )
        self.assertEqual(progress, [0.5, 1.0])

    async def test_clamped_date_does_not_skip_internal_gaps(self):
        client = Client({"01.07.2022": [1], "02.07.2022": module.EneaDateOutOfRange(date(2022, 7, 2), date(2022, 7, 3))})
        with self.assertRaises(module.EneaDateOutOfRange):
            await module.EneaDataFetcher(client).fetch_for_date_range(
                date(2022, 7, 1), date(2022, 7, 3), fail_on_gap=True
            )

    async def test_clamp_is_not_followed_outside_requested_range(self):
        client = Client({
            "20.12.2019": module.EneaDateOutOfRange(date(2019, 12, 20), date(2022, 7, 1))
        })
        with self.assertRaises(module.EneaDateOutOfRange):
            await module.EneaDataFetcher(client).fetch_for_date_range(
                date(2019, 12, 20), date(2020, 1, 1), fail_on_gap=True
            )
