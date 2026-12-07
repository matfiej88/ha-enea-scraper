"""Parse a browser-provided Moja Enea session without executing commands."""
from http.cookies import SimpleCookie
import shlex
from urllib.parse import urlparse


def parse_browser_session(command):
    """Extract only the SSO cookies and browser User-Agent from a cURL command."""
    try:
        parts = shlex.split(command)
    except ValueError as err:
        raise ValueError("Invalid cURL command") from err
    if not parts or parts[0] != "curl":
        raise ValueError("Expected a browser Copy as cURL command")
    urls = [part for part in parts[1:] if part.startswith("https://")]
    if not urls or urlparse(urls[0]).hostname != "moja.enea.pl":
        raise ValueError("Expected a request to moja.enea.pl")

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
    cookies = SimpleCookie()
    cookies.load(cookie_header)
    result = {name: item.value for name, item in cookies.items() if not name.startswith("TS")}
    if not result.get("PHPSESSID"):
        raise ValueError("The Moja Enea PHPSESSID cookie is missing")
    return result, user_agent
