"""Decide every link the server builds. The only place that reads "explicit" off Settings."""

import ipaddress
import socket
from urllib.parse import urlsplit

from fastapi import Request

from . import spa
from .config import Settings


def _explicit(settings: Settings, name: str) -> str | None:
    """The setting's value when someone set it (env var, .env or argument) and it is not blank."""
    value = getattr(settings, name).strip()
    return value.rstrip("/") if name in settings.model_fields_set and value else None


def _default(settings: Settings, name: str) -> str:
    return (getattr(settings, name).strip() or Settings.model_fields[name].default).rstrip("/")


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def lan_ip() -> str | None:
    """The address other devices on this network can reach, or None. Sends no packet."""
    probe = None
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("10.255.255.255", 1))
        found = probe.getsockname()[0]
    except OSError:
        return None
    finally:
        if probe is not None:
            probe.close()
    return None if is_loopback(found) or found == "0.0.0.0" else found


def advertise_lan(settings: Settings) -> bool:
    """False once the app's address is pinned: the discovered one may be a container bridge."""
    return _explicit(settings, "public_app_url") is None


def _request_base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def api_base_url(settings: Settings, request: Request) -> str:
    return _explicit(settings, "public_base_url") or _request_base(request)


def app_base_url(settings: Settings, request: Request) -> str:
    """Where the app lives. Served here, it shares the API's address, so the configured public
    address (a proxy rewrites Host) beats the request; an explicit frontend_url beats both."""
    explicit = _explicit(settings, "frontend_url")
    if explicit:
        return explicit
    if getattr(request.app.state, "spa_dir", None) is not None:
        return api_base_url(settings, request)
    return _default(settings, "frontend_url")


def same_origin(first: str, second: str) -> bool:
    a, b = urlsplit(first), urlsplit(second)
    return (a.scheme, a.netloc.lower()) == (b.scheme, b.netloc.lower())


def startup_app_url(
    settings: Settings, *, bind_host: str | None = None, port: int | None = None
) -> str:
    """The app address for links printed before any request arrives."""
    explicit = _explicit(settings, "public_app_url")
    if explicit:
        return explicit
    if spa.resolve_spa() is None:
        return _default(settings, "public_app_url")
    host = settings.bind_host if bind_host is None else bind_host
    port = settings.port if port is None else port
    address = "localhost" if is_loopback(host) else (lan_ip() or "localhost")
    return f"http://{address}:{port}"
