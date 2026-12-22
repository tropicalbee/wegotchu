"""Member-only HTTP boundary for calendar links and manual commitments."""

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from ..ingest.sources import SourceError
from .deps import current_member, deny_in_sandbox, get_state

router = APIRouter(dependencies=[Depends(current_member)])


class CalendarLinkBody(BaseModel):
    url: str = Field(max_length=2048)


async def _body(request):
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise SourceError(422, "invalid request") from None
    if not isinstance(body, dict):
        raise SourceError(422, "invalid request")
    return body


@router.put("/me/calendar-link")
async def connect(request: Request):
    deny_in_sandbox(request)
    body = await _body(request)
    try:
        parsed = CalendarLinkBody.model_validate(body)
    except ValueError:
        raise SourceError(422, "use a valid HTTPS calendar link without sign-in details") from None
    return await get_state(request).sources.connect_link(request.state.member.person_id, parsed.url)


@router.get("/me/calendar-link")
async def status(request: Request):
    return await get_state(request).sources.link_status(request.state.member.person_id)


@router.delete("/me/calendar-link", status_code=204)
async def disconnect(request: Request):
    await get_state(request).sources.disconnect_link(request.state.member.person_id)
    return Response(status_code=204)


@router.post("/me/calendar-link/sync")
async def sync(request: Request):
    deny_in_sandbox(request)
    return await get_state(request).sources.sync_link(request.state.member.person_id)


@router.post("/me/commitments", status_code=201)
async def add_manual(request: Request):
    return await get_state(request).sources.add_manual(
        request.state.member.person_id, await _body(request)
    )


@router.get("/me/commitments")
async def list_own(request: Request):
    return {
        "commitments": await get_state(request).sources.list_own(request.state.member.person_id)
    }


@router.put("/me/commitments/{commitment_id}")
async def edit_manual(commitment_id: str, request: Request):
    """Change one plan you added by hand: title, day, times and visibility.

    An edit applies to one occurrence only; a repeating plan's other days are untouched.
    """
    return await get_state(request).sources.edit_manual(
        request.state.member.person_id, commitment_id, await _body(request)
    )


@router.delete("/me/commitments/{commitment_id}", status_code=204)
async def delete_manual(commitment_id: str, request: Request):
    await get_state(request).sources.delete_manual(request.state.member.person_id, commitment_id)
    return Response(status_code=204)


def register_errors(app: FastAPI):
    @app.exception_handler(SourceError)
    async def source_error(_request: Request, exc: SourceError):
        return JSONResponse(status_code=exc.status, content={"detail": exc.detail})
