"""Phase E S1-S3: physical actions requested through language become one-time proposals a human confirms."""
import pytest

from app.domain.actors import Actor
from app.domain.proposals import PROPOSAL_TTL_SECONDS, ProposalError, new_proposal

PIN = "4321"
ACTIVATE = "/api/alarma/activar"
OPERATOR_LLM = Actor("admin_u", "llm", True)


@pytest.fixture
def clock(monkeypatch):
    from app.adapters import composition

    now = {"t": 5_000.0}
    monkeypatch.setattr(composition.proposals, "clock", lambda: now["t"])
    return now


def siren_paths(siren):
    return [c["url"].rsplit(":5000", 1)[-1] for c in siren.calls]


def audit_rows():
    from app.database import SessionLocal
    from app.models import models

    db = SessionLocal()
    try:
        return [(r.actor_name, r.channel, r.action, r.result)
                for r in db.query(models.PhysicalActionLog).order_by(models.PhysicalActionLog.id)]
    finally:
        db.close()


def propose(tool="activate_siren", args=None, actor=OPERATOR_LLM, origin="chat"):
    from app.adapters.composition import proposals

    return proposals.propose(actor, tool, args if args is not None else {"duration_seconds": 30}, origin=origin)


def confirm(client, headers, pid, pin=PIN):
    return client.post(f"/api/actions/{pid}/confirm", json={"pin": pin}, headers=headers)


# -- pure rule -------------------------------------------------------------------------------------
def test_new_proposal_uses_the_canonical_tool_and_the_ttl():
    p = new_proposal("abcd1234", "activar_sirena", {"duracion_segundos": 30}, origin="chat",
                     requested_by="admin_u", now=100.0)
    assert (p.tool, p.status, p.expires_at) == ("activate_siren", "pending", 100.0 + PROPOSAL_TTL_SECONDS)


def test_unknown_tool_cannot_be_proposed():
    with pytest.raises(ProposalError):
        new_proposal("abcd1234", "open_vault", {}, origin="chat", requested_by="x", now=0.0)


# -- proposing never acts (S1) ----------------------------------------------------------------------
def test_proposing_does_not_touch_the_hardware(client, siren, clock):
    result = propose()
    assert result["status"] == "proposed"
    assert siren.calls == []
    assert audit_rows() == []
    p = result["proposal"]
    assert p["tool"] == "activate_siren"
    assert p["expires_at"] == 5_000.0 + PROPOSAL_TTL_SECONDS
    assert len(p["id"]) >= 8


def test_proposer_without_permission_is_denied_at_once(client, siren, clock):
    result = propose(actor=Actor("monitor_u", "llm", False))
    assert result["status"] == "denied"
    assert siren.calls == []


def test_pending_proposals_are_listed(client, admin_headers, clock):
    pid = propose()["proposal"]["id"]
    rows = client.get("/api/actions/pending", headers=admin_headers).json()
    assert [r["id"] for r in rows] == [pid]
    assert rows[0]["requested_by"] == "admin_u"
    assert rows[0]["origin"] == "chat"


def test_pending_list_requires_login(client):
    assert client.get("/api/actions/pending").status_code == 401


# -- confirming (S2, S3) ------------------------------------------------------------------------------
def test_confirm_with_pin_runs_the_action_once_as_the_confirming_human(client, admin_headers, siren, clock):
    pid = propose()["proposal"]["id"]
    res = confirm(client, admin_headers, pid)
    assert res.status_code == 200, res.text
    assert res.json()["result"]["status"] == "success"
    assert siren_paths(siren) == [ACTIVATE]
    assert audit_rows() == [("admin_u", "rest", "activate_siren", "success")]

    again = confirm(client, admin_headers, pid)
    assert again.status_code == 409
    assert siren_paths(siren) == [ACTIVATE]
    assert client.get("/api/actions/pending", headers=admin_headers).json() == []


def test_expired_proposal_executes_nothing(client, admin_headers, siren, clock):
    pid = propose()["proposal"]["id"]
    clock["t"] += PROPOSAL_TTL_SECONDS
    res = confirm(client, admin_headers, pid)
    assert res.status_code == 410
    assert siren.calls == []
    assert client.get("/api/actions/pending", headers=admin_headers).json() == []


def test_unknown_proposal_is_404(client, admin_headers, siren):
    assert confirm(client, admin_headers, "deadbeefdeadbeef").status_code == 404
    assert siren.calls == []


def test_wrong_pin_executes_nothing_and_is_audited(client, admin_headers, siren, clock):
    pid = propose()["proposal"]["id"]
    assert confirm(client, admin_headers, pid, pin="0000").status_code == 401
    assert siren.calls == []
    assert audit_rows() == [("admin_u", "rest", "activate_siren", "denied")]
    assert confirm(client, admin_headers, pid).status_code == 200  # still pending after a wrong PIN


def test_user_without_permission_cannot_confirm_or_probe_the_pin(client, monitor_headers, siren, clock):
    pid = propose()["proposal"]["id"]
    assert confirm(client, monitor_headers, pid, pin="0000").status_code == 403
    assert confirm(client, monitor_headers, pid).status_code == 403
    assert siren.calls == []
    assert [r[3] for r in audit_rows()] == ["denied", "denied"]


def test_failed_action_is_reported_and_not_retried(client, admin_headers, siren, clock):
    siren.fail = True
    pid = propose()["proposal"]["id"]
    res = confirm(client, admin_headers, pid)
    assert res.status_code == 200
    assert res.json()["result"]["status"] == "failed"
    assert confirm(client, admin_headers, pid).status_code == 409


def test_reject_needs_permission_but_no_pin(client, admin_headers, monitor_headers, siren, clock):
    pid = propose()["proposal"]["id"]
    assert client.post(f"/api/actions/{pid}/reject", headers=monitor_headers).status_code == 403
    assert client.post(f"/api/actions/{pid}/reject", headers=admin_headers).status_code == 200
    assert confirm(client, admin_headers, pid).status_code == 409
    assert siren.calls == []


def test_confirm_requires_login(client, clock):
    pid = propose()["proposal"]["id"]
    assert client.post(f"/api/actions/{pid}/confirm", json={"pin": PIN}).status_code == 401


def test_concurrent_confirms_execute_once(client, admin_headers, siren, clock):
    from app.adapters.composition import proposals

    pid = propose()["proposal"]["id"]
    human = Actor("admin_u", "rest", True)
    results = [proposals.confirm(human, pid)["status"] for _ in range(3)]
    assert results == ["confirmed", "already_decided", "already_decided"]
    assert siren_paths(siren) == [ACTIVATE]
