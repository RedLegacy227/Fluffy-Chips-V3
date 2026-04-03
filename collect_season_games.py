import argparse
import logging
import os
import re
import time
from typing import Any

import pandas as pd
import requests
from sqlalchemy import MetaData, Table, create_engine, text
from sqlalchemy.dialects.postgresql import insert as pg_insert


DEFAULT_BASE_URL = os.getenv("FOOTYSTATS_BASE_URL", "https://webhook.datafootball.com.br/webhook")
DEFAULT_LEAGUES_ENDPOINT = os.getenv("FOOTYSTATS_LEAGUES_ENDPOINT", "leagues")
DEFAULT_MATCHES_ENDPOINT = os.getenv("FOOTYSTATS_MATCHES_ENDPOINT", "matches")

DEFAULT_PAGE_SIZE = int(os.getenv("PAGE_SIZE", "200"))
DEFAULT_SLEEP_S = float(os.getenv("SLEEP_S", "2.0"))

PG_HOST = os.getenv("PG_HOST", "localhost")
PG_PORT = int(os.getenv("PG_PORT", "5432"))
PG_DB = os.getenv("PG_DB", "Fornicador")
PG_USER = os.getenv("PG_USER", "postgres")
PG_PASS = os.getenv("PG_PASS")
PG_TABLE = os.getenv("PG_TABLE", "Football_data")
PG_SCHEMA = os.getenv("PG_SCHEMA", "public")
PG_SSLMODE = os.getenv("PG_SSLMODE")

TOKEN = os.getenv("FOOTYSTATS_WEBHOOK_TOKEN")

IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

COLUMN_MAP: dict[str, str] = {
    'id'                          : 'id',
    'season'                      : 'season',
    'league'                      : 'league',
    'date'                        : 'date',
    'time'                        : 'time',
    'status'                      : 'status',
    'home_name'                   : 'Home',
    'away_name'                   : 'Away',
    'roundID'                     : 'Round',
    'homeGoalCount'               : 'FT_Goals_Home',
    'awayGoalCount'               : 'FT_Goals_Away',
    'homeGoals'                   : 'Min_Goals_Home',
    'awayGoals'                   : 'Min_Goals_Away',
    'team_a_corners'              : 'FT_Corners_Home',
    'team_b_corners'              : 'FT_Corners_Away',
    'team_a_offsides'             : 'FT_Offsides_Home',
    'team_b_offsides'             : 'FT_Offsides_Away',
    'team_a_yellow_cards'         : 'FT_Home_YellowCards',
    'team_b_yellow_cards'         : 'FT_Away_YellowCards',
    'team_a_red_cards'            : 'FT_Home_RedCards',
    'team_b_red_cards'            : 'FT_Away_RedCards',
    'team_a_shotsOnTarget'        : 'FT_Home_shotsOnTarget',
    'team_b_shotsOnTarget'        : 'FT_Away_shotsOnTarget',
    'team_a_shotsOffTarget'       : 'FT_Home_shotsOffTarget',
    'team_b_shotsOffTarget'       : 'FT_Away_shotsOffTarget',
    'team_a_shots'                : 'FT_Home_shots',
    'team_b_shots'                : 'FT_Away_shots',
    'team_a_fouls'                : 'FT_Home_fouls',
    'team_b_fouls'                : 'FT_Away_fouls',
    'team_a_possession'           : 'FT_Home_possession',
    'team_b_possession'           : 'FT_Away_possession',
    'odds_ft_1'                   : 'FT_Home_odds',
    'odds_ft_x'                   : 'FT_Draw_odds',
    'odds_ft_2'                   : 'FT_Away_odds',
    'odds_ft_over05'              : 'FT_Odds_over05',
    'odds_ft_over15'              : 'FT_Odds_over15',
    'odds_ft_over25'              : 'FT_Odds_over25',
    'odds_ft_over35'              : 'FT_Odds_over35',
    'odds_ft_over45'              : 'FT_Odds_over45',
    'odds_ft_under05'             : 'FT_Odds_under05',
    'odds_ft_under15'             : 'FT_Odds_under15',
    'odds_ft_under25'             : 'FT_Odds_under25',
    'odds_ft_under35'             : 'FT_Odds_under35',
    'odds_ft_under45'             : 'FT_Odds_under45',
    'odds_btts_yes'               : 'FT_Odds_btts_yes',
    'odds_btts_no'                : 'FT_Odds_btts_no',
    'odds_doublechance_1x'        : 'FT_Odds_doublechance_1x',
    'odds_doublechance_12'        : 'FT_Odds_doublechance_12',
    'odds_doublechance_x2'        : 'FT_Odds_doublechance_x2',
    'odds_1st_half_result_1'      : 'HT_Odds_Home',
    'odds_1st_half_result_x'      : 'HT_Odds_Draw',
    'odds_1st_half_result_2'      : 'HT_Odds_Away',
    'odds_2nd_half_result_1'      : 'SH_Odds_Home',
    'odds_2nd_half_result_x'      : 'SH_Odds_Draw',
    'odds_2nd_half_result_2'      : 'SH_Odds_Away',
    'odds_dnb_1'                  : 'FT_Odds_dnb_Home',
    'odds_dnb_2'                  : 'FT_Odds_dnb_Away',
    'odds_team_to_score_first_1'  : 'FT_Odds_Home_to_score_first',
    'odds_team_to_score_first_x'  : 'FT_Odds_NoTeam_to_score_first',
    'odds_team_to_score_first_2'  : 'FT_Odds_Away_to_score_first',
    'odds_win_to_nil_1'           : 'FT_Odds_Home_win_to_nil',
    'odds_win_to_nil_2'           : 'FT_Odds_Away_win_to_nil',
    'odds_1st_half_over05'        : 'HT_Odds_over05',
    'odds_1st_half_over15'        : 'HT_Odds_over15',
    'odds_1st_half_over25'        : 'HT_Odds_over25',
    'odds_1st_half_over35'        : 'HT_Odds_over35',
    'odds_1st_half_under05'       : 'HT_Odds_under05',
    'odds_1st_half_under15'       : 'HT_Odds_under15',
    'odds_1st_half_under25'       : 'HT_Odds_under25',
    'odds_1st_half_under35'       : 'HT_Odds_under35',
    'odds_2nd_half_over05'        : 'SH_Odds_over05',
    'odds_2nd_half_over15'        : 'SH_Odds_over15',
    'odds_2nd_half_over25'        : 'SH_Odds_over25',
    'odds_2nd_half_over35'        : 'SH_Odds_over35',
    'odds_2nd_half_under05'       : 'SH_Odds_under05',
    'odds_2nd_half_under15'       : 'SH_Odds_under15',
    'odds_2nd_half_under25'       : 'SH_Odds_under25',
    'odds_2nd_half_under35'       : 'SH_Odds_under35',
    'odds_btts_1st_half_yes'      : 'HT_Odds_btts_yes',
    'odds_btts_1st_half_no'       : 'HT_Odds_btts_no',
    'odds_btts_2nd_half_yes'      : 'SH_Odds_btts_yes',
    'odds_btts_2nd_half_no'       : 'SH_Odds_btts_no',
    'ht_goals_team_a'             : 'HT_Goals_Home',
    'ht_goals_team_b'             : 'HT_Goals_Away',
    'goals_2hg_team_a'            : 'SH_Goals_Home',
    'goals_2hg_team_b'            : 'SH_Goals_Away',
    'team_a_fh_corners'           : 'HT_Home_Corners',
    'team_b_fh_corners'           : 'HT_Away_Corners',
    'team_a_2h_corners'           : 'SH_Home_Corners',
    'team_b_2h_corners'           : 'SH_Away_Corners',
    'team_a_fh_cards'             : 'team_a_fh_cards',
    'team_b_fh_cards'             : 'team_b_fh_cards',
    'team_a_2h_cards'             : 'team_a_2h_cards',
    'team_b_2h_cards'             : 'team_b_2h_cards',
    'team_a_dangerous_attacks'    : 'FT_Home_dangerous_attacks',
    'team_b_dangerous_attacks'    : 'FT_Away_dangerous_attacks',
    'team_a_attacks'              : 'FT_Home_attacks',
    'team_b_attacks'              : 'FT_Away_attacks',
    'team_a_penalty_goals'        : 'FT_Home_penalty_goals',
    'team_b_penalty_goals'        : 'FT_Away_penalty_goals',
    'team_a_penalty_missed'       : 'FT_Home_penalty_missed',
    'team_b_penalty_missed'       : 'FT_Away_penalty_missed',
    'team_a_throwins'             : 'FT_Home_throwins',
    'team_b_throwins'             : 'FT_Away_throwins',
    'team_a_freekicks'            : 'FT_Home_freekicks',
    'team_b_freekicks'            : 'FT_Away_freekicks',
    'team_a_goalkicks'            : 'FT_Home_goalkicks',
    'team_b_goalkicks'            : 'FT_Away_goalkicks',
}


class ApiError(RuntimeError):
    pass


def get_logger(level: str) -> logging.Logger:
    logger = logging.getLogger("collect_season_games")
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


def build_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }


def rate_limit_sleep(min_interval_s: float, state: dict[str, float]) -> None:
    now = time.monotonic()
    last = state.get("last_call", 0.0)
    wait = (last + min_interval_s) - now
    if wait > 0:
        time.sleep(wait)
    state["last_call"] = time.monotonic()


def api_get(
    session: requests.Session,
    base_url: str,
    endpoint: str,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
    retries: int = 3,
    timeout_s: int = 30,
    min_interval_s: float = DEFAULT_SLEEP_S,
    logger: logging.Logger | None = None,
) -> list[dict]:
    clean_base = base_url.rstrip("/")
    url = f"{clean_base}/{endpoint.lstrip('/')}"
    rl_state: dict[str, float] = {}

    for attempt in range(1, retries + 1):
        rate_limit_sleep(min_interval_s, rl_state)
        try:
            resp = session.get(url, headers=headers, params=params or {}, timeout=timeout_s)
        except requests.RequestException as e:
            if logger:
                logger.warning("request_failed attempt=%s/%s url=%s error=%s", attempt, retries, url, str(e))
            if attempt == retries:
                raise ApiError(f"Network error calling {url}: {e}") from e
            time.sleep(2 ** (attempt - 1))
            continue

        status = resp.status_code
        if status in (401, 403):
            raise ApiError(f"Auth failed ({status}) calling {url}")
        if status == 429:
            if logger:
                logger.warning("rate_limited attempt=%s/%s url=%s", attempt, retries, url)
            if attempt == retries:
                raise ApiError(f"Rate limited (429) calling {url}")
            time.sleep(2 ** attempt)
            continue
        if status >= 500:
            if logger:
                logger.warning("server_error attempt=%s/%s url=%s status=%s", attempt, retries, url, status)
            if attempt == retries:
                raise ApiError(f"Server error ({status}) calling {url}: {resp.text}")
            time.sleep(2 ** (attempt - 1))
            continue
        if status != 200:
            raise ApiError(f"Unexpected status ({status}) calling {url}: {resp.text}")

        try:
            data = resp.json()
        except ValueError as e:
            raise ApiError(f"Invalid JSON calling {url}: {resp.text}") from e

        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        if isinstance(data, dict):
            for v in data.values():
                if isinstance(v, list):
                    return [x for x in v if isinstance(x, dict)]
            return [data]
        return []

    return []


def fetch_matches(
    session: requests.Session,
    base_url: str,
    matches_endpoint: str,
    headers: dict[str, str],
    liga: str,
    temporada: str | int,
    page_size: int,
    join_key: str,
    sleep_s: float,
    logger: logging.Logger,
) -> pd.DataFrame:
    all_rows: list[dict] = []
    seen_ids: set[Any] = set()
    page = 1
    base_params: dict[str, Any] = {"liga": liga, "temporada": temporada}

    while True:
        rows = api_get(
            session=session,
            base_url=base_url,
            endpoint=matches_endpoint,
            headers=headers,
            params={**base_params, "page": page, "limit": page_size},
            retries=3,
            timeout_s=30,
            min_interval_s=sleep_s,
            logger=logger,
        )
        if not rows:
            break

        page_ids = {r.get(join_key) for r in rows if r.get(join_key) is not None}
        if not (page_ids - seen_ids):
            break

        all_rows.extend(rows)
        seen_ids.update(page_ids)

        if len(rows) != page_size:
            break

        page += 1

    df = pd.DataFrame(all_rows)
    if join_key in df.columns:
        df = df.drop_duplicates(subset=join_key, keep="first")
    return df


def apply_column_map(df: pd.DataFrame, col_map: dict[str, str]) -> pd.DataFrame:
    missing = [c for c in col_map if c not in df.columns]
    for c in missing:
        df[c] = None
    return df[list(col_map.keys())].rename(columns=col_map)


def validate_dataframe_columns(df: pd.DataFrame) -> None:
    for c in df.columns:
        safe_identifier(str(c))


def get_engine() -> Any:
    if not PG_PASS:
        raise RuntimeError("Missing PG_PASS")
    url = f"postgresql+psycopg://{PG_USER}:{PG_PASS}@{PG_HOST}:{PG_PORT}/{PG_DB}"
    if PG_SSLMODE:
        url += f"?sslmode={PG_SSLMODE}"
    return create_engine(url, echo=False, pool_pre_ping=True)


def _pg_type(col_name: str, dtype: Any, pk: str) -> str:
    if col_name == pk:
        return "BIGINT PRIMARY KEY"
    s = str(dtype)
    if s.startswith("int"):
        return "BIGINT"
    if s.startswith("float"):
        return "DOUBLE PRECISION"
    if "bool" in s:
        return "BOOLEAN"
    return "TEXT"


def upsert_to_postgres(df: pd.DataFrame, engine: Any, table: str, schema: str, pk: str = "id", chunk: int = 200) -> dict:
    safe_schema = safe_identifier(schema)
    safe_table = safe_identifier(table)
    validate_dataframe_columns(df)

    if pk not in df.columns:
        raise ValueError(f"Primary key column not present: {pk!r}")

    col_defs = ", ".join(f"\"{col}\" {_pg_type(col, df[col].dtype, pk)}" for col in df.columns)
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{safe_schema}"'))
        conn.execute(text(f'CREATE TABLE IF NOT EXISTS "{safe_schema}"."{safe_table}" ({col_defs})'))

    meta = MetaData()
    tbl_obj = Table(safe_table, meta, schema=safe_schema, autoload_with=engine)
    cols = [c.name for c in tbl_obj.columns]
    upd_cols = [c for c in cols if c != pk]

    records = df[cols].where(df[cols].notna(), other=None).to_dict(orient="records")
    affected = 0
    with engine.begin() as conn:
        for i in range(0, len(records), chunk):
            batch = records[i : i + chunk]
            stmt = pg_insert(tbl_obj).values(batch)
            stmt = stmt.on_conflict_do_update(index_elements=[pk], set_={c: stmt.excluded[c] for c in upd_cols})
            affected += conn.execute(stmt).rowcount
    return {"total_processados": len(df), "linhas_afectadas": affected}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "INFO"))

    p.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p.add_argument("--leagues-endpoint", default=DEFAULT_LEAGUES_ENDPOINT)
    p.add_argument("--matches-endpoint", default=DEFAULT_MATCHES_ENDPOINT)
    p.add_argument("--token", default=os.getenv("FOOTYSTATS_WEBHOOK_TOKEN"))

    p.add_argument("--page-size", type=int, default=DEFAULT_PAGE_SIZE)
    p.add_argument("--sleep-s", type=float, default=DEFAULT_SLEEP_S)
    p.add_argument("--join-key", default=os.getenv("JOIN_KEY", "id"))

    p.add_argument("--seasons", default=os.getenv("SEASONS", "auto"))
    p.add_argument("--league", default=os.getenv("LEAGUE"))
    return p.parse_args()


def compute_target_seasons(value: str) -> list[str | int]:
    v = str(value).strip()
    if v.lower() == "auto":
        import datetime

        year = datetime.datetime.now().year
        return [f"{year - 1}/{year}", year]
    parts = [x.strip() for x in v.split(",") if x.strip()]
    out: list[str | int] = []
    for p in parts:
        if p.isdigit():
            out.append(int(p))
        else:
            out.append(p)
    return out


def main() -> int:
    args = parse_args()
    logger = get_logger(args.log_level)

    if not args.token:
        logger.error("Missing FOOTYSTATS_WEBHOOK_TOKEN (or --token)")
        return 2

    headers = build_headers(args.token)
    engine = get_engine()

    with requests.Session() as session:
        logger.info("fetching_leagues endpoint=%s", args.leagues_endpoint)
        leagues_resp = api_get(
            session=session,
            base_url=args.base_url,
            endpoint=args.leagues_endpoint,
            headers=headers,
            params=None,
            retries=3,
            timeout_s=30,
            min_interval_s=args.sleep_s,
            logger=logger,
        )

        leagues = [r.get("league") for r in leagues_resp if isinstance(r, dict) and r.get("league")]
        if args.league:
            leagues = [x for x in leagues if x == args.league]

        seasons = compute_target_seasons(args.seasons)
        logger.info("leagues=%s seasons=%s", len(leagues), seasons)

        total_affected = 0
        for liga in leagues:
            skip_single_year = False
            for season in seasons:
                if isinstance(season, int) and skip_single_year:
                    skip_single_year = False
                    continue
                if isinstance(season, int):
                    skip_single_year = False

                df = fetch_matches(
                    session=session,
                    base_url=args.base_url,
                    matches_endpoint=args.matches_endpoint,
                    headers=headers,
                    liga=liga,
                    temporada=season,
                    page_size=args.page_size,
                    join_key=args.join_key,
                    sleep_s=args.sleep_s,
                    logger=logger,
                )
                if df.empty:
                    continue

                out = apply_column_map(df.copy(), COLUMN_MAP)
                try:
                    st = upsert_to_postgres(out, engine, PG_TABLE, PG_SCHEMA, pk="id", chunk=500)
                    total_affected += st["linhas_afectadas"]
                    logger.info("upsert_ok league=%s season=%s rows=%s affected=%s", liga, season, out.shape[0], st["linhas_afectadas"])
                except Exception as e:
                    logger.exception("upsert_failed league=%s season=%s error=%s", liga, season, str(e))

                if isinstance(season, str) and "/" in season:
                    skip_single_year = True

        logger.info("done total_affected=%s", total_affected)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
