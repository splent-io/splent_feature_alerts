"""What each alert says and to whom, with the mail service replaced by a
list."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from splent_io.splent_feature_alerts import services, signals
from splent_io.splent_feature_alerts.services import AlertsService


class Outbox:
    def __init__(self):
        self.sent = []

    def send(self, to, subject, body, html=None, sensitive=None, hold=None):
        self.sent.append(
            SimpleNamespace(to=to, subject=subject, body=body, sensitive=sensitive)
        )
        return True


@pytest.fixture
def outbox(test_app, monkeypatch, tmp_path):
    box = Outbox()
    monkeypatch.setattr(services, "STATE_DIR", str(tmp_path / "told"))
    from splent_framework.services import service_locator

    real = service_locator.service_proxy
    monkeypatch.setattr(
        service_locator,
        "service_proxy",
        lambda name: box if name == "MailService" else real(name),
    )
    for key, value in {
        "ALERTS_TO": "boss@us.es, other@us.es",
        "ALERTS_SITE_URL": "https://spark.example.org/",
        "ALERTS_ERRORS": True,
        "ALERTS_QUIET_MINUTES": 30,
        "ALERTS_USERS": True,
        "ALERTS_ADMIN_INCIDENTS": "start,agent,mining,gpu,save",
        "ALERTS_OWNER_INCIDENTS": "model,reshard,save",
        "BABEL_DEFAULT_LOCALE": "es",
    }.items():
        monkeypatch.setitem(test_app.config, key, value)
    with test_app.test_request_context("/"):
        yield box


def assert_link(mail, endpoint, path):
    """The page's address when the product has it; no empty line otherwise."""
    from flask import current_app

    if endpoint in current_app.view_functions:
        assert "https://spark.example.org" + path in mail.body
    else:
        assert "https://spark.example.org" + path not in mail.body
        assert ": \n" not in mail.body


def test_nobody_to_tell_sends_nothing(outbox, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "ALERTS_TO", " ")
    assert AlertsService().send("x", ["y"]) is False
    assert outbox.sent == []


def test_alerts_go_to_everyone_listed_and_can_be_retried(outbox):
    assert AlertsService().send("Hola", ["a", None, "b"]) is True
    (mail,) = outbox.sent
    assert mail.to == ["boss@us.es", "other@us.es"]
    assert mail.body == "a\nb\n"
    assert mail.sensitive is False


def test_a_mail_service_that_fails_is_only_logged(outbox, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(outbox, "send", broken)
    assert AlertsService().send("x", ["y"]) is False


def test_an_account_request_in_spanish_with_its_link(outbox):
    user = SimpleNamespace(email="ada@us.es")
    AlertsService().account_requested(user, "Ada Lovelace", "pdi", "Tesis")
    (mail,) = outbox.sent
    assert mail.subject == "Solicitud de cuenta: Ada Lovelace"
    assert "Correo: ada@us.es" in mail.body
    assert "Motivo: Tesis" in mail.body
    assert_link(mail, "account_approval.admin_requests", "/admin/account-requests")


def test_a_sign_up_is_told_but_an_account_an_admin_opens_is_not(outbox, monkeypatch):
    calls = []
    monkeypatch.setattr(
        signals,
        "_alerts",
        lambda: SimpleNamespace(account_requested=lambda *a, **k: calls.append(k)),
    )
    signals.on_user_registered(
        None, user=SimpleNamespace(email="a@us.es"), full_name="A", profile="pdi"
    )
    assert calls == [{"full_name": "A", "profile": "pdi", "reason": ""}]


def incident(kind="mining", summary="xmrig killed", node=1, reservation_id=7, model=""):
    return SimpleNamespace(
        kind=kind,
        node=node,
        summary=summary,
        email="ada@us.es",
        reservation_id=reservation_id,
        model=model,
        detail="pid 123",
        at=datetime(2026, 11, 14, 18, 0),
    )


def test_one_incident_names_the_machine_in_the_subject(outbox):
    AlertsService().lab_incidents([incident()])
    (mail,) = outbox.sent
    assert mail.subject == "Incidencia en el Spark 1: xmrig killed"
    assert "[mining] Spark 1: xmrig killed" in mail.body
    assert "Quién: ada@us.es" in mail.body
    assert "Reserva: 7" in mail.body
    assert_link(mail, "lab_sessions.admin_incidents", "/sessions/admin/incidents")


def test_several_incidents_go_in_one_mail(outbox):
    AlertsService().lab_incidents(
        [incident(), incident("gpu", "GPU 100 %", 2, reservation_id=None)]
    )
    (mail,) = outbox.sent
    assert mail.subject == "2 incidencias (gpu, mining)"
    assert "Spark 2: GPU 100 %" in mail.body


def test_a_model_that_stops_is_told_to_whoever_booked_not_the_admins(outbox):
    AlertsService().lab_incidents(
        [incident("model", "ValidationError: 1 validation error", model="acme/Big")]
    )
    (mail,) = outbox.sent
    assert mail.to == ["ada@us.es"]
    assert mail.subject == "Tu sesión con acme/Big se ha detenido"
    assert "El servidor de acme/Big se ha detenido en Spark 1." in mail.body
    assert "Lo que dijo: ValidationError: 1 validation error" in mail.body
    assert "[model]" not in mail.body and "pid 123" not in mail.body
    assert_link(mail, "lab_sessions.session", "/sessions/7")


def test_the_gpu_at_work_during_a_booking_is_not_an_alarm(outbox):
    AlertsService().lab_incidents([incident("gpu", "GPU at 96% for 30 min")])
    assert outbox.sent == []
    AlertsService().lab_incidents(
        [incident("gpu", "GPU at 96% for 30 min", reservation_id=None)]
    )
    (mail,) = outbox.sent
    assert mail.to == ["boss@us.es", "other@us.es"]


def test_a_lost_home_is_told_to_both(outbox):
    AlertsService().lab_incidents([incident("save", "rsync failed")])
    admin, owner = outbox.sent
    assert admin.to == ["boss@us.es", "other@us.es"] and owner.to == ["ada@us.es"]
    assert owner.subject == "No se han podido guardar los archivos de tu sesión"
    assert "Se ha avisado a los administradores." in owner.body


def test_what_goes_where_is_the_product_s_choice(outbox, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "ALERTS_ADMIN_INCIDENTS", "model")
    monkeypatch.setitem(test_app.config, "ALERTS_OWNER_INCIDENTS", "")
    AlertsService().lab_incidents([incident("model", "boom"), incident("mining")])
    (mail,) = outbox.sent
    assert mail.to == ["boss@us.es", "other@us.es"] and "[model]" in mail.body
    outbox.sent.clear()
    AlertsService().lab_incidents([incident("slow_load", "plain load")])
    assert outbox.sent == []


def test_owners_left_out_hear_nothing_of_their_incidents(outbox, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "ALERTS_USERS", False)
    AlertsService().lab_incidents([incident("model", "boom")])
    assert outbox.sent == []


def test_a_booking_that_waits(outbox):
    r = SimpleNamespace(
        user=SimpleNamespace(email="ada@us.es"),
        model="",
        mode="code",
        node_list=[1],
        start=datetime(2026, 11, 16, 9, 0),
        end=datetime(2026, 11, 16, 10, 30),
        memory_gb=40,
        note="",
    )
    AlertsService().reservation_pending(r, "lun 16 nov 10:00 – 11:30", "Spark 1")
    (mail,) = outbox.sent
    assert mail.subject == "Reserva por aprobar: ada@us.es"
    assert "Modo: code" in mail.body
    assert "Memoria: 40 GB" in mail.body
    assert "Cuándo: lun 16 nov 10:00 – 11:30" in mail.body
    assert "Dónde: Spark 1" in mail.body
    assert "Qué:" not in mail.body
    assert_link(mail, "reservations.admin_pending", "/")


def boom():
    try:
        raise ValueError("bad value")
    except ValueError as e:
        return e


def test_an_error_is_told_once_while_quiet(outbox):
    # A new service each time, as service_proxy hands it out.
    AlertsService().error(boom())
    AlertsService().error(boom())
    (mail,) = outbox.sent
    assert mail.subject == "Error: ValueError en /"
    assert "ValueError: bad value" in mail.body
    assert "Traceback" in mail.body


def test_the_quiet_is_kept_on_disk_for_every_worker(outbox, tmp_path):
    import os

    AlertsService().error(boom())
    (mark,) = [p for p in (tmp_path / "told").iterdir() if p.name != ".lock"]
    AlertsService().error(boom())
    assert len(outbox.sent) == 1
    old = mark.stat().st_mtime - 31 * 60
    os.utime(mark, (old, old))
    AlertsService().error(boom())
    assert len(outbox.sent) == 2


def test_errors_can_be_left_out(outbox, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "ALERTS_ERRORS", False)
    AlertsService().error(boom())
    assert outbox.sent == []


def test_quiet_zero_tells_every_time(outbox, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "ALERTS_QUIET_MINUTES", 0)
    AlertsService().error(boom())
    AlertsService().error(boom())
    assert len(outbox.sent) == 2


def test_a_receiver_that_fails_never_raises(outbox, monkeypatch):
    monkeypatch.setattr(signals, "_alerts", lambda: 1 / 0)
    signals.on_lab_incident(None, incidents=[incident()])
    signals.on_reservation_pending(None, reservation=None)
    signals.on_exception(None, exception=boom())


# -- the person who booked --------------------------------------------------


def booking(**over):
    values = dict(
        id=7,
        user=SimpleNamespace(email="ada@us.es"),
        model="Qwen/Qwen3-8B",
        mode="model",
        node_list=[1],
        start=datetime(2026, 11, 16, 9, 0),
        end=datetime(2026, 11, 16, 13, 0),
        memory_gb=40,
        note="",
    )
    values.update(over)
    return SimpleNamespace(**values)


def test_the_owner_hears_how_their_booking_was_decided(outbox):
    AlertsService().reservation_decided(booking(), True, where="Spark 1")
    AlertsService().reservation_decided(booking(), False, where="Spark 1")
    yes, no = outbox.sent
    assert yes.to == ["ada@us.es"] and no.to == ["ada@us.es"]
    assert yes.subject.startswith("Reserva aprobada: ")
    assert no.subject.startswith("Reserva no aprobada: ")
    assert "Tu reserva se ha aprobado." in yes.body
    assert "Tu reserva no se ha aprobado." in no.body
    assert "Qué: Qwen/Qwen3-8B" in yes.body
    assert_link(yes, "reservations.mine", "/")


def test_the_owner_hears_their_session_is_ready(outbox):
    AlertsService().session_ready(booking())
    (mail,) = outbox.sent
    assert mail.to == ["ada@us.es"]
    assert mail.subject == "Lista: Qwen/Qwen3-8B"
    assert "Qwen/Qwen3-8B está lista en " in mail.body
    assert_link(mail, "lab_sessions.session", "/sessions/7")


def test_the_owner_hears_the_end_and_what_it_can_be_extended_by(outbox):
    r = booking()
    AlertsService().session_ending(
        r, 14, [(30, datetime(2026, 11, 16, 13, 30)), (60, datetime(2026, 11, 16, 14))]
    )
    AlertsService().session_ending(r, 14, [])
    free, taken = outbox.sent
    assert free.subject == "Tu sesión termina en 14 min"
    assert free.to == ["ada@us.es"]
    assert "Lo siguiente está libre. Puedes ampliarla:" in free.body
    assert "+30 min, hasta " in free.body and "+60 min, hasta " in free.body
    assert_link(free, "lab_sessions.session", "/sessions/7")
    assert_link(free, "reservations.change", "/bookings/7/change")
    assert "Lo siguiente está ocupado: no se puede ampliar." in taken.body
    assert "+30 min" not in taken.body


def test_the_buttons_of_a_mail_speak_its_language(outbox, monkeypatch):
    """The «Label: address» lines become buttons; their label was left out
    of the catalog once, and a Spanish mail had English buttons."""
    monkeypatch.setattr(services, "link", lambda endpoint, **values: "https://x/y")
    r = booking()
    AlertsService().session_ready(r)
    AlertsService().session_ending(r, 14, [(30, datetime(2026, 11, 16, 13, 30))])
    AlertsService().reservation_decided(r, True)
    ready, ending, decided = (mail.body for mail in outbox.sent)
    assert "Entrar: https://x/y" in ready
    assert "Ampliar: https://x/y" in ending and "Otra hora: https://x/y" in ending
    assert "Tus reservas: https://x/y" in decided
    for body in (ready, ending, decided):
        assert not any(
            word in body
            for word in ("Go in:", "Extend:", "Another time:", "Your bookings:")
        )


def test_owners_can_be_left_out(outbox, test_app, monkeypatch):
    monkeypatch.setitem(test_app.config, "ALERTS_USERS", False)
    AlertsService().session_ready(booking())
    AlertsService().session_ending(booking(), 14, [])
    AlertsService().reservation_decided(booking(), True)
    assert outbox.sent == []


def test_owner_mails_need_an_owner(outbox):
    AlertsService().session_ready(booking(user=None))
    assert outbox.sent == []


def test_owner_receivers_never_raise(outbox, monkeypatch):
    monkeypatch.setattr(signals, "_alerts", lambda: 1 / 0)
    signals.on_reservation_decided(None, reservation=None, approved=True)
    signals.on_session_ready(None, reservation=None)
    signals.on_session_ending(None, reservation=None, minutes=3, options=[])
