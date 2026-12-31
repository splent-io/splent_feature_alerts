"""What the alerts take from the request being answered, when there is one: a
mail also goes from a command or a scheduled task."""

from typing import NamedTuple

from flask import current_app, has_request_context, request, url_for
from flask_login import current_user


class Asked(NamedTuple):
    method: str = ""
    path: str = ""
    endpoint: str | None = ""
    who: str = ""


def asked() -> Asked:
    """What was asked for and the address of who asked, empty outside a
    request."""
    if not has_request_context():
        return Asked()
    who = ""
    try:
        if current_user and current_user.is_authenticated:
            who = current_user.email
    except Exception:
        pass
    return Asked(request.method, request.path, request.endpoint, who)


def link(endpoint, **values) -> str:
    """The absolute address of ``endpoint``, or "" if it does not exist."""
    try:
        path = url_for(endpoint, **values)
    except Exception:
        return ""
    base = str(current_app.config.get("ALERTS_SITE_URL", "") or "").rstrip("/")
    if not base and has_request_context():
        base = request.host_url.rstrip("/")
    return base + path
