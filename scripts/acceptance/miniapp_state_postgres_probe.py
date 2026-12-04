"""Exercise the actual state guard against a disposable PostgreSQL service."""
import os

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from core.mini_app_service import _expected_state_row, _read_state_snapshot
from core.models import CanvasState


def main():
    engine = create_engine(URL.create(
        "postgresql+psycopg2", username="state_probe",
        password="synthetic-local-state-probe", host="127.0.0.1",
        port=int(os.environ["PROBE_PORT"]), database="state_probe",
    ))
    try:
        with engine.begin() as db:
            assert db.execute(text("select current_database()")).scalar_one() == "state_probe"
            assert 150000 <= int(db.execute(text("show server_version_num")).scalar_one()) < 160000
            db.execute(CreateTable(CanvasState.__table__, include_foreign_key_constraints=[]))
            db.execute(CanvasState.__table__.insert().values(
                id="state", canvas_id="canvas", tenant_id="tenant", version=1,
                state={"n": 1},
            ))

        with Session(engine) as first:
            original = _read_state_snapshot(first, "canvas")
            assert original.state == {"n": 1}

        with Session(engine) as peer:
            peer.query(CanvasState).filter_by(id="state").update(
                {CanvasState.state: {"n": 20}},
            )
            peer.commit()

        with Session(engine) as writer:
            assert _expected_state_row(writer, "canvas", original).update(
                {CanvasState.version: CanvasState.version}, synchronize_session=False,
            ) == 0
            current = _read_state_snapshot(writer, "canvas")
            assert (current.version, current.state) == (1, {"n": 20})
            assert _expected_state_row(writer, "canvas", current).update(
                {CanvasState.version: 2, CanvasState.state: {"n": 21}},
                synchronize_session=False,
            ) == 1
            writer.commit()

        with Session(engine) as verifier:
            final = _read_state_snapshot(verifier, "canvas")
            assert (final.version, final.state) == (2, {"n": 21})
        print("PostgreSQL 15: stale JSONB refused, matching update committed, fresh readback passed.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
