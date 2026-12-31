"""Contact details from the public registers, reduced to what sign-in needs."""

import hashlib
import re
from urllib.parse import urlsplit

_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]+")
_EMAIL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@(.+)")

# Anyone can get an address at these, so listing one as a website proves nothing.
_OPEN_DOMAINS = frozenset(
    {
        "aol.com",
        "btinternet.com",
        "facebook.com",
        "gmail.com",
        "google.com",
        "googlemail.com",
        "hotmail.co.uk",
        "hotmail.com",
        "icloud.com",
        "instagram.com",
        "linkedin.com",
        "blueyonder.co.uk",
        "gmx.com",
        "live.co.uk",
        "live.com",
        "mail.com",
        "me.com",
        "msn.com",
        "ntlworld.com",
        "tiscali.co.uk",
        "zoho.com",
        "outlook.com",
        "proton.me",
        "protonmail.com",
        "sky.com",
        "talktalk.net",
        "virginmedia.com",
        "yahoo.co.uk",
        "yahoo.com",
    }
)


def normalise_email(value: str) -> str | None:
    """The address in lower case, or None if it isn't one."""
    email = value.strip().lower()
    match = _EMAIL.fullmatch(email)
    if match is None or len(email) > 254 or not _DOMAIN.fullmatch(match[1]):
        return None
    return email


def email_hash(value: str | None) -> str | None:
    """Lets us recognise a registered address without keeping a copy of it."""
    email = normalise_email(value or "")
    return hashlib.sha256(email.encode()).hexdigest() if email else None


def website_domain(value: str | None) -> str | None:
    """ "https://www.Example.org.uk/about" -> "example.org.uk"."""
    url = (value or "").strip().lower()
    try:
        host = urlsplit(url if "://" in url else f"//{url}").hostname or ""
    except ValueError:
        return None
    host = host.removeprefix("www.")
    if not _DOMAIN.fullmatch(host) or host in _OPEN_DOMAINS:
        return None
    return host
