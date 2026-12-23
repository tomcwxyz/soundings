"""HTTP routes for contributor sign-in.

  GET  /v1/contribute/organisations — find a registered organisation by name
  POST /v1/contribute/request-link  — ask for a sign-in link
  POST /v1/contribute/signup        — ask to join as an unregistered organisation
  POST /v1/contribute/verify-link   — exchange a link's token for a signed cookie
  GET  /v1/contribute/session       — who the cookie is signed in as

Both requests give the same answer whatever we decide, so they can't be used to
find out who contributes. ``contribute.access`` decides.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, Response
from pydantic import AfterValidator, BaseModel, StringConstraints
from sqlalchemy import text

from soundings.ask.limits import visitor_address
from soundings.contribute.access import AccessService
from soundings.contribute.auth import COOKIE_TTL_SECONDS
from soundings.contribute.contact import normalise_email
from soundings.core.config import get_settings

router = APIRouter(prefix="/v1/contribute", tags=["contribute"])

COOKIE_NAME = "soundings_contrib_session"


def _email(value: str) -> str:
    email = normalise_email(value)
    if email is None:
        raise ValueError("Please enter a valid email address")
    return email


Email = Annotated[str, AfterValidator(_email)]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=120, pattern=r"^[^\r\n]+$"),
]


class RequestLinkInput(BaseModel):
    organisation_id: str
    email: Email


class SignupInput(BaseModel):
    name: Name
    email: Email
    primary_place_id: str


class RequestOutput(BaseModel):
    status: Literal["received"] = "received"


class OrganisationMatch(BaseModel):
    id: str
    name: str
    registration_number: str | None
    place_name: str | None


class SessionOutput(BaseModel):
    organisation_id: str
    organisation_name: str


class VerifyLinkInput(BaseModel):
    token: str


class VerifyLinkOutput(BaseModel):
    status: Literal["verified"] = "verified"
    organisation_id: str


def _get_service(request: Request):  # type: ignore[no-untyped-def]
    service = getattr(request.app.state, "magic_link_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="contribute auth not configured")
    return service


def _get_access(request: Request) -> AccessService:
    if not _get_service(request).can_send:
        raise HTTPException(status_code=503, detail="Signing in isn't available yet.")
    access: AccessService = request.app.state.contributor_access
    if not access.admit(visitor_address(request, get_settings().client_ip_header)):
        raise HTTPException(status_code=429, detail="Please wait an hour before trying again.")
    return access


_TOO_BUSY = HTTPException(
    status_code=503, detail="We have a lot of requests to check. Please try again later."
)


@router.get("/organisations", response_model=list[OrganisationMatch])
async def find_organisations(
    request: Request, q: Annotated[str, Query(min_length=3, max_length=120)]
) -> list[OrganisationMatch]:
    escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    async with request.app.state.engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT o.id, o.name, o.raw->>'registration_number' AS registration_number, "
                "       p.name AS place_name "
                "FROM data.organisation o "
                "LEFT JOIN geography.place p ON p.id = o.registered_address_place_id "
                "WHERE o.name ILIKE '%' || CAST(:q AS text) || '%' "
                "ORDER BY o.name ILIKE CAST(:q AS text) || '%' DESC, length(o.name), o.name, o.id "
                "LIMIT 10"
            ),
            {"q": escaped},
        )
        return [OrganisationMatch(**r._mapping) for r in rows]


@router.post("/request-link", response_model=RequestOutput)
async def request_link(
    body: RequestLinkInput, request: Request, background: BackgroundTasks
) -> RequestOutput:
    access = _get_access(request)
    # Someone we can already confirm doesn't need checking, so isn't held up.
    if not await access.has_room_to_check() and not await access.may_sign_in(
        body.organisation_id, body.email
    ):
        raise _TOO_BUSY
    background.add_task(access.request_link, body.organisation_id, body.email)
    return RequestOutput()


@router.post("/signup", response_model=RequestOutput)
async def signup(body: SignupInput, request: Request, background: BackgroundTasks) -> RequestOutput:
    access = _get_access(request)
    if not await access.has_room_to_check():
        raise _TOO_BUSY
    async with request.app.state.engine.connect() as conn:
        place = await conn.scalar(
            text("SELECT id FROM geography.place WHERE id = :id"), {"id": body.primary_place_id}
        )
    if place is None:
        raise HTTPException(status_code=422, detail="Please choose a place from the list.")
    background.add_task(access.request_new_organisation, body.name, body.email, place)
    return RequestOutput()


@router.get("/session", response_model=SessionOutput)
async def session(request: Request) -> SessionOutput:
    organisation_id = _get_service(request).verify_cookie_value(
        request.cookies.get(COOKIE_NAME, "")
    )
    name = None
    if organisation_id is not None:
        async with request.app.state.engine.connect() as conn:
            name = await conn.scalar(
                text("SELECT name FROM data.organisation WHERE id = :id"), {"id": organisation_id}
            )
    if organisation_id is None or name is None:
        raise HTTPException(status_code=401, detail="Not signed in")
    return SessionOutput(organisation_id=organisation_id, organisation_name=name)


@router.post("/verify-link", response_model=VerifyLinkOutput)
async def verify_link(
    body: VerifyLinkInput, request: Request, response: Response
) -> VerifyLinkOutput:
    service = _get_service(request)
    organisation_id = await service.verify_token(body.token)
    if organisation_id is None:
        raise HTTPException(
            status_code=401, detail="This link has expired or has already been used."
        )

    signed = service.sign_cookie_value(organisation_id)
    response.set_cookie(
        COOKIE_NAME,
        signed,
        max_age=COOKIE_TTL_SECONDS,
        samesite="strict",
        path="/",
        httponly=True,
        secure=True,
    )
    return VerifyLinkOutput(organisation_id=organisation_id)
