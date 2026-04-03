import os

import psycopg
import pytest

from team_timezone_admin import (
    TARGET_TZ,
    TeamsTable,
    apply_approved,
    compute_proposals,
    ensure_admin_tables,
    normalize_timezone,
    upsert_proposals,
)


def test_normalize_timezone_aliases() -> None:
    tz, err = normalize_timezone("CET")
    assert err is None
    assert tz == TARGET_TZ

    tz, err = normalize_timezone(" Europe/Berlin ")
    assert err is None
    assert tz == TARGET_TZ


def test_normalize_timezone_invalid() -> None:
    tz, err = normalize_timezone("Not/A_Timezone")
    assert tz is None
    assert err is not None


def test_compute_proposals_basic() -> None:
    teams = [
        {"team_id": 1, "team_name": "A", "league": "X", "timezone": "Europe/Berlin"},
        {"team_id": 2, "team_name": "B", "league": "X", "timezone": "UTC"},
        {"team_id": 3, "team_name": "C", "league": "X", "timezone": None},
        {"team_id": 4, "team_name": "D", "league": "X", "timezone": "Not/A_Timezone"},
    ]
    proposals, stats = compute_proposals(teams)
    assert stats["total_teams"] == 4
    assert stats["already_ok"] == 1
    assert stats["needs_change"] == 1
    assert stats["missing_timezone"] == 1
    assert stats["invalid_timezone"] == 1
    assert len(proposals) == 3
    assert all(p["new_timezone"] == TARGET_TZ for p in proposals)


@pytest.mark.skipif(
    not os.getenv("PG_INTEGRATION_TEST"),
    reason="Defina PG_INTEGRATION_TEST=1 para rodar este teste",
)
def test_integration_plan_approve_apply(tmp_path) -> None:
    host = os.getenv("PG_HOST", "localhost")
    port = int(os.getenv("PG_PORT", "5432"))
    dbname = os.getenv("PG_DB", "Fornicador")
    user = os.getenv("PG_USER", "postgres")
    password = os.getenv("PG_PASS")
    assert password

    admin_schema = "public"
    teams_schema = "public"
    teams_table = "teams_tz_test"

    conn = psycopg.connect(host=host, port=port, dbname=dbname, user=user, password=password)
    try:
        ensure_admin_tables(conn, admin_schema)
        with conn.cursor() as cur:
            cur.execute(f'CREATE TABLE IF NOT EXISTS "{teams_schema}"."{teams_table}" (id text PRIMARY KEY, name text, timezone text)')
            cur.execute(f'DELETE FROM "{teams_schema}"."{teams_table}"')
            cur.execute(
                f'INSERT INTO "{teams_schema}"."{teams_table}" (id, name, timezone) VALUES (%s, %s, %s), (%s, %s, %s)',
                ("1", "A", "UTC", "2", "B", None),
            )
        conn.commit()

        teams = TeamsTable(schema=teams_schema, table=teams_table, id_col="id", name_col="name", tz_col="timezone")
        rows = [
            {"team_id": "1", "team_name": "A", "league": None, "timezone": "UTC"},
            {"team_id": "2", "team_name": "B", "league": None, "timezone": None},
        ]
        proposals, _ = compute_proposals(rows)
        inserted, updated = upsert_proposals(conn, admin_schema, proposals)
        assert inserted + updated == 2

        with conn.cursor() as cur:
            cur.execute(f'UPDATE "{admin_schema}"."team_timezone_proposals" SET approved = true, approved_by = %s, approved_at = now() WHERE applied = false', ("test",))
        conn.commit()

        class DummyLogger:
            def info(self, *args, **kwargs):
                return None

            def warning(self, *args, **kwargs):
                return None

            def error(self, *args, **kwargs):
                return None

            def exception(self, *args, **kwargs):
                return None

        summary = apply_approved(conn, admin_schema, teams, DummyLogger())
        assert summary["applied"] == 2

        with conn.cursor() as cur:
            cur.execute(f'SELECT timezone FROM "{teams_schema}"."{teams_table}" WHERE id = %s', ("1",))
            assert cur.fetchone()[0] == TARGET_TZ
            cur.execute(f'SELECT timezone FROM "{teams_schema}"."{teams_table}" WHERE id = %s', ("2",))
            assert cur.fetchone()[0] == TARGET_TZ
    finally:
        conn.close()

