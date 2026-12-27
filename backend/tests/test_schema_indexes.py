"""The test schema must carry the indexes that the code relies on for correctness.

The follow-up enrollment insert uses ON CONFLICT (sequence_id, contact_id) WHERE status = 'active', which only works while the
partial unique index exists. A run in which the index was missing failed on that insert (Phase 3B run 3). These tests pin the
index in the database after the session's migrations, and check that the model declares the same index so a schema built from
the models matches the migrations.
"""

import os

import sqlalchemy as sa

from app.models.followup import FollowupEnrollment


def _index_defs(table: str) -> dict[str, str]:
    eng = sa.create_engine(os.environ["DATABASE_URL_SYNC"])
    try:
        with eng.connect() as c:
            rows = c.execute(sa.text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = :t"), {"t": table}).all()
        return {name: definition for name, definition in rows}
    finally:
        eng.dispose()


def test_followup_active_enrollment_partial_unique_index_exists_after_migrations():
    defs = _index_defs("followup_enrollments")
    assert "uq_followup_active_enrollment" in defs, f"missing index; table has: {sorted(defs)}"
    definition = defs["uq_followup_active_enrollment"]
    assert "UNIQUE" in definition
    assert "(sequence_id, contact_id)" in definition
    assert "WHERE ((status)::text = 'active'::text)" in definition


def test_model_declares_the_same_followup_index_as_the_migration():
    declared = {i.name: i for i in FollowupEnrollment.__table__.indexes}
    assert "uq_followup_active_enrollment" in declared
    idx = declared["uq_followup_active_enrollment"]
    assert idx.unique is True
    assert [c.name for c in idx.columns] == ["sequence_id", "contact_id"]
    assert idx.dialect_options["postgresql"]["where"] is not None
