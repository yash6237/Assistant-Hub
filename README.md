# Assistant Hub

Phase 1 of the "bolo aur sab ho jaye" automation system.

## Running

```powershell
python C:\Users\Yash\assistant-hub\hub.py
```

Open <http://127.0.0.1:8765> on the PC. Binds to localhost only for now.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Live dashboard (queue, approve/reject, usage, history) |
| GET | `/api/status` | Service info |
| POST | `/api/command` | `{"text": "...", "source": "voice|telegram|dashboard", "model": null}` → pending id |
| GET | `/api/pending` | Commands waiting for approval |
| POST | `/api/decision` | `{"id": 1, "approve": true}` → starts `opencode run` in a thread |
| GET | `/api/history?limit=30` | Recent commands with status and duration |
| GET | `/api/usage` | Counts, total runtime, sources |

Execution uses:

```powershell
opencode run --format json --auto [--model <id>] "<approved text>"
```

Working directory: `C:\Users\Yash`. Everything is logged in `hub.sqlite3`.

## Safety

- Nothing runs until `/api/decision` approves it (or the dashboard button is clicked).
- Commands are passed as argv, never through a shell string.
- Only localhost is exposed in Phase 1.

## Phase 2 (next)

- Telegram bot: voice messages → Groq Whisper STT → `/api/command`, replies + `/status`.
- Always-on PC mic: wake word → STT → queue; confirmation by voice or phone.
- Cost/usage refinement: parse provider token usage where available.
- App launching, file/script automation, and media edits through the same queue.

## Known limits

- Ticket booking sites usually need login, CAPTCHA, and payment confirmation.
  The agent can search/fill/prepare, but final payment must stay manual.
- `opencode run` starts a fresh session per approved command unless a session id
  is supplied; a future version can keep context with `--session`.
