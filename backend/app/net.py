"""Fetch calendar bytes through a checked, pinned public address on every hop."""

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from .config import (
    CALENDAR_FETCH_MAX_BYTES,
    CALENDAR_FETCH_MAX_REDIRECTS,
    CALENDAR_FETCH_TIMEOUT_S,
)

_MESSAGES = {
    "blocked": "calendar address is not public",
    "scheme": "use a valid HTTPS calendar link without sign-in details",
    "redirects": "calendar link redirects too many times",
    "timeout": "calendar server took too long to respond",
    "too_large": "That calendar is too big. The limit is 1 MB.",
    "content_type": "calendar server did not return a calendar file",
    "status": "calendar server could not provide the calendar",
    "network": "could not reach the calendar server",
}


class FetchError(Exception):
    def __init__(self, code: str):
        self.code = code
        self.message = _MESSAGES[code]
        super().__init__(self.message)


def normalize_calendar_url(raw: str) -> str:
    try:
        if (
            not isinstance(raw, str)
            or len(raw) > 2048
            or any(ord(c) < 33 or ord(c) == 127 for c in raw)
        ):
            raise ValueError
        parts = urlsplit(raw)
        scheme = parts.scheme.lower()
        if scheme == "webcal":
            scheme = "https"
        if (
            scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
        ):
            raise ValueError
        if parts.port is not None and not 1 <= parts.port <= 65535:
            raise ValueError
        # Parse with the same URL implementation that sends the request.
        normalized = str(httpx.URL(urlunsplit((scheme, parts.netloc, parts.path, parts.query, ""))))
        if len(normalized) > 2048:
            raise ValueError
        return normalized
    except (ValueError, httpx.InvalidURL):
        raise FetchError("scheme") from None


def check_public_address(ip: str) -> None:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        raise FetchError("blocked") from None
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            address = address.ipv4_mapped
        elif address in ipaddress.ip_network("64:ff9b::/96"):
            address = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    if (
        not address.is_global
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ):
        raise FetchError("blocked") from None


async def resolve_public(host: str, resolver=None) -> list[str]:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            resolve = resolver or asyncio.get_running_loop().getaddrinfo
            answers = await resolve(host, 443, type=socket.SOCK_STREAM)
            addresses = list(dict.fromkeys(answer[4][0] for answer in answers))
        except Exception:  # noqa: BLE001 - resolver exceptions must never disclose a secret URL.
            raise FetchError("network") from None
    else:
        addresses = [host]
    if not addresses:
        raise FetchError("network") from None
    for address in addresses:
        check_public_address(address)
    return addresses


async def fetch_calendar(url: str, *, transport=None, resolver=None) -> bytes:
    try:
        async with asyncio.timeout(CALENDAR_FETCH_TIMEOUT_S):
            current = normalize_calendar_url(url)
            async with httpx.AsyncClient(
                follow_redirects=False,
                timeout=CALENDAR_FETCH_TIMEOUT_S,
                transport=transport,
                trust_env=False,
            ) as client:
                for hop in range(CALENDAR_FETCH_MAX_REDIRECTS + 1):
                    target = httpx.URL(current)
                    addresses = await resolve_public(target.host, resolver)
                    pinned = target.copy_with(host=addresses[0])
                    authority = target.netloc.decode("ascii")
                    # Build each request independently so cookies from an earlier hop
                    # cannot follow a redirect to another calendar host.
                    request = httpx.Request(
                        "GET",
                        pinned,
                        headers={"Host": authority, "User-Agent": "wegotchu-calendar-sync"},
                        extensions={"sni_hostname": target.host},
                    )
                    response = await client.send(request, stream=True)
                    try:
                        if response.status_code in (301, 302, 303, 307, 308):
                            if hop == CALENDAR_FETCH_MAX_REDIRECTS or not response.headers.get(
                                "location"
                            ):
                                raise FetchError("redirects") from None
                            current = normalize_calendar_url(
                                urljoin(current, response.headers["location"])
                            )
                            continue
                        if response.status_code != 200:
                            raise FetchError("status") from None
                        content_type = (
                            response.headers.get("content-type", "")
                            .split(";", 1)[0]
                            .strip()
                            .lower()
                        )
                        if content_type not in (
                            "text/calendar",
                            "text/plain",
                            "application/octet-stream",
                        ):
                            raise FetchError("content_type") from None
                        length = response.headers.get("content-length")
                        if length is not None:
                            try:
                                excessive = int(length) > CALENDAR_FETCH_MAX_BYTES
                            except ValueError:
                                raise FetchError("status") from None
                            if excessive:
                                raise FetchError("too_large") from None
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(body) + len(chunk) > CALENDAR_FETCH_MAX_BYTES:
                                raise FetchError("too_large") from None
                            body.extend(chunk)
                        return bytes(body)
                    finally:
                        await response.aclose()
    except FetchError:
        raise
    except (TimeoutError, httpx.TimeoutException):
        raise FetchError("timeout") from None
    except Exception:  # noqa: BLE001 - transports can put calendar credentials in exception text.
        raise FetchError("network") from None


async def post_public(
    url: str, content: bytes, headers: dict, *, transport=None, resolver=None
) -> int:
    """POST to a checked, pinned public address without following redirects; return the status."""
    target = httpx.URL(url)
    addresses = await resolve_public(target.host, resolver)
    request = httpx.Request(
        "POST",
        target.copy_with(host=addresses[0]),
        headers={**headers, "Host": target.netloc.decode("ascii")},
        content=content,
        extensions={"sni_hostname": target.host},
    )
    async with httpx.AsyncClient(
        follow_redirects=False, transport=transport, trust_env=False
    ) as client:
        response = await client.send(request, stream=True)
        await response.aclose()
        return response.status_code
