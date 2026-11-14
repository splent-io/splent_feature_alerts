"""alerts: mails the administrators what needs them (account requests,
bookings to approve, incidents on the machines, errors), through the mail
feature. See signals.py for what it listens to."""

from flask import got_request_exception
from splent_framework.blueprints.base_blueprint import create_blueprint
from splent_framework.services.service_locator import register_service

from splent_io.splent_feature_alerts.services import AlertsService

alerts_bp = create_blueprint(__name__)


def init_feature(app):
    register_service(app, "AlertsService", AlertsService)
    from splent_io.splent_feature_alerts.signals import on_exception

    got_request_exception.connect(on_exception, app)


def inject_context_vars(app):
    return {}
