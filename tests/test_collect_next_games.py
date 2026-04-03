from unittest.mock import MagicMock

import json
import sys

import pytest

import collect_next_games as mod


def test_safe_identifier_ok() -> None:
    assert mod.safe_identifier("public") == "public"
    assert mod.safe_identifier("next_games") == "next_games"
    assert mod.safe_identifier("FT_Odds_over05") == "FT_Odds_over05"


def test_safe_identifier_rejects_bad() -> None:
    with pytest.raises(ValueError):
        mod.safe_identifier('bad"; drop table x;--')


def test_parse_date_flex_formats() -> None:
    assert str(mod.parse_date_flex("2026-04-03")) == "2026-04-03"
    assert str(mod.parse_date_flex("03/04/2026")) == "2026-04-03"
    assert str(mod.parse_date_flex("2026/04/03")) == "2026-04-03"
    assert str(mod.parse_date_flex("03-04-2026")) == "2026-04-03"
    assert str(mod.parse_date_flex("2026-04-03T10:00:00")) == "2026-04-03"
    assert mod.parse_date_flex("") is None
    assert mod.parse_date_flex(None) is None


def test_extract_status_and_not_finished() -> None:
    assert mod.extract_status({"status": "complete"}) == "complete"
    assert mod.extract_status({"match_status": "incomplete"}) == "incomplete"
    assert mod.extract_status({"x": 1}) is None
    assert mod.is_not_finished(None) is None
    assert mod.is_not_finished("complete") is False
    assert mod.is_not_finished("finished") is False
    assert mod.is_not_finished("incomplete") is True


def test_normalize_value_numeric() -> None:
    assert mod.normalize_value("homeGoalCount", "2") == 2
    assert mod.normalize_value("awayGoalCount", "2.0") == 2
    assert mod.normalize_value("odds_ft_1", "1.95") == 1.95
    assert mod.normalize_value("odds_ft_1", "x") is None
    assert mod.normalize_value("home_name", "  ") is None


def test_build_api_url_sanitizes() -> None:
    assert mod.build_api_url("`https://webhook.datafootball.com.br/webhook/`") == "https://webhook.datafootball.com.br/webhook/matches_day"
    assert mod.build_api_url("https://webhook.datafootball.com.br/webhook") == "https://webhook.datafootball.com.br/webhook/matches_day"


def test_filter_matches_stats() -> None:
    allowed = {mod.parse_date_flex("2026-04-03")}
    matches = [
        {"id": 1, "date": "2026-04-03", "time": "10:00:00", "status": "incomplete"},
        {"id": 2, "date": "2026-04-03", "time": "10:00:00", "status": "complete"},
        {"id": None, "date": "2026-04-03", "status": "incomplete"},
        {"id": 3, "date": "2026-05-01", "status": "incomplete"},
        {"id": 4, "date": None, "status": "incomplete"},
        {"id": 5, "date": "2026-04-03"},
    ]
    kept, stats = mod.filter_matches(matches, allowed)
    assert stats["total"] == 6
    assert stats["kept"] == 1
    assert stats["finished_status"] == 1
    assert stats["missing_id"] == 1
    assert stats["date_outside"] == 1
    assert stats["missing_date"] == 1
    assert stats["unknown_status"] == 1
    assert kept[0]["id"] == 1


def test_infer_timestamp_format() -> None:
    assert mod.infer_timestamp_format(1712180000) == "unix_timestamp"
    assert mod.infer_timestamp_format("2026-04-03") == "date_string"
    assert mod.infer_timestamp_format("07:00:00") == "time_string"
    assert mod.infer_timestamp_format("2026-04-03T10:00:00Z") == "iso8601_utc_z"
    assert mod.infer_timestamp_format("2026-04-03T10:00:00+02:00") == "iso8601_with_offset"


def test_build_timezone_report_contains_headers_and_samples() -> None:
    matches = [{"id": 1, "status": "complete", "date": "2026-04-03", "time": "07:00:00"}]
    meta = {"request_url": "u", "status_code": 200, "response_headers": {"Date": "Fri, 03 Apr 2026 21:59:10 GMT", "Content-Type": "application/json"}}
    report = mod.build_timezone_report(matches, meta, 1)
    assert report["status_code"] == 200
    assert report["response_headers_subset"]["Date"].endswith("GMT")
    assert report["payload"]["matches_count"] == 1
    assert "date" in report["payload"]["candidate_datetime_keys"]
    assert report["payload"]["samples"][0]["fields"]["id"] == 1


def test_fetch_matches_with_meta_success_and_errors() -> None:
    session = MagicMock()
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {"Date": "Fri, 03 Apr 2026 21:59:10 GMT"}
    resp.json.return_value = [{"id": 1}]
    session.get.return_value = resp

    matches, meta = mod.fetch_matches_with_meta(session, "https://x/matches_day", "t", 10, None)
    assert matches == [{"id": 1}]
    assert meta["status_code"] == 200

    resp.status_code = 401
    with pytest.raises(mod.ApiError):
        mod.fetch_matches_with_meta(session, "https://x/matches_day", "t", 10, None)


def test_ensure_table_executes_sql() -> None:
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    cfg = mod.PgConfig(host="h", port=5432, db="d", user="u", password="p", schema="public", table="next_games")
    mod.ensure_table(conn, cfg)
    assert cur.execute.call_count >= 2
    conn.commit.assert_called()


def test_upsert_matches_counts_inserted_updated() -> None:
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    cur.fetchone.side_effect = [(True,), (False,), (True,)]
    cfg = mod.PgConfig(host="h", port=5432, db="d", user="u", password="p", schema="public", table="next_games")
    rows = [
        {"id": "1", "date": "2026-04-03", "time": "07:00:00", "home_name": "A", "away_name": "B"},
        {"id": "2", "date": "2026-04-03", "time": "08:00:00", "home_name": "C", "away_name": "D"},
        {"id": "3", "date": "2026-04-03", "time": "09:00:00", "home_name": "E", "away_name": "F"},
    ]
    inserted, updated, other = mod.upsert_matches(conn, cfg, rows)
    assert inserted == 2
    assert updated == 1
    assert other == 0
    assert cur.execute.call_count == 3
    conn.commit.assert_called()


def test_main_sample_dry_run(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "argv", ["collect_next_games.py", "--sample", "--dry-run"])
    rc = mod.main()
    assert rc == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert "stats" in payload


def test_main_missing_token(monkeypatch) -> None:
    monkeypatch.delenv("FOOTYSTATS_WEBHOOK_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", ["collect_next_games.py", "--dry-run"])
    rc = mod.main()
    assert rc == 2


def test_main_timezone_report_success(monkeypatch, capsys) -> None:
    monkeypatch.setenv("FOOTYSTATS_WEBHOOK_TOKEN", "t")

    class DummySession:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def get(self, url, headers=None, timeout=None):
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {"Date": "Fri, 03 Apr 2026 21:59:10 GMT", "Content-Type": "application/json; charset=utf-8"}
            resp.json.return_value = [{"id": 1, "date": "2026-04-03", "time": "07:00:00", "status": "complete"}]
            resp.text = "x"
            return resp

    monkeypatch.setattr(mod.requests, "Session", DummySession)
    monkeypatch.setattr(sys, "argv", ["collect_next_games.py", "--timezone-report", "--timezone-sample", "1"])
    rc = mod.main()
    assert rc == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["status_code"] == 200
    assert payload["response_headers_subset"]["Date"].endswith("GMT")


def test_main_db_path(monkeypatch, capsys) -> None:
    monkeypatch.setenv("PG_PASS", "x")
    monkeypatch.setenv("PG_SSLMODE", "require")
    monkeypatch.setattr(sys, "argv", ["collect_next_games.py", "--sample"])

    dummy_conn = MagicMock()
    dummy_conn.close = MagicMock()
    monkeypatch.setattr(mod.psycopg, "connect", MagicMock(return_value=dummy_conn))
    monkeypatch.setattr(mod, "ensure_table", MagicMock())
    monkeypatch.setattr(mod, "upsert_matches", MagicMock(return_value=(1, 0, 0)))

    rc = mod.main()
    assert rc == 0
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert payload["db_inserted"] == 1

