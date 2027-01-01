import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.db.models import Base

NEW_RUN = "insert into runs (source_id, city_run_id, incarnation) values (:s, 'R-1', :i)"


def test_models_match_the_migrations(db: Connection) -> None:
    def only_tables_and_columns(_object, _name, type_, _reflected, _compare_to) -> bool:
        return type_ not in ("index", "unique_constraint")

    context = MigrationContext.configure(
        db, opts={"compare_type": True, "include_object": only_tables_and_columns}
    )
    differences = [
        d for d in compare_metadata(context, Base.metadata) if "alembic_version" not in str(d)
    ]
    assert differences == []


def test_all_five_banks_exist(db: Connection) -> None:
    banks = db.execute(text("select id, account_prefix from banks order by id")).all()
    assert banks == [
        ("BCB", "BC-"),
        ("DOEL", "DW-"),
        ("NEON", "NB-"),
        ("OHB", "OH-"),
        ("SKY", "SK-"),
    ]


def test_the_same_run_name_can_come_back(db: Connection) -> None:
    for source, incarnation in [("runner", 1), ("runner", 2), ("evaluator", 1)]:
        db.execute(text(NEW_RUN), {"s": source, "i": incarnation})
    with pytest.raises(IntegrityError):
        db.execute(text(NEW_RUN), {"s": "runner", "i": 1})


def test_an_event_is_saved_once(db: Connection) -> None:
    db.execute(text(NEW_RUN), {"s": "runner", "i": 1})
    event = text(
        "insert into inbox_events (run_id, n, kind, city_at, payload, payload_hash)"
        " select id, 1, 'MESSAGE', now(), '{}', 'x' from runs"
    )
    db.execute(event)
    with pytest.raises(IntegrityError):
        db.execute(event)


def test_case_cost_includes_calls_from_before_the_case(db: Connection) -> None:
    db.execute(text(NEW_RUN), {"s": "runner", "i": 1})
    db.execute(
        text("insert into cases (run_id, kind, opened_at) select id, 'THEFT', now() from runs")
    )
    db.execute(
        text(
            "insert into messages (run_id, message_id, case_id, bank_id, customer_id,"
            " customer_name, customer_accounts, body, city_at)"
            " select run_id, 'MSG-1', id, 'BCB', 'C-1', 'Test', '{}', 'text', now() from cases"
        )
    )
    call = (
        "insert into llm_calls ({column}, purpose, model, cost_usd, latency_ms, status)"
        " select {value}, 'test', 'test', {cost}, 1, 'OK' from messages"
    )
    db.execute(text(call.format(column="message_id", value="id", cost="0.01")))
    db.execute(text(call.format(column="case_id", value="case_id", cost="0.02")))
    calls, cost = db.execute(text("select calls, cost_usd from case_costs")).one()
    assert (calls, float(cost)) == (2, 0.03)
