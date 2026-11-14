"""Mails to the administrators about what needs them: a request for an
account, a booking that waits, an incident on a machine, an error.

Every mail goes through the mail feature's MailService, so it is kept in
its outbox, retried and shown on /admin/mail when it fails. Nothing here
ever raises into the caller: an alert that cannot go is logged.
"""

import fcntl
import hashlib
import os
import tempfile
import time
import traceback

from flask import current_app, has_request_context, request, url_for
from flask_babel import force_locale, gettext

#: Lines of a traceback a mail carries.
TRACE_LINES = 40

#: Where what was told is remembered: one empty file per alert, its time
#: the last mail. Shared by every worker of the container, because each
#: gunicorn worker (and each service_proxy call) has its own memory.
STATE_DIR = os.path.join(tempfile.gettempdir(), "splent_alerts")


def recipients(app=None) -> list[str]:
    raw = str((app or current_app).config.get("ALERTS_TO", "") or "")
    return [a.strip() for a in raw.split(",") if a.strip()]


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


class AlertsService:
    """Sends the alerts. Reached with service_proxy("AlertsService")."""

    def send(self, subject: str, lines) -> bool:
        """Mail ``subject`` and ``lines`` (joined by line breaks) to
        ALERTS_TO. Returns whether it went or is on its way."""
        to = recipients()
        if not to:
            current_app.logger.info("alert not mailed (ALERTS_TO empty): %s", subject)
            return False
        body = "\n".join(str(line) for line in lines if line is not None) + "\n"
        try:
            from splent_framework.services.service_locator import service_proxy

            return bool(
                service_proxy("MailService").send(
                    to, subject[:200], body, sensitive=False
                )
            )
        except Exception:
            current_app.logger.exception("alert not mailed: %s", subject)
            return False

    def quiet(self, key) -> bool:
        """True if ``key`` was told less than ALERTS_QUIET_MINUTES ago;
        otherwise remember it now and return False."""
        span = 60 * max(int(current_app.config.get("ALERTS_QUIET_MINUTES", 30)), 0)
        if not span:
            return False
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            name = hashlib.sha1(repr(key).encode()).hexdigest()
            mark = os.path.join(STATE_DIR, name)
            with open(os.path.join(STATE_DIR, ".lock"), "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                now = time.time()
                try:
                    if now - os.stat(mark).st_mtime < span:
                        return True
                except FileNotFoundError:
                    pass
                with open(mark, "w"):
                    pass
                os.utime(mark, (now, now))
                return False
        except OSError:
            current_app.logger.exception("alerts: cannot remember %r", key)
            return False

    # -- what is told ------------------------------------------------------

    def account_requested(self, user, full_name="", profile="", reason=""):
        with _locale():
            who = full_name or user.email
            self.send(
                gettext("Account request: %(who)s", who=who),
                [
                    gettext("%(who)s asks for an account.", who=who),
                    "",
                    gettext("Email: %(email)s", email=user.email),
                    gettext("Profile: %(profile)s", profile=profile)
                    if profile
                    else None,
                    gettext("Reason: %(reason)s", reason=reason) if reason else None,
                    "",
                    _link_line("Decide: %(url)s", "account_approval.admin_requests"),
                ],
            )

    def reservation_pending(self, r, when="", where=""):
        with _locale():
            who = r.user.email if getattr(r, "user", None) else "?"
            self.send(
                gettext("Booking to approve: %(who)s", who=who),
                [
                    gettext("%(who)s booked and waits for approval.", who=who),
                    "",
                    gettext("Mode: %(mode)s", mode=r.mode),
                    gettext("What: %(what)s", what=r.model) if r.model else None,
                    gettext("Where: %(where)s", where=where) if where else None,
                    gettext("When: %(when)s", when=when) if when else None,
                    gettext("Memory: %(gb)s GB", gb=r.memory_gb),
                    gettext("Note: %(note)s", note=r.note) if r.note else None,
                    "",
                    _link_line("Decide: %(url)s", "reservations.admin_pending"),
                ],
            )

    def lab_incidents(self, incidents):
        with _locale():
            kinds = sorted({i.kind for i in incidents})
            lines = []
            for i in incidents:
                lines += [
                    f"[{i.kind}] Spark {i.node}: {i.summary}",
                    gettext("Who: %(email)s", email=i.email) if i.email else None,
                    gettext("Booking: %(id)s", id=i.reservation_id)
                    if i.reservation_id
                    else None,
                    gettext("Model: %(model)s", model=i.model) if i.model else None,
                    i.detail or None,
                    "",
                ]
            lines.append(
                _link_line("Incidents: %(url)s", "lab_sessions.admin_incidents")
            )
            first = incidents[0]
            subject = (
                gettext(
                    "Incident on Spark %(node)s: %(summary)s",
                    node=first.node,
                    summary=first.summary,
                )
                if len(incidents) == 1
                else gettext(
                    "%(n)s incidents (%(kinds)s)",
                    n=len(incidents),
                    kinds=", ".join(kinds),
                )
            )
            self.send(subject, lines)

    def error(self, exception):
        if not current_app.config.get("ALERTS_ERRORS", True):
            return
        where = ""
        method = ""
        who = ""
        if has_request_context():
            where = request.path
            method = request.method
            try:
                from flask_login import current_user

                if current_user and current_user.is_authenticated:
                    who = current_user.email
            except Exception:
                pass
        endpoint = request.endpoint if has_request_context() else ""
        if self.quiet(("error", type(exception).__name__, endpoint or where)):
            return
        trace = traceback.format_exception(
            type(exception), exception, exception.__traceback__
        )
        tail = "".join(trace).splitlines()[-TRACE_LINES:]
        with _locale():
            self.send(
                gettext(
                    "Error: %(type)s in %(where)s",
                    type=type(exception).__name__,
                    where=where or "?",
                ),
                [
                    f"{method} {where}".strip(),
                    gettext("Who: %(email)s", email=who) if who else None,
                    f"{type(exception).__name__}: {str(exception)[:500]}",
                    "",
                    *tail,
                    "",
                    gettext(
                        "The same error stays quiet for %(n)s minutes.",
                        n=current_app.config.get("ALERTS_QUIET_MINUTES", 30),
                    ),
                ],
            )


def _link_line(message, endpoint):
    """``message`` with the address of ``endpoint``, or None (no line) when
    the product has no such page."""
    url = link(endpoint)
    return gettext(message, url=url) if url else None


def _locale():
    """Mails are written in the product's language, not the visitor's."""
    return force_locale(current_app.config.get("BABEL_DEFAULT_LOCALE", "en") or "en")
