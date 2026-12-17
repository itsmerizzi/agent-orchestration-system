import json
import logging
import os

import psycopg
from langchain_core.tools import tool
from psycopg.rows import dict_row

log = logging.getLogger("tools")


def _query(sql: str, params: tuple) -> list[dict]:
    # one short connection per call; simple and fine for a demo
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        return conn.execute(sql, params).fetchall()


def _json(rows) -> str:
    return json.dumps(rows, default=str)


@tool
def get_alert(alert_id: int) -> str:
    """Get one alert by its numeric id: service, severity, summary, status and when it fired."""
    return _json(_query("SELECT * FROM alerts WHERE id = %s", (alert_id,)) or "alert not found")


@tool
def get_service_status(service: str) -> str:
    """Get a service's tier (critical or standard), current status, owner and last deploy time."""
    return _json(_query("SELECT * FROM services WHERE name = %s", (service,)) or "service not found")


@tool
def search_logs(service: str, query: str) -> str:
    """Search the most recent log lines of a service whose message contains the query text (empty query returns all)."""
    return _json(
        _query(
            "SELECT ts, level, message FROM logs WHERE service = %s AND message ILIKE %s ORDER BY ts DESC LIMIT 20",
            (service, f"%{query}%"),
        )
    )


def service_tier(service: str) -> str | None:
    """Tier of a service from the database (not an agent tool); None when the service is unknown."""
    rows = _query("SELECT tier FROM services WHERE name = %s", (service,))
    return rows[0]["tier"] if rows else None


TOOLS = {t.name: t for t in (get_alert, get_service_status, search_logs)}
