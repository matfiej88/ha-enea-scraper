"""Utility functions for Enea integration."""
import datetime
import logging

_LOGGER = logging.getLogger(__name__)


class EneaDateOutOfRange(ValueError):
    """The portal returned a different day instead of the requested day."""

    def __init__(self, requested, returned):
        self.requested = requested
        self.returned = returned
        super().__init__(f"Enea returned {returned} for requested date {requested}")


class EneaDataFetcher:
    """Fetch energy data without confusing errors with missing readings."""

    def __init__(self, api_client):
        self.client = api_client

    async def fetch_for_date_range(
        self, start_date, end_date, *, stop_on_empty=False, fail_on_gap=False,
        on_progress=None, continue_on_empty=False, on_day=None,
    ):
        """Fetch an inclusive range, optionally stopping at the first missing day."""
        daily_data = {}
        current_date = start_date
        progress_start = start_date
        seen_data = False
        while current_date <= end_date:
            try:
                readings = await self.client.async_download_csv(current_date.strftime("%d.%m.%Y"))
            except EneaDateOutOfRange as err:
                # eBOK clamps dates older than the available history to its
                # first available day. Re-request that day before importing it.
                if (not seen_data and current_date < err.returned <= end_date):
                    _LOGGER.info(
                        "Enea history begins at %s, skipping unavailable earlier dates",
                        err.returned,
                    )
                    current_date = err.returned
                    progress_start = current_date
                    continue
                if continue_on_empty:
                    _LOGGER.warning("No readings for %s: Enea returned %s", current_date, err.returned)
                    if on_progress:
                        elapsed = (current_date - progress_start).days + 1
                        total = (end_date - progress_start).days + 1
                        on_progress(elapsed / total)
                    current_date += datetime.timedelta(days=1)
                    continue
                raise
            if not readings:
                _LOGGER.warning("Enea has no readings for %s; it will be retried", current_date)
                # The most recent day is commonly delayed by Enea. Import the
                # available history and retry that day in the next daily poll.
                if fail_on_gap and seen_data and current_date < end_date:
                    raise ValueError(f"Missing Enea readings for {current_date}")
                if (stop_on_empty or seen_data) and not continue_on_empty:
                    break
            else:
                seen_data = True
                daily_data[current_date] = readings
                if on_day:
                    await on_day(current_date, readings)
            if on_progress:
                elapsed = (current_date - progress_start).days + 1
                total = (end_date - progress_start).days + 1
                on_progress(elapsed / total)
            current_date += datetime.timedelta(days=1)
        return daily_data
