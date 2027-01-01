from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text


def test_health_shows_if_the_worker_is_alive(client: TestClient, database: str) -> None:
    from app.worker import save_heartbeat

    def worker_status() -> str:
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json()["database"] == "ok"
        return response.json()["worker"]

    assert worker_status() == "unknown"
    client.portal.call(save_heartbeat)
    client.portal.call(save_heartbeat)
    assert worker_status() == "ok"

    engine = create_engine(database)
    with engine.begin() as connection:
        connection.execute(text("update heartbeats set beat_at = now() - interval '1 minute'"))
    engine.dispose()
    assert worker_status() == "late"


def test_the_worker_check_looks_at_the_heartbeat(client: TestClient, sql) -> None:
    from app.worker import save_heartbeat
    from app.worker_check import is_alive

    assert client.portal.call(is_alive) is False
    client.portal.call(save_heartbeat)
    assert client.portal.call(is_alive) is True
    sql("update heartbeats set beat_at = now() - interval '31 seconds'")
    assert client.portal.call(is_alive) is False


def test_health_counts_the_banks_whose_rules_are_ready(client: TestClient, sql, monkeypatch):
    from datetime import timedelta

    from app.documents.freeze_rules import _hash
    from app.portal import health

    monkeypatch.setattr(health, "COUNT_RULES_EVERY", timedelta(0))
    assert client.get("/api/health").json()["rules"] == "0/5"
    sql(
        "insert into documents (document_id, issuer, title, issued, effective, body,"
        " extraction_method, content_hash) values ('T-1', 'NEON', '', '2026-01-01', '2026-01-01',"
        " 'freeze with a trace', 'ORIGINAL', 'x')"
    )
    key = _hash([SimpleNamespace(content_hash=b"x")])
    sql("insert into freeze_rules values (:key, 'NEON', '{T-1}', '{}', now())", key=key)
    assert client.get("/api/health").json()["rules"] == "1/5"
