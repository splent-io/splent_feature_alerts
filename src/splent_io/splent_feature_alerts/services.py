"""Mails to the administrators about what needs them: a request for an
account, a booking that waits, an incident on a machine that is the
system's to fix, an error. And, with ALERTS_USERS, to the person who
booked: their booking was decided, their session is ready, it is about to
end, it hit a problem of its own (its model stopped, say).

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

    def send(self, subject: str, lines, to=None) -> bool:
        """Mail ``subject`` and ``lines`` (joined by line breaks) to ``to``,
        ALERTS_TO when not given. Returns whether it went or is on its way."""
        to = [to] if isinstance(to, str) else (to or recipients())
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
                    _link_line(
                        N_("Decide: %(url)s"), "account_approval.admin_requests"
                    ),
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
                    _link_line(N_("Decide: %(url)s"), "reservations.admin_pending"),
                ],
            )

    def lab_incidents(self, incidents):
        """Each incident to whom it concerns: the administrators what is the
        system's to fix (ALERTS_ADMIN_INCIDENTS), the person whose session
        it was what happened to it (ALERTS_OWNER_INCIDENTS), both or
        neither. Every one stays on the incidents page either way."""
        admin = [i for i in incidents if self._for_admin(i)]
        owners: dict[str, list] = {}
        if current_app.config.get("ALERTS_USERS", True):
            wanted = _kinds("ALERTS_OWNER_INCIDENTS")
            for i in incidents:
                if i.kind in wanted and getattr(i, "email", None):
                    owners.setdefault(i.email, []).append(i)
        if admin:
            self._incidents_to_admin(admin)
        for email, theirs in owners.items():
            self._incidents_to_owner(email, theirs)

    def _for_admin(self, incident) -> bool:
        if incident.kind not in _kinds("ALERTS_ADMIN_INCIDENTS"):
            return False
        # The GPU at work while a booking runs there is that booking's work.
        return not (incident.kind == "gpu" and incident.reservation_id)

    def _incidents_to_admin(self, incidents):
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
                _link_line(N_("Incidents: %(url)s"), "lab_sessions.admin_incidents")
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

    def _incidents_to_owner(self, email, incidents):
        """What happened to their session, in their words: no log, no kind."""
        with _locale():
            lines = []
            for i in incidents:
                lines += [*_owner_lines(i), ""]
            first = incidents[0]
            if first.reservation_id:
                lines.append(
                    _link_line(
                        N_("Your session: %(url)s"),
                        "lab_sessions.session",
                        reservation_id=first.reservation_id,
                    )
                    or _link_line(N_("Your bookings: %(url)s"), "reservations.mine")
                )
            subject = (
                _owner_subject(first)
                if len(incidents) == 1
                else gettext("%(n)s problems with your sessions", n=len(incidents))
            )
            self.send(subject, lines, to=email)

    # -- what the person who booked is told -------------------------------

    def _owner(self, r):
        """The address of the owner of ``r`` when owners are told, or None."""
        if not current_app.config.get("ALERTS_USERS", True):
            return None
        user = getattr(r, "user", None)
        return getattr(user, "email", None) or None

    def reservation_decided(self, r, approved, when="", where=""):
        to = self._owner(r)
        if not to:
            return
        with _locale():
            when = _span(r) or when
            self.send(
                gettext("Booking approved: %(when)s", when=when)
                if approved
                else gettext("Booking not approved: %(when)s", when=when),
                [
                    gettext("Your booking was approved.")
                    if approved
                    else gettext("Your booking was not approved."),
                    "",
                    gettext("What: %(what)s", what=r.model) if r.model else None,
                    gettext("Where: %(where)s", where=where) if where else None,
                    gettext("When: %(when)s", when=when) if when else None,
                    "",
                    _link_line(N_("Your bookings: %(url)s"), "reservations.mine"),
                ],
                to=to,
            )

    def session_ready(self, r):
        to = self._owner(r)
        if not to:
            return
        with _locale():
            what = r.model or gettext("Your session")
            self.send(
                gettext("Ready: %(what)s", what=what),
                [
                    gettext(
                        "%(what)s is ready on %(where)s until %(until)s.",
                        what=what,
                        where=_where(r),
                        until=_at(r.end),
                    ),
                    "",
                    _link_line(
                        N_("Go in: %(url)s"),
                        "lab_sessions.session",
                        reservation_id=r.id,
                    ),
                ],
                to=to,
            )

    def session_ending(self, r, minutes, options=()):
        to = self._owner(r)
        if not to:
            return
        with _locale():
            lines = [
                gettext(
                    "Your session on %(where)s ends at %(until)s.",
                    where=_where(r),
                    until=_at(r.end),
                ),
                "",
            ]
            if options:
                lines.append(gettext("What comes after is free. You can extend it:"))
                lines += [
                    gettext("+%(step)s min, until %(end)s", step=step, end=_at(end))
                    for step, end in options
                ]
                lines += [
                    "",
                    _link_line(
                        N_("Extend: %(url)s"),
                        "lab_sessions.session",
                        reservation_id=r.id,
                    ),
                    _link_line(
                        N_("Another time: %(url)s"),
                        "reservations.change",
                        reservation_id=r.id,
                    ),
                ]
            else:
                lines.append(
                    gettext("What comes after is taken: it cannot be extended.")
                )
            self.send(
                gettext("Your session ends in %(n)s min", n=minutes), lines, to=to
            )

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


def _kinds(setting) -> set[str]:
    raw = str(current_app.config.get(setting, "") or "")
    return {k.strip() for k in raw.split(",") if k.strip()}


def _what(incident) -> str:
    return incident.model or gettext("your session")


def _owner_subject(incident) -> str:
    what = _what(incident)
    if incident.kind == "model":
        return gettext("Your session with %(what)s stopped", what=what)
    if incident.kind == "reshard":
        return gettext("%(what)s could not be prepared to load quickly", what=what)
    if incident.kind == "save":
        return gettext("Your files from the session could not be saved")
    return gettext("A problem with %(what)s", what=what)


def _owner_lines(incident) -> list:
    """What the person is told about one incident of their session."""
    where = f"Spark {incident.node}"
    what = _what(incident)
    said = (
        gettext("What it said: %(summary)s", summary=incident.summary)
        if incident.summary
        else None
    )
    if incident.kind == "model":
        return [
            gettext(
                "The server of %(what)s stopped on %(where)s.", what=what, where=where
            ),
            said,
            gettext(
                "It usually happens when the model does not fit in memory or the "
                "server cannot run it. Try another model, or a quantised version "
                "of this one."
            ),
        ]
    if incident.kind == "reshard":
        return [
            gettext(
                "%(what)s could not be rewritten in small files on %(where)s, "
                "so it loads the slow way, if it loads.",
                what=what,
                where=where,
            ),
            said,
        ]
    if incident.kind == "save":
        told = "save" in _kinds("ALERTS_ADMIN_INCIDENTS")
        return [
            gettext(
                "Your home folder on %(where)s could not be kept in your storage "
                "when the session ended.",
                where=where,
            ),
            said,
            gettext("The administrators have been told.") if told else None,
        ]
    return [
        gettext(
            "Something went wrong with %(what)s on %(where)s.", what=what, where=where
        ),
        said,
    ]


def N_(message):
    """Marks ``message`` for the catalog and leaves it as it is: _link_line
    translates it, in the reader's language, once the address is known."""
    return message


def _link_line(message, endpoint, **values):
    """``message`` (marked with N_) with the address of ``endpoint``, or None
    (no line) when the product has no such page."""
    url = link(endpoint, **values)
    return gettext(message, url=url) if url else None


def _timeutil():
    try:
        from splent_io.splent_feature_reservations import timeutil
    except ImportError:
        return None
    return timeutil


def _at(utc) -> str:
    """A time of today as people read it here: '21:30' in local time."""
    t = _timeutil()
    return t.pretty(utc, with_day=False) if t else f"{utc:%H:%M} UTC"


def _span(r) -> str:
    t = _timeutil()
    return t.pretty_range(r.start, r.end) if t else ""


def _where(r) -> str:
    try:
        from splent_io.splent_feature_reservations.services import nodes_label

        return nodes_label(r.node_list) or "Spark"
    except Exception:
        return ", ".join(f"Spark {n}" for n in getattr(r, "node_list", []) or [])


def _locale():
    """Mails are written in the product's language, not the visitor's."""
    return force_locale(current_app.config.get("BABEL_DEFAULT_LOCALE", "en") or "en")
