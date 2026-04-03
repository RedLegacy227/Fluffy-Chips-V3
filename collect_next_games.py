import argparse
import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
import requests


IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

COLUMN_MAP = {
    "id": "id",
    "season": "season",
    "league": "league",
    "date": "date",
    "time": "time",
    "home_name": "Home",
    "away_name": "Away",
    "homeGoalCount": "FT_Goals_Home",
    "awayGoalCount": "FT_Goals_Away",
    "odds_ft_1": "FT_Home_odds",
    "odds_ft_x": "FT_Draw_odds",
    "odds_ft_2": "FT_Away_odds",
    "odds_1st_half_over05": "HT_Odds_over05",
    "odds_1st_half_over15": "HT_Odds_over15",
    "odds_1st_half_over25": "HT_Odds_over25",
    "odds_1st_half_over35": "HT_Odds_over35",
    "odds_1st_half_under05": "HT_Odds_under05",
    "odds_1st_half_under15": "HT_Odds_under15",
    "odds_1st_half_under25": "HT_Odds_under25",
    "odds_1st_half_under35": "HT_Odds_under35",
    "odds_btts_1st_half_yes": "HT_Odds_btts_yes",
    "odds_btts_1st_half_no": "HT_Odds_btts_no",
    "odds_ft_over05": "FT_Odds_over05",
    "odds_ft_over15": "FT_Odds_over15",
    "odds_ft_over25": "FT_Odds_over25",
    "odds_ft_over35": "FT_Odds_over35",
    "odds_ft_over45": "FT_Odds_over45",
    "odds_ft_under05": "FT_Odds_under05",
    "odds_ft_under15": "FT_Odds_under15",
    "odds_ft_under25": "FT_Odds_under25",
    "odds_ft_under35": "FT_Odds_under35",
    "odds_ft_under45": "FT_Odds_under45",
    "odds_btts_yes": "FT_Odds_btts_yes",
    "odds_btts_no": "FT_Odds_btts_no",
    "odds_doublechance_1x": "FT_Odds_doublechance_1x",
    "odds_doublechance_12": "FT_Odds_doublechance_12",
    "odds_doublechance_x2": "FT_Odds_doublechance_x2",
    "odds_1st_half_result_1": "HT_Odds_Home",
    "odds_1st_half_result_x": "HT_Odds_Draw",
    "odds_1st_half_result_2": "HT_Odds_Away",
}


STATUS_KEYS = [
    "status",
    "match_status",
    "game_status",
    "status_name",
    "state",
]


NUMERIC_INT_KEYS = {"homeGoalCount", "awayGoalCount"}
NUMERIC_FLOAT_KEYS = {
    k
    for k in COLUMN_MAP
    if k.startswith("odds_")
    or k in {"odds_ft_1", "odds_ft_x", "odds_ft_2"}
}


@dataclass
class PgConfig:
    host: str
    port: int
    db: str
    user: str
    password: str
    schema: str
    table: str


class ApiError(RuntimeError):
    pass


def get_logger(level: str) -> logging.Logger:
    logger = logging.getLogger("collect_next_games")
    if logger.handlers:
        return logger
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


def safe_identifier(value: str) -> str:
    v = str(value).strip()
    if not IDENTIFIER_RE.match(v):
        raise ValueError(f"Unsafe identifier: {value!r}")
    return v


def parse_date_flex(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    if len(text) >= 10:
        prefix = text[:10]
        for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(prefix, fmt).date()
            except ValueError:
                pass
    return None


def extract_status(match_obj: dict) -> str | None:
    for key in STATUS_KEYS:
        if key in match_obj and match_obj[key] is not None:
            s = str(match_obj[key]).strip()
            if s:
                return s
    return None


def is_not_finished(status: str | None) -> bool | None:
    if status is None:
        return None
    s = status.strip().lower()
    return s not in {"complete", "finished"}


def normalize_value(source_key: str, value: object) -> object:
    if value is None:
        return None
    if source_key in NUMERIC_INT_KEYS:
        try:
            return int(float(str(value).strip()))
        except ValueError:
            return None
    if source_key in NUMERIC_FLOAT_KEYS:
        try:
            return float(str(value).strip())
        except ValueError:
            return None
    text = str(value)
    if not text.strip():
        return None
    return text


def build_api_url(base_url: str) -> str:
    clean = base_url.strip().strip("`\"").strip()
    clean = clean.rstrip("/")
    return f"{clean}/matches_day"


def build_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }


def fetch_matches_with_meta(
    session: requests.Session,
    api_url: str,
    token: str,
    timeout_s: int,
    logger: logging.Logger | None,
) -> tuple[list[dict], dict]:
    headers = build_headers(token)
    try:
        r = session.get(api_url, headers=headers, timeout=timeout_s)
    except requests.RequestException as e:
        if logger:
            logger.error("network_error url=%s error=%s", api_url, str(e))
        raise ApiError(f"Network error calling {api_url}: {e}") from e

    meta = {
        "request_url": api_url,
        "status_code": r.status_code,
        "response_headers": {k: v for k, v in r.headers.items()},
    }

    if r.status_code in (401, 403):
        raise ApiError(f"Auth falhou ({r.status_code}). Verifique o Bearer token.")
    if r.status_code == 429:
        raise ApiError("Rate limit (429). Limite: 1800 requests/h por token.")
    if r.status_code >= 500:
        raise ApiError(f"Erro servidor ({r.status_code}): {r.text}")
    if r.status_code != 200:
        raise ApiError(f"Status inesperado ({r.status_code}): {r.text}")

    try:
        data = r.json()
    except ValueError as e:
        raise ApiError(f"JSON inválido: {r.text}") from e

    if not isinstance(data, list):
        raise ApiError("Resposta inesperada: esperado array JSON de jogos")

    out: list[dict] = []
    for item in data:
        if isinstance(item, dict):
            out.append(item)
    return out, meta


def fetch_matches(session: requests.Session, api_url: str, token: str, timeout_s: int, logger: logging.Logger | None) -> list[dict]:
    matches, _meta = fetch_matches_with_meta(session, api_url, token, timeout_s, logger)
    return matches


def infer_timestamp_format(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return "unix_timestamp" if value > 1_000_000_000 else "number"
    s = str(value).strip()
    if not s:
        return None
    if s.endswith("Z"):
        return "iso8601_utc_z"
    if "T" in s and ("+" in s[10:] or "-" in s[10:]):
        return "iso8601_with_offset"
    if "T" in s:
        return "iso8601_no_offset"
    if ":" in s and len(s) <= 8:
        return "time_string"
    if len(s) == 10 and s[4] in {"-", "/"}:
        return "date_string"
    return "string"


def build_timezone_report(matches: list[dict], meta: dict, sample_n: int) -> dict:
    now_utc = datetime.now(tz=ZoneInfo("UTC"))
    now_local = datetime.now().astimezone()
    date_header = meta.get("response_headers", {}).get("Date")

    candidate_keys: dict[str, int] = {}
    for m in matches:
        for k in m.keys():
            lk = str(k).lower()
            if any(x in lk for x in ("date", "time", "timestamp", "utc")):
                candidate_keys[k] = candidate_keys.get(k, 0) + 1

    samples: list[dict] = []
    for m in matches[: max(sample_n, 0)]:
        s = {
            "id": m.get("id"),
            "status": extract_status(m),
        }
        for k in sorted(candidate_keys.keys()):
            if k in m:
                s[k] = m.get(k)
        formats = {}
        for k, v in s.items():
            formats[k] = infer_timestamp_format(v)
        samples.append({"fields": s, "formats": formats})

    return {
        "request_url": meta.get("request_url"),
        "status_code": meta.get("status_code"),
        "response_headers_subset": {
            "Date": date_header,
            "Content-Type": meta.get("response_headers", {}).get("Content-Type"),
            "Server": meta.get("response_headers", {}).get("Server"),
        },
        "client_now": {
            "utc": now_utc.isoformat(),
            "local": now_local.isoformat(),
            "local_tz": str(now_local.tzinfo),
        },
        "payload": {
            "matches_count": len(matches),
            "candidate_datetime_keys": dict(sorted(candidate_keys.items(), key=lambda kv: (-kv[1], kv[0]))),
            "samples": samples,
        },
    }


def ensure_table(conn, cfg: PgConfig) -> None:
    schema = safe_identifier(cfg.schema)
    table = safe_identifier(cfg.table)
    full_name = f'"{schema}"."{table}"'
    cols = []
    cols.append('"id" text PRIMARY KEY')
    cols.append('"season" text')
    cols.append('"league" text')
    cols.append('"date" text')
    cols.append('"time" text')
    cols.append('"Home" text')
    cols.append('"Away" text')
    cols.append('"FT_Goals_Home" integer')
    cols.append('"FT_Goals_Away" integer')
    numeric_cols = [
        v
        for k, v in COLUMN_MAP.items()
        if k.startswith("odds_") or k in {"odds_ft_1", "odds_ft_x", "odds_ft_2"}
    ]
    for col in sorted(set(numeric_cols)):
        cols.append(f'"{col}" numeric')
    ddl = f"CREATE TABLE IF NOT EXISTS {full_name} (\n  " + ",\n  ".join(cols) + "\n)"
    with conn.cursor() as cur:
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        cur.execute(ddl)
    conn.commit()


def upsert_matches(conn, cfg: PgConfig, rows: list[dict]) -> tuple[int, int, int]:
    if not rows:
        return 0, 0, 0

    schema = safe_identifier(cfg.schema)
    table = safe_identifier(cfg.table)
    full_name = f'"{schema}"."{table}"'
    dest_cols = [COLUMN_MAP[k] for k in COLUMN_MAP]
    for c in dest_cols:
        safe_identifier(c)
    quoted_cols = [f'"{c}"' for c in dest_cols]
    update_cols = [c for c in dest_cols if c != "id"]
    set_clause = ", ".join([f'"{c}" = EXCLUDED."{c}"' for c in update_cols])
    values = []
    for m in rows:
        row = []
        for src_key in COLUMN_MAP:
            row.append(normalize_value(src_key, m.get(src_key)))
        values.append(tuple(row))

    inserted = 0
    updated = 0

    placeholders = ", ".join(["%s"] * len(dest_cols))
    sql = (
        f"INSERT INTO {full_name} ("
        + ", ".join(quoted_cols)
        + f") VALUES ({placeholders}) "
        + f"ON CONFLICT (\"id\") DO UPDATE SET {set_clause} "
        + "RETURNING (xmax = 0) AS inserted"
    )

    with conn.cursor() as cur:
        for row_values in values:
            cur.execute(sql, row_values)
            (is_inserted,) = cur.fetchone()
            if is_inserted:
                inserted += 1
            else:
                updated += 1
    conn.commit()
    return inserted, updated, len(rows) - inserted - updated


def filter_matches(matches: list[dict], allowed_dates: set[date]) -> tuple[list[dict], dict]:
    kept: list[dict] = []
    stats = {
        "total": len(matches),
        "missing_id": 0,
        "missing_date": 0,
        "date_outside": 0,
        "unknown_status": 0,
        "finished_status": 0,
        "kept": 0,
    }

    for m in matches:
        match_id = m.get("id")
        if match_id is None or not str(match_id).strip():
            stats["missing_id"] += 1
            continue

        d = parse_date_flex(m.get("date"))
        if d is None:
            stats["missing_date"] += 1
            continue
        if d not in allowed_dates:
            stats["date_outside"] += 1
            continue

        status = extract_status(m)
        not_finished = is_not_finished(status)
        if not_finished is None:
            stats["unknown_status"] += 1
            continue
        if not not_finished:
            stats["finished_status"] += 1
            continue

        kept.append(m)

    stats["kept"] = len(kept)
    return kept, stats


def sample_payload() -> list[dict]:
    return [
        {
            "id": "123",
            "season": "2025/2026",
            "league": "Example League",
            "date": date.today().strftime("%Y-%m-%d"),
            "time": "20:30",
            "home_name": "Home FC",
            "away_name": "Away FC",
            "homeGoalCount": 0,
            "awayGoalCount": 0,
            "status": "scheduled",
            "odds_ft_1": 1.9,
            "odds_ft_x": 3.2,
            "odds_ft_2": 4.1,
        }
    ]


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "INFO"))
    p.add_argument("--base-url", default=os.getenv("FOOTYSTATS_BASE_URL", "https://webhook.datafootball.com.br/webhook"))
    p.add_argument("--token", default=os.getenv("FOOTYSTATS_WEBHOOK_TOKEN"))
    p.add_argument("--timeout", type=int, default=10)
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--sample", action="store_true")
    p.add_argument("--timezone-report", action="store_true")
    p.add_argument("--timezone-sample", type=int, default=5)

    p.add_argument("--pg-host", default=os.getenv("PG_HOST", "localhost"))
    p.add_argument("--pg-port", type=int, default=int(os.getenv("PG_PORT", "5432")))
    p.add_argument("--pg-db", default=os.getenv("PG_DB", "Fornicador"))
    p.add_argument("--pg-user", default=os.getenv("PG_USER", "postgres"))
    p.add_argument("--pg-pass", default=os.getenv("PG_PASS"))
    p.add_argument("--pg-schema", default=os.getenv("PG_SCHEMA", "public"))
    p.add_argument("--pg-table", default=os.getenv("PG_TABLE", "next_games"))

    args = p.parse_args()
    logger = get_logger(args.log_level)

    allowed_dates = {date.today() + timedelta(days=i) for i in range(max(args.days, 1))}

    if args.sample:
        matches = sample_payload()
    else:
        if not args.token:
            logger.error("Falta FOOTYSTATS_WEBHOOK_TOKEN (env) ou --token")
            return 2
        api_url = build_api_url(args.base_url)
        with requests.Session() as session:
            if args.timezone_report:
                try:
                    matches, meta = fetch_matches_with_meta(session, api_url, args.token, args.timeout, logger)
                except Exception as e:
                    logger.error(str(e))
                    return 3
                report = build_timezone_report(matches, meta, args.timezone_sample)
                print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
                return 0
            try:
                matches = fetch_matches(session, api_url, args.token, args.timeout, logger)
            except Exception as e:
                logger.error(str(e))
                return 3

    filtered, stats = filter_matches(matches, allowed_dates)

    if args.dry_run:
        print(json.dumps({"stats": stats, "first": (filtered[0] if filtered else None)}, ensure_ascii=False, indent=2, default=str))
        return 0

    if not args.pg_pass:
        logger.error("Falta PG_PASS (env) ou --pg-pass")
        return 4

    cfg = PgConfig(
        host=args.pg_host,
        port=args.pg_port,
        db=args.pg_db,
        user=args.pg_user,
        password=args.pg_pass,
        schema=args.pg_schema,
        table=args.pg_table,
    )

    conninfo = {
        "host": cfg.host,
        "port": cfg.port,
        "dbname": cfg.db,
        "user": cfg.user,
        "password": cfg.password,
    }
    sslmode = os.getenv("PG_SSLMODE")
    if sslmode:
        conninfo["sslmode"] = sslmode
    conn = psycopg.connect(**conninfo)
    try:
        ensure_table(conn, cfg)
        inserted, updated, other = upsert_matches(conn, cfg, filtered)
    finally:
        conn.close()

    resumo = {
        "fetched_total": stats["total"],
        "kept_for_insert": stats["kept"],
        "skipped_missing_id": stats["missing_id"],
        "skipped_missing_date": stats["missing_date"],
        "skipped_date_outside": stats["date_outside"],
        "skipped_unknown_status": stats["unknown_status"],
        "skipped_finished_status": stats["finished_status"],
        "db_inserted": inserted,
        "db_updated": updated,
        "db_other": other,
        "schema": cfg.schema,
        "table": cfg.table,
    }
    print(json.dumps(resumo, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

