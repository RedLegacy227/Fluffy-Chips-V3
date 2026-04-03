from unittest.mock import Mock

import pandas as pd
import pytest

import collect_season_games as mod


def test_safe_identifier_ok() -> None:
    assert mod.safe_identifier("public") == "public"
    assert mod.safe_identifier("Football_data") == "Football_data"
    assert mod.safe_identifier("_ok_123") == "_ok_123"


def test_safe_identifier_rejects_bad() -> None:
    with pytest.raises(ValueError):
        mod.safe_identifier('bad"; drop table x;--')


def test_apply_column_map_fills_missing() -> None:
    df = pd.DataFrame([{"id": 1, "league": "X"}])
    out = mod.apply_column_map(df, {"id": "id", "league": "league", "date": "date"})
    assert list(out.columns) == ["id", "league", "date"]
    assert out.loc[0, "date"] is None


def _make_session_with_json(payload, status_code=200):
    resp = Mock()
    resp.status_code = status_code
    resp.json = Mock(return_value=payload)
    resp.text = "x"
    session = Mock()
    session.get = Mock(return_value=resp)
    return session


def test_api_get_list_payload() -> None:
    session = _make_session_with_json([{"league": "A"}, {"league": "B"}])
    out = mod.api_get(
        session=session,
        base_url="https://example.com",
        endpoint="leagues",
        headers={"Authorization": "Bearer t"},
        min_interval_s=0.0,
        logger=None,
    )
    assert out == [{"league": "A"}, {"league": "B"}]


def test_api_get_dict_payload_with_list_value() -> None:
    session = _make_session_with_json({"data": [{"league": "A"}]})
    out = mod.api_get(
        session=session,
        base_url="https://example.com",
        endpoint="leagues",
        headers={"Authorization": "Bearer t"},
        min_interval_s=0.0,
        logger=None,
    )
    assert out == [{"league": "A"}]


def test_api_get_auth_error() -> None:
    session = _make_session_with_json({"x": 1}, status_code=401)
    with pytest.raises(mod.ApiError):
        mod.api_get(
            session=session,
            base_url="https://example.com",
            endpoint="leagues",
            headers={"Authorization": "Bearer t"},
            min_interval_s=0.0,
            logger=None,
        )

