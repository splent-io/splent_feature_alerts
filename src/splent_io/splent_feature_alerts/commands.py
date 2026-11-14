"""CLI commands of splent_feature_alerts, under ``feature:alerts``."""

import click
from flask.cli import with_appcontext


@click.command("test")
@with_appcontext
def test():
    """Send a test alert to ALERTS_TO now."""
    from splent_framework.services.service_locator import service_proxy

    from splent_io.splent_feature_alerts.services import recipients

    to = recipients()
    if not to:
        raise click.ClickException("ALERTS_TO is empty.")
    ok = service_proxy("AlertsService").send(
        "Test alert", ["If you read this, alerts reach you."]
    )
    click.echo(f"  {'sent' if ok else 'NOT sent'} to {', '.join(to)}")


cli_commands = [test]
