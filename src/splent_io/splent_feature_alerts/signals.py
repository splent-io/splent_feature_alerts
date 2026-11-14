"""What the alerts feature listens to.

- auth's ``user-registered`` from someone not signed in: a sign-up, which
  with account_approval is a request an administrator decides.
- reservations' ``reservation-pending``: a booking waiting for approval.
- lab_sessions' ``lab-incident``: what a machine's agent reported.
- reservations' ``reservation-decided`` and lab_sessions' ``session-ready``
  and ``session-ending``: mailed to the person who booked (ALERTS_USERS).
- Flask's ``got_request_exception``: an error the app did not handle,
  connected in init_feature.

Each receiver only mails, and never raises into the sender.
"""

from flask import current_app
from splent_framework.signals.signal_utils import connect_signal
from splent_framework.services.service_locator import service_proxy


def _alerts():
    return service_proxy("AlertsService")


@connect_signal("user-registered", "splent_feature_alerts")
def on_user_registered(sender, user, **kwargs):
    try:
        from flask_login import current_user

        if current_user and current_user.is_authenticated:
            return  # opened by an administrator
        _alerts().account_requested(
            user,
            full_name=kwargs.get("full_name") or "",
            profile=kwargs.get("profile") or "",
            reason=kwargs.get("reason") or "",
        )
    except Exception:
        current_app.logger.exception("account alert failed")


@connect_signal("reservation-pending", "splent_feature_alerts")
def on_reservation_pending(sender, reservation, **kwargs):
    try:
        _alerts().reservation_pending(
            reservation,
            when=kwargs.get("when") or "",
            where=kwargs.get("where") or "",
        )
    except Exception:
        current_app.logger.exception("booking alert failed")


@connect_signal("lab-incident", "splent_feature_alerts")
def on_lab_incident(sender, incidents, **kwargs):
    try:
        if incidents:
            _alerts().lab_incidents(list(incidents))
    except Exception:
        current_app.logger.exception("incident alert failed")


@connect_signal("reservation-decided", "splent_feature_alerts")
def on_reservation_decided(sender, reservation, approved, **kwargs):
    try:
        _alerts().reservation_decided(
            reservation,
            approved,
            when=kwargs.get("when") or "",
            where=kwargs.get("where") or "",
        )
    except Exception:
        current_app.logger.exception("decision mail failed")


@connect_signal("session-ready", "splent_feature_alerts")
def on_session_ready(sender, reservation, **kwargs):
    try:
        _alerts().session_ready(reservation)
    except Exception:
        current_app.logger.exception("ready mail failed")


@connect_signal("session-ending", "splent_feature_alerts")
def on_session_ending(sender, reservation, minutes=None, options=(), **kwargs):
    try:
        _alerts().session_ending(reservation, minutes, list(options or ()))
    except Exception:
        current_app.logger.exception("ending mail failed")


def on_exception(sender, exception, **kwargs):
    try:
        _alerts().error(exception)
    except Exception:
        current_app.logger.exception("error alert failed")
