"""Utility functions for Enea integration."""
import datetime
import logging

_LOGGER = logging.getLogger(__name__)


class EneaDataFetcher:
    """Fetch energy data without confusing errors with missing readings."""

    def __init__(self, api_client):
        self.client = api_client

    async def fetch_for_date_range(
        self, start_date, end_date, *, stop_on_empty=False, fail_on_gap=False
    ):
        """Fetch an inclusive range, optionally stopping at the first missing day."""
        daily_data = {}
        current_date = start_date
        seen_data = False
        while current_date <= end_date:
            readings = await self.client.async_download_csv(current_date.strftime("%d.%m.%Y"))
            if not readings:
                _LOGGER.warning("Enea has no readings for %s; it will be retried", current_date)
                # The most recent day is commonly delayed by Enea. Import the
                # available history and retry that day in the next daily poll.
                if fail_on_gap and seen_data and current_date < end_date:
                    raise ValueError(f"Missing Enea readings for {current_date}")
                if stop_on_empty or seen_data:
                    break
            else:
                seen_data = True
                daily_data[current_date] = readings
            current_date += datetime.timedelta(days=1)
        return daily_data
