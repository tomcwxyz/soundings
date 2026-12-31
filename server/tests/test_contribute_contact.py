import json

import httpx
import pytest

from soundings.contribute.contact import email_hash, normalise_email, website_domain
from soundings.contribute.email import ResendEmailSender, build_email_sender


@pytest.mark.parametrize(
    ("website", "domain"),
    [
        ("https://www.Example.org.uk/about", "example.org.uk"),
        ("example.org.uk", "example.org.uk"),
        ("http://example.org:8080", "example.org"),
        ("www.facebook.com/ourgroup", None),
        ("gmail.com", None),
        ("N/A", None),
        ("http://[bad", None),
        ("", None),
        (None, None),
    ],
)
def test_website_domain(website: str | None, domain: str | None) -> None:
    assert website_domain(website) == domain


def test_emails_are_normalised_before_hashing() -> None:
    assert normalise_email(" Sam@Example.org ") == "sam@example.org"
    assert email_hash("Sam@Example.org") == email_hash("sam@example.org")
    assert email_hash("none") is None
    assert normalise_email("a@b.org,c@d.org") is None


async def test_resend_sender_posts_the_email() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200 if len(seen) == 1 else 403)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sender = ResendEmailSender("key-1", "Soundings <hi@example.org>", http_client=client)
        await sender.send("sam@example.org", "Subject", "Body")
        with pytest.raises(httpx.HTTPStatusError):
            await sender.send("sam@example.org", "Subject", "Body")
    assert seen[0].headers["authorization"] == "Bearer key-1"
    assert json.loads(seen[0].content) == {
        "from": "Soundings <hi@example.org>",
        "to": ["sam@example.org"],
        "subject": "Subject",
        "text": "Body",
    }


def test_no_sender_unless_fully_configured() -> None:
    assert build_email_sender("", "a@b.org") is None
    assert build_email_sender("key", "") is None
    assert build_email_sender("key", "a@b.org") is not None
