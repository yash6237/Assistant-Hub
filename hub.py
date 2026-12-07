"""
Assistant Hub - Phase 1 foundation.

- Accepts commands (from voice listener, mobile bot, or browser).
- Keeps them in a pending queue until explicitly approved.
- Executes approved commands via `opencode run`.
- Logs status, duration, result, and estimated usage in SQLite.
- Serves a small live dashboard on http://127.0.0.1:8765

Phase 2 will add a Telegram bot and an always-on microphone listener.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import uvicorn

BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "hub.sqlite3"
WORKDIR = Path(r"C:\Users\Yash")
PORT = 8765
# The OpenCode default (google/gemini-4-neon) has zero free-tier quota here.
# Use the zero-cost built-in model unless the caller specifies another one.
DEFAULT_MODEL = "opencode/big-pickle"

app = FastAPI(title="Assistant Hub", version="0.1.0")


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'manual',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                duration_ms INTEGER,
                result TEXT,
                error TEXT,
                model TEXT
            )
            """
        )


init_db()


class CommandIn(BaseModel):
    text: str
    source: str = "manual"
    model: str | None = None


class DecisionIn(BaseModel):
    id: int
    approve: bool


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def run_command(cmd_id: int, text: str, model: str | None) -> None:
    model = model or DEFAULT_MODEL
    started = time.time()
    with db() as conn:
        conn.execute(
            "UPDATE commands SET status='running', started_at=?, model=? WHERE id=?",
            (now(), model, cmd_id),
        )

    args = ["opencode", "run", "--format", "json", "--auto"]
    if model:
        args += ["--model", model]
    args += [text]

    try:
        # On Windows `opencode` is a .CMD shim; go through cmd.exe via shell=True.
        proc = subprocess.run(
            subprocess.list2cmdline(args),
            shell=True,
            cwd=str(WORKDIR),
            capture_output=True,
            text=True,
            timeout=300,
        )
        duration = int((time.time() - started) * 1000)
        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        result = stdout[-4000:] if stdout else ""
        error = stderr[-2000:] if proc.returncode != 0 else (stderr[-500:] if stderr else None)
        status = "done" if proc.returncode == 0 else "failed"
        with db() as conn:
            conn.execute(
                """UPDATE commands
                   SET status=?, finished_at=?, duration_ms=?, result=?, error=?
                   WHERE id=?""",
                (status, now(), duration, result, error, cmd_id),
            )
    except subprocess.TimeoutExpired:
        with db() as conn:
            conn.execute(
                """UPDATE commands SET status='failed', finished_at=?, duration_ms=?, error=?
                   WHERE id=?""",
                (now(), 300000, "timeout after 300s", cmd_id),
            )
    except Exception as exc:  # noqa: BLE001
        with db() as conn:
            conn.execute(
                """UPDATE commands SET status='failed', finished_at=?, error=?
                   WHERE id=?""",
                (now(), repr(exc), cmd_id),
            )


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return DASHBOARD_HTML


@app.get("/api/status")
def status() -> dict:
    return {
        "service": "assistant-hub",
        "version": "0.1.0",
        "time": now(),
        "workdir": str(WORKDIR),
        "phase": "1 - local queue + execution + logging",
    }


@app.post("/api/command")
def add_command(payload: CommandIn) -> dict:
    text = payload.text.strip()
    if not text:
        raise HTTPException(400, "empty command")
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO commands (text, source, created_at, model) VALUES (?,?,?,?)",
            (text, payload.source, now(), payload.model),
        )
        cmd_id = cur.lastrowid
    return {"id": cmd_id, "status": "pending", "text": text}


@app.get("/api/pending")
def pending() -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT id, text, source, created_at, model FROM commands WHERE status='pending' ORDER BY id"
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/decision")
def decide(payload: DecisionIn) -> dict:
    with db() as conn:
        row = conn.execute("SELECT id, text, model, status FROM commands WHERE id=?", (payload.id,)).fetchone()
    if not row:
        raise HTTPException(404, "command not found")
    if row["status"] != "pending":
        raise HTTPException(400, "command already decided")
    if not payload.approve:
        with db() as conn:
            conn.execute(
                "UPDATE commands SET status='rejected', finished_at=? WHERE id=?",
                (now(), payload.id),
            )
        return {"id": payload.id, "status": "rejected"}
    threading.Thread(
        target=run_command,
        args=(row["id"], row["text"], row["model"]),
        daemon=True,
    ).start()
    return {"id": payload.id, "status": "running"}


@app.get("/api/history")
def history(limit: int = 30) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            """SELECT id, text, source, status, created_at, finished_at, duration_ms, model
               FROM commands ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/usage")
def usage() -> dict:
    with db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM commands").fetchone()[0]
        by_status = {
            r["status"]: r["n"]
            for r in conn.execute("SELECT status, COUNT(*) n FROM commands GROUP BY status")
        }
        total_ms = conn.execute("SELECT COALESCE(SUM(duration_ms),0) FROM commands").fetchone()[0]
        by_source = {
            r["source"]: r["n"]
            for r in conn.execute("SELECT source, COUNT(*) n FROM commands GROUP BY source")
        }
    return {
        "total_commands": total,
        "by_status": by_status,
        "total_runtime_seconds": round(total_ms / 1000, 1),
        "by_source": by_source,
        "note": "Cost estimate needs provider token usage; Phase 2 will parse it.",
    }


DASHBOARD_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Assistant Hub</title>
<style>
body{font-family:system-ui;margin:20px;background:#0f1117;color:#e8e8e8}
h1{font-size:22px} .card{background:#1a1d27;border-radius:10px;padding:14px;margin:12px 0}
button{padding:8px 14px;margin-right:6px;border:0;border-radius:6px;cursor:pointer}
.yes{background:#2e7d32;color:white}.no{background:#b71c1c;color:white}
code{background:#252938;padding:2px 5px;border-radius:4px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:6px;border-bottom:1px solid #2a2e3a}
input{width:70%;padding:8px;border-radius:6px;border:1px solid #333}
</style></head><body>
<h1>Assistant Hub <small id="clock"></small></h1>
<div class="card">
  <b>New command</b><br><br>
  <input id="cmd" placeholder="Type a command...">
  <button class="yes" onclick="send()">Queue</button>
</div>
<div class="card"><b>Pending approval</b><div id="pending"></div></div>
<div class="card"><b>Usage</b><pre id="usage"></pre></div>
<div class="card"><b>History</b><table id="history"></table></div>
<script>
async function j(u,o){const r=await fetch(u,o);return r.json()}
async function refresh(){
  document.getElementById('clock').textContent=new Date().toLocaleTimeString();
  const p=await j('/api/pending');
  document.getElementById('pending').innerHTML=p.length?p.map(x=>
    `<div style="margin:8px 0"><code>#${x.id} [${x.source}] ${x.text}</code><br>
     <button class="yes" onclick="decide(${x.id},true)">Approve</button>
     <button class="no" onclick="decide(${x.id},false)">Reject</button></div>`).join(''):'Nothing pending';
  document.getElementById('usage').textContent=JSON.stringify(await j('/api/usage'),null,2);
  const h=await j('/api/history?limit=15');
  document.getElementById('history').innerHTML=
    '<tr><th>ID</th><th>Status</th><th>Command</th><th>Time</th></tr>'+
    h.map(x=>`<tr><td>${x.id}</td><td>${x.status}</td><td>${x.text.slice(0,60)}</td><td>${x.created_at}</td></tr>`).join('');
}
async function send(){const t=document.getElementById('cmd').value.trim();if(!t)return;
  await j('/api/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:t,source:'dashboard'})});
  document.getElementById('cmd').value='';refresh()}
async function decide(id,ok){await j('/api/decision',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,approve:ok})});refresh()}
refresh();setInterval(refresh,3000);
</script></body></html>"""


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT)
