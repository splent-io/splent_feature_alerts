"""
alerts feature configuration.

ALERTS_TO
    Comma-separated addresses that get every alert. Empty sends none (and
    says so in the log once per alert).
ALERTS_SITE_URL
    The address the links in the mails start with, such as
    ``https://spark.example.org``. Empty takes the request's.
ALERTS_USERS
    Whether the person who booked is mailed too: their booking approved or
    not, their session ready, about to end. Default on.
ALERTS_ERRORS
    Whether an error the app did not handle (a 500) is mailed. Default on.
ALERTS_QUIET_MINUTES
    Minutes the same error (its type and where) stays quiet after its mail.
    Default 30.
ALERTS_ADMIN_INCIDENTS
    The kinds of incident a machine reports that are mailed to ALERTS_TO:
    what is the system's to fix. Default start,agent,mining,gpu,save. A
    "gpu" incident while a booking runs on the machine is that booking's own
    work, and is never mailed.
ALERTS_OWNER_INCIDENTS
    The kinds of incident mailed to the person whose session it was (with
    ALERTS_USERS), in words for them: what happened and what to try.
    Default model,reshard,save. A kind in neither list is only recorded,
    on the incidents page.
"""

import os


def _int(name, default):
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _bool(name, default):
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def inject_config(app):
    app.config.update(
        {
            "ALERTS_TO": os.getenv("ALERTS_TO", ""),
            "ALERTS_SITE_URL": os.getenv("ALERTS_SITE_URL", ""),
            "ALERTS_USERS": _bool("ALERTS_USERS", True),
            "ALERTS_ERRORS": _bool("ALERTS_ERRORS", True),
            "ALERTS_QUIET_MINUTES": _int("ALERTS_QUIET_MINUTES", 30),
            "ALERTS_ADMIN_INCIDENTS": os.getenv(
                "ALERTS_ADMIN_INCIDENTS", "start,agent,mining,gpu,save"
            ),
            "ALERTS_OWNER_INCIDENTS": os.getenv(
                "ALERTS_OWNER_INCIDENTS", "model,reshard,save"
            ),
        }
    )
