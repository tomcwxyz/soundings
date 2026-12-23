"""Contributor cookies must be unforgeable and must expire."""

import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import pytest

from soundings.contribute import auth
from soundings.contribute.auth import MagicLinkService, StubEmailSender

ORG_ID = "GB-CHC-4000000"
OLD_PUBLIC_SECRET = "soundings-dev-cookie-secret-change-me"  # noqa: S105
STRONG_SECRET = "s" * 40


def _service(secret: str | None = None) -> MagicLinkService:
    return MagicLinkService(None, StubEmailSender(), cookie_secret=secret)  # type: ignore[arg-type]


def test_cookie_signed_with_the_old_public_default_is_rejected() -> None:
    sig = hmac.new(OLD_PUBLIC_SECRET.encode(), ORG_ID.encode(), hashlib.sha256).hexdigest()
    assert _service().verify_cookie_value(f"{ORG_ID}.{sig}") is None


def test_unconfigured_services_do_not_share_a_secret() -> None:
    assert _service().verify_cookie_value(_service().sign_cookie_value(ORG_ID)) is None


def test_configured_secret_survives_a_restart() -> None:
    signed = _service(STRONG_SECRET).sign_cookie_value(ORG_ID)
    assert _service(STRONG_SECRET).verify_cookie_value(signed) == ORG_ID


def test_organisation_ids_containing_dots_round_trip() -> None:
    service = _service(STRONG_SECRET)
    assert service.verify_cookie_value(service.sign_cookie_value("ctx.my_org")) == "ctx.my_org"


@pytest.mark.parametrize("secret", [OLD_PUBLIC_SECRET, "too-short"])
def test_weak_or_public_secrets_are_refused(secret: str) -> None:
    with pytest.raises(ValueError, match="CONTRIBUTOR_COOKIE_SECRET"):
        _service(secret)


def test_cookie_expires_on_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(STRONG_SECRET)
    signed = service.sign_cookie_value(ORG_ID)
    later = datetime.now(tz=UTC) + timedelta(hours=25)
    monkeypatch.setattr(auth, "_now", lambda: later)
    assert service.verify_cookie_value(signed) is None


def test_expiry_and_organisation_cannot_be_edited() -> None:
    service = _service(STRONG_SECRET)
    org, expiry, sig = service.sign_cookie_value(ORG_ID).rsplit(".", 2)
    assert service.verify_cookie_value(f"{org}.{int(expiry) + 999}.{sig}") is None
    assert service.verify_cookie_value(f"GB-CHC-1.{expiry}.{sig}") is None


@pytest.mark.parametrize("value", ["", "nonsense", "a.b", "a.b.c", "a.\u00b2.c", "é.1.é"])
def test_malformed_cookies_are_rejected(value: str) -> None:
    assert _service(STRONG_SECRET).verify_cookie_value(value) is None
