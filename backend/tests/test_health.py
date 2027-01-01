import asyncio

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text


def test_health_shows_if_the_worker_is_alive(database: str) -> None:
    # Imported here, because the address of the database is known only now.
    from app.db.session import engine
    from app.main import app
    from app.worker import save_heartbeat

    async def beat_twice() -> None:
        await save_heartbeat()
        await save_heartbeat()
        await engine.dispose()

    def worker_status() -> str:
        with TestClient(app) as client:
            response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json()["database"] == "ok"
        return response.json()["worker"]

    assert worker_status() == "unknown"
    asyncio.run(beat_twice())
    assert worker_status() == "ok"

    admin = create_engine(database)
    with admin.begin() as connection:
        connection.execute(text("update heartbeats set beat_at = now() - interval '1 minute'"))
    admin.dispose()
    assert worker_status() == "late"
