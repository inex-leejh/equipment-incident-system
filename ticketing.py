#!/usr/bin/env python3
"""Equipment incident ticketing prototype service."""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

DB_PATH = Path("tickets.db")

VALID_STATUSES = {
    "NEW",
    "TRIAGE_ASSIGNED",
    "IN_PROGRESS",
    "ON_HOLD",
    "RESOLVED",
    "CLOSED",
    "REOPENED",
}
VALID_PRIORITIES = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
VALID_CAUSES = {"NETWORK", "POWER", "OS", "SOFTWARE", "DEVICE_FAILURE", "OTHER"}
VALID_HOLD_REASONS = {"PARTS_WAIT", "CUSTOMER_WAIT", "SITE_WAIT", None}

ALLOWED_TRANSITIONS = {
    "NEW": {"TRIAGE_ASSIGNED", "IN_PROGRESS"},
    "TRIAGE_ASSIGNED": {"IN_PROGRESS", "ON_HOLD", "CLOSED"},
    "IN_PROGRESS": {"ON_HOLD", "RESOLVED", "CLOSED"},
    "ON_HOLD": {"IN_PROGRESS", "RESOLVED", "CLOSED"},
    "RESOLVED": {"CLOSED", "REOPENED"},
    "CLOSED": {"REOPENED"},
    "REOPENED": {"TRIAGE_ASSIGNED", "IN_PROGRESS", "ON_HOLD", "RESOLVED"},
}

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_no TEXT UNIQUE NOT NULL,
    occurred_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    completed_at TEXT,
    site TEXT NOT NULL,
    equipment_category TEXT NOT NULL,
    equipment_id TEXT NOT NULL,
    symptom_summary TEXT NOT NULL,
    symptom_detail TEXT NOT NULL,
    cause_category TEXT,
    status TEXT NOT NULL,
    priority TEXT NOT NULL,
    assignee TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ticket_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL,
    action_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    work_detail TEXT NOT NULL,
    result TEXT,
    next_action TEXT,
    from_status TEXT,
    to_status TEXT,
    hold_reason TEXT,
    cause_category TEXT,
    FOREIGN KEY(ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL,
    filename TEXT NOT NULL,
    file_type TEXT,
    url TEXT NOT NULL,
    uploaded_by TEXT NOT NULL,
    uploaded_at TEXT NOT NULL,
    FOREIGN KEY(ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS ticket_tags (
    ticket_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY(ticket_id, tag_id),
    FOREIGN KEY(ticket_id) REFERENCES tickets(id) ON DELETE CASCADE,
    FOREIGN KEY(tag_id) REFERENCES tags(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL,
    event_at TEXT NOT NULL,
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL,
    field_name TEXT,
    old_value TEXT,
    new_value TEXT,
    note TEXT,
    FOREIGN KEY(ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
);
"""


def now_iso() -> str:
    return datetime.utcnow().replace(microsecond=0).isoformat()


def validate_iso(dt: str, field_name: str) -> str:
    try:
        parsed = datetime.fromisoformat(dt)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be ISO datetime") from exc
    return parsed.replace(microsecond=0).isoformat()


def connect_db(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path = DB_PATH) -> None:
    with connect_db(db_path) as conn:
        conn.executescript(SCHEMA_SQL)


def generate_ticket_no(conn: sqlite3.Connection) -> str:
    date_part = datetime.utcnow().strftime("%Y%m%d")
    prefix = f"INC-{date_part}-"
    row = conn.execute(
        "SELECT ticket_no FROM tickets WHERE ticket_no LIKE ? ORDER BY ticket_no DESC LIMIT 1",
        (f"{prefix}%",),
    ).fetchone()
    if not row:
        return f"{prefix}0001"
    last_seq = int(row["ticket_no"].split("-")[-1])
    return f"{prefix}{last_seq + 1:04d}"


def ensure_ticket(conn: sqlite3.Connection, ticket_no: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM tickets WHERE ticket_no = ?", (ticket_no,)).fetchone()
    if not row:
        raise KeyError(f"ticket not found: {ticket_no}")
    return row


def upsert_tags(conn: sqlite3.Connection, ticket_id: int, tags: list[str]) -> None:
    conn.execute("DELETE FROM ticket_tags WHERE ticket_id = ?", (ticket_id,))
    for tag in tags:
        clean = tag.strip()
        if not clean:
            continue
        conn.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (clean,))
        tag_id = conn.execute("SELECT id FROM tags WHERE name = ?", (clean,)).fetchone()["id"]
        conn.execute(
            "INSERT OR IGNORE INTO ticket_tags(ticket_id, tag_id) VALUES (?, ?)",
            (ticket_id, tag_id),
        )


def get_ticket_payload(conn: sqlite3.Connection, ticket_no: str) -> dict[str, Any]:
    ticket = ensure_ticket(conn, ticket_no)
    actions = conn.execute(
        """
        SELECT action_at, actor, work_detail, result, next_action, from_status, to_status,
               hold_reason, cause_category
        FROM ticket_actions
        WHERE ticket_id = ?
        ORDER BY id ASC
        """,
        (ticket["id"],),
    ).fetchall()
    attachments = conn.execute(
        "SELECT filename, file_type, url, uploaded_by, uploaded_at FROM attachments WHERE ticket_id = ? ORDER BY id ASC",
        (ticket["id"],),
    ).fetchall()
    tags = conn.execute(
        """
        SELECT t.name
        FROM tags t
        JOIN ticket_tags tt ON tt.tag_id = t.id
        WHERE tt.ticket_id = ?
        ORDER BY t.name
        """,
        (ticket["id"],),
    ).fetchall()

    return {
        "ticket_no": ticket["ticket_no"],
        "occurred_at": ticket["occurred_at"],
        "received_at": ticket["received_at"],
        "completed_at": ticket["completed_at"],
        "site": ticket["site"],
        "equipment_category": ticket["equipment_category"],
        "equipment_id": ticket["equipment_id"],
        "symptom_summary": ticket["symptom_summary"],
        "symptom_detail": ticket["symptom_detail"],
        "cause_category": ticket["cause_category"],
        "status": ticket["status"],
        "priority": ticket["priority"],
        "assignee": ticket["assignee"],
        "created_by": ticket["created_by"],
        "created_at": ticket["created_at"],
        "updated_at": ticket["updated_at"],
        "actions": [dict(a) for a in actions],
        "attachments": [dict(a) for a in attachments],
        "tags": [r["name"] for r in tags],
    }


def create_ticket(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    required = [
        "occurred_at",
        "site",
        "equipment_category",
        "equipment_id",
        "symptom_summary",
        "symptom_detail",
    ]
    missing = [f for f in required if not payload.get(f)]
    if missing:
        raise ValueError(f"missing fields: {', '.join(missing)}")

    occurred_at = validate_iso(payload["occurred_at"], "occurred_at")
    received_at = validate_iso(payload.get("received_at", now_iso()), "received_at")
    created_at = now_iso()

    priority = payload.get("priority", "MEDIUM")
    if priority not in VALID_PRIORITIES:
        raise ValueError("invalid priority")

    cause_category = payload.get("cause_category")
    if cause_category and cause_category not in VALID_CAUSES:
        raise ValueError("invalid cause_category")

    ticket_no = generate_ticket_no(conn)
    conn.execute(
        """
        INSERT INTO tickets(
            ticket_no, occurred_at, received_at, completed_at, site, equipment_category,
            equipment_id, symptom_summary, symptom_detail, cause_category,
            status, priority, assignee, created_by, created_at, updated_at
        ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, 'NEW', ?, ?, ?, ?, ?)
        """,
        (
            ticket_no,
            occurred_at,
            received_at,
            payload["site"],
            payload["equipment_category"],
            payload["equipment_id"],
            payload["symptom_summary"],
            payload["symptom_detail"],
            cause_category,
            priority,
            payload.get("assignee"),
            payload.get("created_by", "system"),
            created_at,
            created_at,
        ),
    )
    ticket_id = conn.execute("SELECT id FROM tickets WHERE ticket_no = ?", (ticket_no,)).fetchone()["id"]

    tags = payload.get("tags", [])
    if isinstance(tags, list):
        upsert_tags(conn, ticket_id, [str(t) for t in tags])

    conn.execute(
        """
        INSERT INTO audit_logs(ticket_id, event_at, actor, event_type, field_name, old_value, new_value, note)
        VALUES (?, ?, ?, 'CREATE', NULL, NULL, NULL, 'ticket created')
        """,
        (ticket_id, created_at, payload.get("created_by", "system")),
    )
    return get_ticket_payload(conn, ticket_no)


def transition_status(old_status: str, new_status: str) -> None:
    if new_status not in VALID_STATUSES:
        raise ValueError("invalid status")
    if new_status not in ALLOWED_TRANSITIONS.get(old_status, set()):
        raise ValueError(f"status transition not allowed: {old_status} -> {new_status}")


def triage_assign(conn: sqlite3.Connection, ticket_no: str, payload: dict[str, Any]) -> dict[str, Any]:
    ticket = ensure_ticket(conn, ticket_no)
    updates = {
        "equipment_category": payload.get("equipment_category", ticket["equipment_category"]),
        "priority": payload.get("priority", ticket["priority"]),
        "assignee": payload.get("assignee", ticket["assignee"]),
    }
    if updates["priority"] not in VALID_PRIORITIES:
        raise ValueError("invalid priority")

    old_status = ticket["status"]
    if old_status != "TRIAGE_ASSIGNED":
        transition_status(old_status, "TRIAGE_ASSIGNED")
    now = now_iso()

    conn.execute(
        """
        UPDATE tickets
        SET equipment_category = ?, priority = ?, assignee = ?, status = 'TRIAGE_ASSIGNED', updated_at = ?
        WHERE id = ?
        """,
        (updates["equipment_category"], updates["priority"], updates["assignee"], now, ticket["id"]),
    )

    conn.execute(
        """
        INSERT INTO ticket_actions(ticket_id, action_at, actor, work_detail, result, next_action, from_status, to_status, hold_reason, cause_category)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'TRIAGE_ASSIGNED', NULL, NULL)
        """,
        (
            ticket["id"],
            now,
            payload.get("actor", "system"),
            "분류/할당 처리",
            f"담당자={updates['assignee']}, 우선순위={updates['priority']}",
            payload.get("next_action"),
            old_status,
        ),
    )
    return get_ticket_payload(conn, ticket_no)


def add_action(conn: sqlite3.Connection, ticket_no: str, payload: dict[str, Any]) -> dict[str, Any]:
    ticket = ensure_ticket(conn, ticket_no)
    if not payload.get("actor") or not payload.get("work_detail"):
        raise ValueError("actor and work_detail are required")

    cause_category = payload.get("cause_category")
    if cause_category and cause_category not in VALID_CAUSES:
        raise ValueError("invalid cause_category")

    new_status = payload.get("new_status")
    hold_reason = payload.get("hold_reason")
    if hold_reason not in VALID_HOLD_REASONS:
        raise ValueError("invalid hold_reason")

    old_status = ticket["status"]
    to_status = old_status
    completed_at = ticket["completed_at"]

    if new_status:
        transition_status(old_status, new_status)
        to_status = new_status
        if to_status in {"RESOLVED", "CLOSED"}:
            completed_at = now_iso()

    action_at = validate_iso(payload.get("action_at", now_iso()), "action_at")
    conn.execute(
        """
        INSERT INTO ticket_actions(ticket_id, action_at, actor, work_detail, result, next_action, from_status, to_status, hold_reason, cause_category)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ticket["id"],
            action_at,
            payload["actor"],
            payload["work_detail"],
            payload.get("result"),
            payload.get("next_action"),
            old_status,
            to_status,
            hold_reason,
            cause_category,
        ),
    )

    conn.execute(
        """
        UPDATE tickets
        SET status = ?, cause_category = COALESCE(?, cause_category), completed_at = ?, updated_at = ?
        WHERE id = ?
        """,
        (to_status, cause_category, completed_at, now_iso(), ticket["id"]),
    )

    if new_status and new_status != old_status:
        conn.execute(
            """
            INSERT INTO audit_logs(ticket_id, event_at, actor, event_type, field_name, old_value, new_value, note)
            VALUES (?, ?, ?, 'STATUS_CHANGE', 'status', ?, ?, ?)
            """,
            (
                ticket["id"],
                now_iso(),
                payload["actor"],
                old_status,
                new_status,
                payload.get("work_detail"),
            ),
        )
    return get_ticket_payload(conn, ticket_no)


def add_attachment(conn: sqlite3.Connection, ticket_no: str, payload: dict[str, Any]) -> dict[str, Any]:
    ticket = ensure_ticket(conn, ticket_no)
    required = ["filename", "url", "uploaded_by"]
    missing = [f for f in required if not payload.get(f)]
    if missing:
        raise ValueError(f"missing fields: {', '.join(missing)}")

    conn.execute(
        """
        INSERT INTO attachments(ticket_id, filename, file_type, url, uploaded_by, uploaded_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            ticket["id"],
            payload["filename"],
            payload.get("file_type"),
            payload["url"],
            payload["uploaded_by"],
            now_iso(),
        ),
    )
    return get_ticket_payload(conn, ticket_no)


def list_tickets(conn: sqlite3.Connection, query: dict[str, list[str]]) -> list[dict[str, Any]]:
    base = "SELECT DISTINCT tk.ticket_no FROM tickets tk"
    joins = []
    wheres = []
    params: list[Any] = []

    if query.get("tag"):
        joins.append("JOIN ticket_tags tt ON tt.ticket_id = tk.id")
        joins.append("JOIN tags tg ON tg.id = tt.tag_id")
        wheres.append("tg.name = ?")
        params.append(query["tag"][0])
    if query.get("status"):
        wheres.append("tk.status = ?")
        params.append(query["status"][0])
    if query.get("site"):
        wheres.append("tk.site = ?")
        params.append(query["site"][0])
    if query.get("assignee"):
        wheres.append("tk.assignee = ?")
        params.append(query["assignee"][0])

    sql = " ".join([base] + joins)
    if wheres:
        sql += " WHERE " + " AND ".join(wheres)
    sql += " ORDER BY tk.id DESC"

    rows = conn.execute(sql, params).fetchall()
    return [get_ticket_payload(conn, row["ticket_no"]) for row in rows]


class TicketHandler(BaseHTTPRequestHandler):
    db_path: Path = DB_PATH

    def _read_json(self) -> dict[str, Any]:
        content_length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(content_length) if content_length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError("invalid JSON body") from exc

    def _send(self, code: int, payload: dict[str, Any] | list[Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_error(self, exc: Exception) -> None:
        if isinstance(exc, KeyError):
            self._send(404, {"error": str(exc)})
            return
        if isinstance(exc, ValueError):
            self._send(400, {"error": str(exc)})
            return
        self._send(500, {"error": f"internal error: {exc}"})

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            with connect_db(self.db_path) as conn:
                if parsed.path == "/tickets":
                    query = parse_qs(parsed.query)
                    self._send(200, list_tickets(conn, query))
                    return
                if parsed.path.startswith("/tickets/"):
                    ticket_no = parsed.path.split("/")[2]
                    self._send(200, get_ticket_payload(conn, ticket_no))
                    return
                self._send(404, {"error": "not found"})
        except Exception as exc:
            self._handle_error(exc)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            data = self._read_json()
            with connect_db(self.db_path) as conn:
                if parsed.path == "/tickets":
                    payload = create_ticket(conn, data)
                    conn.commit()
                    self._send(201, payload)
                    return

                if parsed.path.startswith("/tickets/") and parsed.path.endswith("/actions"):
                    ticket_no = parsed.path.split("/")[2]
                    payload = add_action(conn, ticket_no, data)
                    conn.commit()
                    self._send(201, payload)
                    return

                if parsed.path.startswith("/tickets/") and parsed.path.endswith("/attachments"):
                    ticket_no = parsed.path.split("/")[2]
                    payload = add_attachment(conn, ticket_no, data)
                    conn.commit()
                    self._send(201, payload)
                    return

                self._send(404, {"error": "not found"})
        except Exception as exc:
            self._handle_error(exc)

    def do_PATCH(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            data = self._read_json()
            with connect_db(self.db_path) as conn:
                if parsed.path.startswith("/tickets/") and parsed.path.endswith("/triage"):
                    ticket_no = parsed.path.split("/")[2]
                    payload = triage_assign(conn, ticket_no, data)
                    conn.commit()
                    self._send(200, payload)
                    return
                self._send(404, {"error": "not found"})
        except Exception as exc:
            self._handle_error(exc)


def run_server(host: str, port: int, db_path: Path = DB_PATH) -> None:
    TicketHandler.db_path = db_path
    server = ThreadingHTTPServer((host, port), TicketHandler)
    print(f"Ticketing API listening on http://{host}:{port}")
    server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="Equipment incident ticketing prototype")
    parser.add_argument("--db", default=str(DB_PATH), help="SQLite db path")
    parser.add_argument("--init-db", action="store_true", help="Initialize schema")
    parser.add_argument("--serve", action="store_true", help="Run API server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)

    args = parser.parse_args()
    db_path = Path(args.db)

    if args.init_db:
        init_db(db_path)
        print(f"initialized: {db_path}")

    if args.serve:
        init_db(db_path)
        run_server(args.host, args.port, db_path)


if __name__ == "__main__":
    main()
