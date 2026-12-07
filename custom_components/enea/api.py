"""API for Enea Scraper."""
import aiohttp
from bs4 import BeautifulSoup
import logging
import json
import datetime
import asyncio
from urllib.parse import parse_qs, urljoin, urlparse
from yarl import URL

from .const import TIMEZONE
from .utils import EneaDateOutOfRange

LOGIN_URL = "https://ebok.enea.pl/logowanie"
METER_CHART_URL = "https://ebok.enea.pl/meter/summaryBalancingChart"
JSON_URL = "https://ebok.enea.pl/meter/summaryBalancingChart"
SSO_URL = "https://moja.enea.pl"
LOGIN_HOSTS = frozenset({"ebok.enea.pl", "moja.enea.pl", "sso.moja.enea.pl"})
SSO_HOSTS = frozenset({"moja.enea.pl", "sso.moja.enea.pl"})

# Default timeout for all HTTP requests (in seconds)
DEFAULT_TIMEOUT = 30

_LOGGER = logging.getLogger(__name__)


class EneaAuthError(Exception):
    """The browser-provided session has expired or is missing."""


class EneaApiClient:
    """Enea API client."""

    def __init__(self, sso_cookies, user_agent, point_of_delivery_id=None, timeout=DEFAULT_TIMEOUT, on_cookies_changed=None, ebok_session=None, on_ebok_session_changed=None):
        """Initialize the client."""
        self._sso_cookies = dict(sso_cookies or {})
        self._user_agent = user_agent
        self._on_cookies_changed = on_cookies_changed
        self._ebok_session = ebok_session
        self._on_ebok_session_changed = on_ebok_session_changed
        self._point_of_delivery_id = point_of_delivery_id
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session = None
        self._is_logged_in = False
        self._lock = asyncio.Lock()

    async def __aenter__(self):
        """Async context manager entry."""
        self._ensure_session()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit."""
        await self.close()
        return False

    @property
    def sso_cookies(self):
        """Return the current SSO cookies for storing in the config entry."""
        return dict(self._sso_cookies)

    @property
    def ebok_session(self):
        """Return the latest eBOK session for storing in the config entry."""
        return self._ebok_session

    def _ensure_session(self):
        """Ensure session is created."""
        if self._session is None:
            if not self._user_agent or not (self._sso_cookies.get("PHPSESSID") or self._ebok_session):
                raise EneaAuthError("Sign in to Enea in a browser and provide its session")
            self._session = aiohttp.ClientSession(
                timeout=self._timeout, headers={"User-Agent": self._user_agent}
            )
            if self._sso_cookies:
                self._session.cookie_jar.update_cookies(self._sso_cookies, response_url=URL(SSO_URL))
            if self._ebok_session:
                self._session.cookie_jar.update_cookies(
                    {"EBOK_SESSION": self._ebok_session}, response_url=URL("https://ebok.enea.pl")
                )

    async def async_download_csv(self, run_date):
        """Downloads and parses JSON data for a specific date.

        Args:
            run_date: Date string in format DD.MM.YYYY

        Returns:
            List of dicts with keys: start, consumed, returned (hourly data)
        """
        async with self._lock:
            return await self._async_download_csv(run_date)

    async def _async_download_csv(self, run_date):
        self._ensure_session()

        if not self._is_logged_in:
            await self.async_login()

        # Auto-fetch point_of_delivery_id if not set
        if not self._point_of_delivery_id:
            await self.async_fetch_point_of_delivery_id()

        payload = {
            "duration": "day",
            "date": run_date,
            "pointOfDeliveryId": self._point_of_delivery_id
        }
        headers = {
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9,pl;q=0.8,de;q=0.7",
            "Connection": "keep-alive",
            "Origin": "https://ebok.enea.pl",
            "Referer": "https://ebok.enea.pl/meter/summaryBalancingChart",
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"
        }


        try:
            json_data = await self._fetch_json_data(payload, headers)
        except asyncio.TimeoutError:
            _LOGGER.error(f"Timeout fetching JSON data for {run_date}")
            raise
        except (aiohttp.ClientResponseError, EneaAuthError) as e:
            if isinstance(e, EneaAuthError) or e.status in (401, 403):
                self._is_logged_in = False
                await self.async_login()
                try:
                    json_data = await self._fetch_json_data(payload, headers)
                except asyncio.TimeoutError:
                    _LOGGER.error(f"Timeout fetching JSON data for {run_date} (retry after re-login)")
                    raise
            else:
                raise

        readings = self._parse_json_data(json_data)
        expected_date = datetime.datetime.strptime(run_date, "%d.%m.%Y").date()
        returned_dates = {reading["start"].astimezone(TIMEZONE).date() for reading in readings}
        if returned_dates and returned_dates != {expected_date}:
            if len(returned_dates) == 1:
                raise EneaDateOutOfRange(expected_date, returned_dates.pop())
            raise ValueError(f"Enea returned readings from multiple dates for {run_date}")
        return readings

    def _parse_json_data(self, json_data: list) -> list:
        """Parse JSON data and return list of hourly consumption/return data.

        Args:
            json_data: List of hourly records from Enea API

        Returns:
            List of dicts with keys: start, consumed, returned
        """
        if not isinstance(json_data, list):
            raise ValueError("Unexpected Enea response: expected a list of readings")

        # Use UTC keys: on the autumn DST transition 02:00 occurs twice.
        hourly = {}
        seen_naive = set()
        for record in json_data:
            if record.get("aecasb") is None and record.get("eaecasb") is None:
                continue
            dt_object = datetime.datetime.fromisoformat(record["dateFrom"])
            if dt_object.tzinfo is None:
                fold = int(dt_object in seen_naive)
                seen_naive.add(dt_object)
                dt_object = dt_object.replace(tzinfo=TIMEZONE, fold=fold)
            dt_object = dt_object.astimezone(datetime.timezone.utc).replace(
                minute=0, second=0, microsecond=0
            )
            hour = hourly.setdefault(dt_object, {
                "start": dt_object, "consumed": 0.0, "returned": 0.0
            })
            hour["consumed"] += float(record.get("aecasb") or 0.0)
            hour["returned"] += float(record.get("eaecasb") or 0.0)

        return [hourly[start] for start in sorted(hourly)]

    async def async_login(self):
        """Validate an eBOK session, or renew it using an SSO session."""
        self._ensure_session()
        if self._ebok_session:
            async with self._session.get("https://ebok.enea.pl/dashboard", allow_redirects=False) as resp:
                if resp.status == 200:
                    self._is_logged_in = True
                    self._save_ebok_session()
                    return
                if resp.status not in (301, 302, 303, 307, 308, 401, 403):
                    resp.raise_for_status()
            self._ebok_session = None
        if not self._sso_cookies.get("PHPSESSID"):
            raise EneaAuthError("eBOK session expired; sign in in a browser again")
        self._session.cookie_jar.clear_domain("ebok.enea.pl")
        url = LOGIN_URL
        returned_to_ebok = False
        visited_sso = False
        for _ in range(10):
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.hostname not in LOGIN_HOSTS:
                # Do not log the URL: its path or query may carry credentials.
                host = (parsed.hostname or "<missing>")[:253]
                scheme = parsed.scheme if parsed.scheme in ("http", "https") else "other"
                raise EneaAuthError(f"Unexpected Enea login redirect (scheme: {scheme}, host: {host})")
            if parsed.hostname in SSO_HOSTS:
                visited_sso = True
            elif visited_sso and parsed.path == "/signin-oidc":
                if not parse_qs(parsed.query).get("code"):
                    raise EneaAuthError("Moja Enea did not authorize eBOK")
                returned_to_ebok = True
            async with self._session.get(url, allow_redirects=False) as resp:
                if resp.status in (301, 302, 303, 307, 308):
                    location = resp.headers.get("Location")
                    if not location:
                        raise EneaAuthError("Enea login redirect has no destination")
                    url = urljoin(url, location)
                    if returned_to_ebok:
                        break
                    continue
                if returned_to_ebok and resp.status == 200:
                    break
                if parsed.hostname in SSO_HOSTS and resp.status == 200:
                    raise EneaAuthError(
                        f"Moja Enea sign-in did not redirect back (host: {parsed.hostname}); "
                        "the browser session may have expired or require additional authentication"
                    )
                # The URL may contain an authorization code; do not include it in errors.
                if resp.status >= 500:
                    raise RuntimeError(f"Enea login service unavailable (HTTP {resp.status})")
                raise EneaAuthError(f"Enea login did not complete (HTTP {resp.status})")
        else:
            raise EneaAuthError("Too many Enea login redirects")

        async with self._session.get(METER_CHART_URL, allow_redirects=False) as resp:
            if resp.status in (301, 302, 303, 307, 308, 401, 403):
                raise EneaAuthError("Enea session could not be authenticated")
            resp.raise_for_status()
            if not self._session.cookie_jar.filter_cookies(URL("https://ebok.enea.pl")).get("EBOK_SESSION"):
                raise EneaAuthError("Enea did not provide an authenticated session")
        self._is_logged_in = True
        self._save_sso_cookies()
        self._save_ebok_session()

    def _save_ebok_session(self):
        cookies = self._session.cookie_jar.filter_cookies(URL("https://ebok.enea.pl"))
        cookie = cookies.get("EBOK_SESSION")
        if cookie and cookie.value != self._ebok_session:
            self._ebok_session = cookie.value
            if self._on_ebok_session_changed:
                self._on_ebok_session_changed(cookie.value)

    def _save_sso_cookies(self):
        cookies = self._session.cookie_jar.filter_cookies(URL(SSO_URL))
        updated = {key: value.value for key, value in cookies.items() if not key.startswith("TS")}
        if updated.get("PHPSESSID") and updated != self._sso_cookies:
            self._sso_cookies = updated
            if self._on_cookies_changed:
                self._on_cookies_changed(updated)

    async def async_keep_alive(self):
        """Keep the browser SSO and eBOK sessions active between daily polls."""
        async with self._lock:
            self._ensure_session()
            if self._sso_cookies.get("PHPSESSID"):
                async with self._session.get(SSO_URL + "/api/user/is-logged-in", params={"_": str(int(datetime.datetime.now().timestamp()))}, allow_redirects=False) as resp:
                    if resp.status in (301, 302, 303, 307, 308, 401, 403):
                        raise EneaAuthError("Moja Enea session expired; sign in again")
                    resp.raise_for_status()
                    data = await resp.json()
                    if data.get("data", {}).get("isLoggedIn") is not True:
                        raise EneaAuthError("Moja Enea session expired; sign in again")
                self._save_sso_cookies()
            async with self._session.get("https://ebok.enea.pl/dashboard", allow_redirects=False) as resp:
                if resp.status in (301, 302, 303, 307, 308, 401, 403):
                    self._is_logged_in = False
                    self._ebok_session = None
                else:
                    resp.raise_for_status()
                    self._save_ebok_session()
            if not self._is_logged_in:
                await self.async_login()

    async def async_fetch_point_of_delivery_id(self):
        """Fetch point_of_delivery_id from the meter chart page.

        Returns:
            str: The point of delivery ID
        """
        self._ensure_session()

        if not self._is_logged_in:
            await self.async_login()

        async with self._session.get(METER_CHART_URL) as resp:
            text = await resp.text()
            resp.raise_for_status()
            soup = BeautifulSoup(text, 'html.parser')

            # Find checkbox with data-point-of-delivery-id attribute
            checkbox = soup.find('input', {'data-point-of-delivery-id': True})

            if not checkbox:
                _LOGGER.error("Could not find point-of-delivery-id in meter chart page")
                raise Exception('Point of delivery ID not found!')

            pod_id = checkbox.get('data-point-of-delivery-id')
            if not pod_id:
                raise Exception('Point of delivery ID is empty!')

            _LOGGER.info(f"Found point of delivery ID: {pod_id}")
            self._point_of_delivery_id = pod_id
            self._save_ebok_session()
            return pod_id

    async def _fetch_json_data(self, payload, headers):
        """Helper method to fetch JSON data from the API.

        Returns:
            List of hourly records from the API response
        """
        async with self._session.post(JSON_URL, data=payload, headers=headers, allow_redirects=False) as resp:
            if resp.status in (301, 302, 303, 307, 308):
                raise EneaAuthError("Enea session expired")
            resp.raise_for_status()

            response_text = await resp.text()
            self._save_ebok_session()

            try:
                json_data = json.loads(response_text)
                return json_data
            except (json.JSONDecodeError, ValueError) as e:
                _LOGGER.error(
                    f"Failed to parse JSON response for date {payload.get('date')}. "
                    f"Error: {e}"
                )
                raise

    async def close(self):
        """Close the session."""
        async with self._lock:
            if self._session is not None:
                await self._session.close()
                self._session = None
                self._is_logged_in = False
