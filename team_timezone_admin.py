import argparse
import json
import logging
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg


TARGET_TZ = "Europe/Berlin"

TZ_ALIASES = {
    "berlin": TARGET_TZ,
    "europe/berlin": TARGET_TZ,
    "cet": TARGET_TZ,
    "cest": TARGET_TZ,
    "utc+1": TARGET_TZ,
    "utc+01": TARGET_TZ,
    "utc+01:00": TARGET_TZ,
    "utc+2": TARGET_TZ,
    "utc+02": TARGET_TZ,
    "utc+02:00": TARGET_TZ,
    "gmt+1": TARGET_TZ,
    "gmt+01": TARGET_TZ,
    "gmt+01:00": TARGET_TZ,
    "gmt+2": TARGET_TZ,
    "gmt+02": TARGET_TZ,
    "gmt+02:00": TARGET_TZ,
}


@dataclass(frozen=True)
class PgConfig:
    host: str
    port: int
    dbname: str
    user: str
    password: str


@dataclass(frozen=True)
class TeamsTable:
    schema: str
    table: str
    id_col: str
    name_col: str
    tz_col: str
    league_col: str | None = None


def setup_logging(level: str) -> logging.Logger:
    logger = logging.getLogger("team_timezone_admin")
    if logger.handlers:
        return logger
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler(stream=sys.stdout)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    return logger


def normalize_timezone(value: Any) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    raw = str(value).strip()
    if not raw:
        return None, None

    key = raw.strip().lower().replace(" ", "")
    if key in TZ_ALIASES:
        return TZ_ALIASES[key], None

    try:
        ZoneInfo(raw)
        return raw, None
    except ZoneInfoNotFoundError:
        return None, f"timezone_invalido: {raw}"


def ensure_admin_tables(conn, schema: str) -> None:
    proposals = f'"{schema}"."team_timezone_proposals"'
    audit = f'"{schema}"."team_timezone_audit"'
    with conn.cursor() as cur:
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {proposals} (
              proposal_id bigserial PRIMARY KEY,
              team_id text NOT NULL,
              team_name text,
              league text,
              old_timezone text,
              new_timezone text NOT NULL,
              reason text,
              approved boolean NOT NULL DEFAULT false,
              approved_by text,
              approved_at timestamptz,
              applied boolean NOT NULL DEFAULT false,
              applied_at timestamptz,
              created_at timestamptz NOT NULL DEFAULT now(),
              updated_at timestamptz NOT NULL DEFAULT now(),
              UNIQUE(team_id, new_timezone)
            )
            """
        )
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {audit} (
              audit_id bigserial PRIMARY KEY,
              team_id text NOT NULL,
              team_name text,
              league text,
              old_timezone text,
              new_timezone text NOT NULL,
              reason text,
              approved_by text,
              approved_at timestamptz,
              applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
    conn.commit()


def connect_pg(cfg: PgConfig):
    return psycopg.connect(
        host=cfg.host,
        port=cfg.port,
        dbname=cfg.dbname,
        user=cfg.user,
        password=cfg.password,
    )


def fetch_teams(conn, teams: TeamsTable, league_value: str | None) -> list[dict]:
    full_name = f'"{teams.schema}"."{teams.table}"'
    cols = [teams.id_col, teams.name_col, teams.tz_col]
    if teams.league_col:
        cols.append(teams.league_col)

    select_cols = ", ".join([f'"{c}"' for c in cols])
    sql = f"SELECT {select_cols} FROM {full_name}"
    params: list[Any] = []
    if teams.league_col and league_value is not None:
        sql += f' WHERE "{teams.league_col}" = %s'
        params.append(league_value)

    out: list[dict] = []
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        for row in rows:
            record = {
                "team_id": row[0],
                "team_name": row[1],
                "timezone": row[2],
                "league": row[3] if teams.league_col else None,
            }
            out.append(record)
    return out


def compute_proposals(teams_rows: list[dict]) -> tuple[list[dict], dict]:
    proposals: list[dict] = []
    stats = {
        "total_teams": len(teams_rows),
        "already_ok": 0,
        "needs_change": 0,
        "invalid_timezone": 0,
        "missing_timezone": 0,
    }

    for t in teams_rows:
        team_id = t.get("team_id")
        team_name = t.get("team_name")
        league = t.get("league")
        raw_tz = t.get("timezone")
        normalized, err = normalize_timezone(raw_tz)

        if raw_tz is None or str(raw_tz).strip() == "":
            stats["missing_timezone"] += 1
            proposals.append(
                {
                    "team_id": str(team_id),
                    "team_name": team_name,
                    "league": league,
                    "old_timezone": None,
                    "new_timezone": TARGET_TZ,
                    "reason": "timezone_ausente",
                }
            )
            continue

        if err is not None:
            stats["invalid_timezone"] += 1
            proposals.append(
                {
                    "team_id": str(team_id),
                    "team_name": team_name,
                    "league": league,
                    "old_timezone": str(raw_tz),
                    "new_timezone": TARGET_TZ,
                    "reason": err,
                }
            )
            continue

        if normalized == TARGET_TZ:
            stats["already_ok"] += 1
            continue

        stats["needs_change"] += 1
        proposals.append(
            {
                "team_id": str(team_id),
                "team_name": team_name,
                "league": league,
                "old_timezone": normalized,
                "new_timezone": TARGET_TZ,
                "reason": "timezone_diferente_de_berlim",
            }
        )

    return proposals, stats


def upsert_proposals(conn, admin_schema: str, proposals: list[dict]) -> tuple[int, int]:
    if not proposals:
        return 0, 0
    table = f'"{admin_schema}"."team_timezone_proposals"'
    inserted = 0
    updated = 0
    now = datetime.now(timezone.utc)
    sql = (
        f"""
        INSERT INTO {table}
          (team_id, team_name, league, old_timezone, new_timezone, reason, approved, applied, created_at, updated_at)
        VALUES
          (%s, %s, %s, %s, %s, %s, false, false, %s, %s)
        ON CONFLICT (team_id, new_timezone)
        DO UPDATE SET
          team_name = EXCLUDED.team_name,
          league = EXCLUDED.league,
          old_timezone = EXCLUDED.old_timezone,
          reason = EXCLUDED.reason,
          updated_at = EXCLUDED.updated_at
        RETURNING (xmax = 0) AS inserted
        """
    )
    with conn.cursor() as cur:
        for p in proposals:
            cur.execute(
                sql,
                (
                    p.get("team_id"),
                    p.get("team_name"),
                    p.get("league"),
                    p.get("old_timezone"),
                    p.get("new_timezone"),
                    p.get("reason"),
                    now,
                    now,
                ),
            )
            (is_inserted,) = cur.fetchone()
            if is_inserted:
                inserted += 1
            else:
                updated += 1
    conn.commit()
    return inserted, updated


def list_pending(conn, admin_schema: str, limit: int) -> list[dict]:
    table = f'"{admin_schema}"."team_timezone_proposals"'
    sql = (
        f"""
        SELECT proposal_id, team_id, team_name, league, old_timezone, new_timezone, reason, approved, applied, created_at, updated_at
        FROM {table}
        WHERE applied = false
        ORDER BY approved DESC, proposal_id ASC
        LIMIT %s
        """
    )
    with conn.cursor() as cur:
        cur.execute(sql, (limit,))
        rows = cur.fetchall()
    out = []
    for r in rows:
        out.append(
            {
                "proposal_id": r[0],
                "team_id": r[1],
                "team_name": r[2],
                "league": r[3],
                "old_timezone": r[4],
                "new_timezone": r[5],
                "reason": r[6],
                "approved": r[7],
                "applied": r[8],
                "created_at": r[9].isoformat() if r[9] else None,
                "updated_at": r[10].isoformat() if r[10] else None,
            }
        )
    return out


def approve(conn, admin_schema: str, proposal_ids: list[int] | None, approve_all: bool, approved_by: str) -> int:
    table = f'"{admin_schema}"."team_timezone_proposals"'
    now = datetime.now(timezone.utc)
    with conn.cursor() as cur:
        if approve_all:
            cur.execute(
                f"""
                UPDATE {table}
                SET approved = true, approved_by = %s, approved_at = %s, updated_at = %s
                WHERE applied = false
                """,
                (approved_by, now, now),
            )
            count = cur.rowcount
        else:
            if not proposal_ids:
                return 0
            cur.execute(
                f"""
                UPDATE {table}
                SET approved = true, approved_by = %s, approved_at = %s, updated_at = %s
                WHERE applied = false AND proposal_id = ANY(%s)
                """,
                (approved_by, now, now, proposal_ids),
            )
            count = cur.rowcount
    conn.commit()
    return count


def apply_approved(conn, admin_schema: str, teams: TeamsTable, logger: logging.Logger) -> dict:
    proposals = f'"{admin_schema}"."team_timezone_proposals"'
    audit = f'"{admin_schema}"."team_timezone_audit"'
    teams_full = f'"{teams.schema}"."{teams.table}"'
    now = datetime.now(timezone.utc)

    summary = {
        "applied": 0,
        "skipped_not_found": 0,
        "skipped_invalid": 0,
        "errors": 0,
    }

    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT proposal_id, team_id, team_name, league, old_timezone, new_timezone, reason, approved_by, approved_at
            FROM {proposals}
            WHERE approved = true AND applied = false
            ORDER BY proposal_id ASC
            """
        )
        rows = cur.fetchall()

        for r in rows:
            proposal_id, team_id, team_name, league, old_tz, new_tz, reason, approved_by, approved_at = r

            try:
                _, err = normalize_timezone(new_tz)
                if err is not None:
                    summary["skipped_invalid"] += 1
                    logger.error("proposal=%s team_id=%s new_timezone inválido", proposal_id, team_id)
                    continue

                cur.execute(
                    f"""
                    UPDATE {teams_full}
                    SET "{teams.tz_col}" = %s
                    WHERE "{teams.id_col}"::text = %s
                    """,
                    (new_tz, team_id),
                )
                if cur.rowcount == 0:
                    summary["skipped_not_found"] += 1
                    logger.warning("proposal=%s team_id=%s não encontrado na tabela de times", proposal_id, team_id)
                    continue

                cur.execute(
                    f"""
                    INSERT INTO {audit}
                      (team_id, team_name, league, old_timezone, new_timezone, reason, approved_by, approved_at, applied_at)
                    VALUES
                      (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (team_id, team_name, league, old_tz, new_tz, reason, approved_by, approved_at, now),
                )

                cur.execute(
                    f"""
                    UPDATE {proposals}
                    SET applied = true, applied_at = %s, updated_at = %s
                    WHERE proposal_id = %s
                    """,
                    (now, now, proposal_id),
                )

                summary["applied"] += 1
                logger.info(
                    "aplicado proposal=%s team_id=%s old=%s new=%s reason=%s",
                    proposal_id,
                    team_id,
                    old_tz,
                    new_tz,
                    reason,
                )
            except Exception:
                summary["errors"] += 1
                logger.exception("erro ao aplicar proposal=%s team_id=%s", proposal_id, team_id)

    conn.commit()
    return summary


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "INFO"))

    p.add_argument("--pg-host", default=os.getenv("PG_HOST", "localhost"))
    p.add_argument("--pg-port", type=int, default=int(os.getenv("PG_PORT", "5432")))
    p.add_argument("--pg-db", default=os.getenv("PG_DB", "Fornicador"))
    p.add_argument("--pg-user", default=os.getenv("PG_USER", "postgres"))
    p.add_argument("--pg-pass", default=os.getenv("PG_PASS"))

    p.add_argument("--admin-schema", default=os.getenv("TZ_ADMIN_SCHEMA", "public"))

    p.add_argument("--teams-schema", default=os.getenv("TEAMS_SCHEMA", "public"))
    p.add_argument("--teams-table", default=os.getenv("TEAMS_TABLE", "teams"))
    p.add_argument("--teams-id-col", default=os.getenv("TEAMS_ID_COL", "id"))
    p.add_argument("--teams-name-col", default=os.getenv("TEAMS_NAME_COL", "name"))
    p.add_argument("--teams-tz-col", default=os.getenv("TEAMS_TZ_COL", "timezone"))
    p.add_argument("--teams-league-col", default=os.getenv("TEAMS_LEAGUE_COL"))
    p.add_argument("--league", default=os.getenv("LEAGUE"))

    sub = p.add_subparsers(dest="cmd", required=True)

    s_plan = sub.add_parser("plan")
    s_plan.add_argument("--limit", type=int, default=100000)

    s_list = sub.add_parser("list")
    s_list.add_argument("--limit", type=int, default=100)

    s_approve = sub.add_parser("approve")
    s_approve.add_argument("--all", action="store_true")
    s_approve.add_argument("--proposal-ids", default="")
    s_approve.add_argument("--approved-by", default=os.getenv("APPROVED_BY", os.getenv("USERNAME", "admin")))

    s_apply = sub.add_parser("apply")

    args = p.parse_args()
    logger = setup_logging(args.log_level)

    if not args.pg_pass:
        print("Falta PG_PASS (env) ou --pg-pass", file=sys.stderr)
        return 2

    cfg = PgConfig(
        host=args.pg_host,
        port=args.pg_port,
        dbname=args.pg_db,
        user=args.pg_user,
        password=args.pg_pass,
    )
    teams = TeamsTable(
        schema=args.teams_schema,
        table=args.teams_table,
        id_col=args.teams_id_col,
        name_col=args.teams_name_col,
        tz_col=args.teams_tz_col,
        league_col=args.teams_league_col,
    )

    conn = connect_pg(cfg)
    try:
        ensure_admin_tables(conn, args.admin_schema)

        if args.cmd == "plan":
            rows = fetch_teams(conn, teams, args.league)
            if args.limit and len(rows) > args.limit:
                rows = rows[: args.limit]
            proposals, stats = compute_proposals(rows)
            inserted, updated = upsert_proposals(conn, args.admin_schema, proposals)
            print(
                json.dumps(
                    {
                        "target_timezone": TARGET_TZ,
                        "teams_table": f"{teams.schema}.{teams.table}",
                        "league_filter": args.league,
                        "stats": stats,
                        "proposals": {
                            "count": len(proposals),
                            "db_inserted": inserted,
                            "db_updated": updated,
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        if args.cmd == "list":
            pending = list_pending(conn, args.admin_schema, args.limit)
            print(json.dumps({"pending": pending, "count": len(pending)}, ensure_ascii=False, indent=2))
            return 0

        if args.cmd == "approve":
            ids: list[int] | None
            if args.all:
                ids = None
            else:
                text = str(args.proposal_ids).strip()
                if not text:
                    print("Use --all ou --proposal-ids 1,2,3", file=sys.stderr)
                    return 3
                ids = [int(x.strip()) for x in text.split(",") if x.strip()]
            count = approve(conn, args.admin_schema, ids, args.all, args.approved_by)
            print(json.dumps({"approved": count, "approved_by": args.approved_by}, ensure_ascii=False, indent=2))
            return 0

        if args.cmd == "apply":
            summary = apply_approved(conn, args.admin_schema, teams, logger)
            print(json.dumps({"applied_summary": summary}, ensure_ascii=False, indent=2))
            return 0

        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())

