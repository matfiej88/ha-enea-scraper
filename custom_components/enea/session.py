"""Parse a browser-provided Moja Enea session without executing commands."""
from http.cookies import CookieError, SimpleCookie
import shlex
from urllib.parse import urlparse


def parse_browser_session(command):
    """Extract a site-scoped session and User-Agent from a browser cURL."""
    try:
        parts = shlex.split(command)
    except ValueError as err:
        raise ValueError("Invalid cURL command") from err
    if not parts or parts[0] != "curl":
        raise ValueError("Expected a browser Copy as cURL command")
    urls = [part for part in parts[1:] if part.startswith("https://")]
    host = urlparse(urls[0]).hostname if urls else None
    if host not in ("moja.enea.pl", "ebok.enea.pl"):
        raise ValueError("Expected a request to moja.enea.pl or ebok.enea.pl")

    cookie_header = None
    user_agent = None
    for index, part in enumerate(parts[:-1]):
        if part in ("-H", "--header"):
            name, separator, value = parts[index + 1].partition(":")
            if separator and name.strip().lower() == "cookie":
                cookie_header = value.strip()
            elif separator and name.strip().lower() == "user-agent":
                user_agent = value.strip()
        elif part in ("-b", "--cookie"):
            cookie_header = parts[index + 1]
        elif part in ("-A", "--user-agent"):
            user_agent = parts[index + 1].strip()
    if not cookie_header or not user_agent or "\n" in user_agent or "\r" in user_agent:
        raise ValueError("The cURL command must include cookies and User-Agent")
    # Chrome's ANSI-C quoted cURL can contain escapes in unrelated cookies.
    # Parse pairs independently so one such cookie cannot hide EBOK_SESSION.
    result = {}
    for pair in cookie_header.lstrip("$").split(";"):
        cookies = SimpleCookie()
        try:
            cookies.load(pair.strip())
        except CookieError:
            continue
        result.update(
            (name, item.value)
            for name, item in cookies.items()
            if not name.startswith("TS")
        )
    if host == "ebok.enea.pl":
        if not result.get("EBOK_SESSION"):
            raise ValueError("The eBOK session cookie is missing")
        result = {"EBOK_SESSION": result["EBOK_SESSION"]}
    elif not result.get("PHPSESSID"):
        raise ValueError("The Moja Enea PHPSESSID cookie is missing")
    return result, user_agent, host
