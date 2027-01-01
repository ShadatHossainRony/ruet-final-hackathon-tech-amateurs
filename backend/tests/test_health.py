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
