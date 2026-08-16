"""Shared Orca MCP tool implementations. Used by stdio and HTTP servers."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "orca-bridge"
SERVER_VERSION = "0.3.5"
ORCA = os.environ.get("ORCA_CLI_COMMAND") or "orca"
READ_DEFAULT_LIMIT = 200
READ_MAX_LIMIT = 2000
INBOX_DEFAULT_LIMIT = 20
INBOX_DIR = Path.home() / ".config" / "orca-bridge"
INBOX_PATH = INBOX_DIR / "inbox.jsonl"
CONCLUSION_PATH = INBOX_DIR / "last-conclusion.json"
INBOX_DEDUP_SEC = 45
# Orca waits 500ms after a bracketed paste before CR so Grok does not treat
# Enter as a newline still inside the paste (agent-prompt-injection.js).
SUBMIT_DELAY_SEC = 0.5
SUBMIT_RETRY_SEC = 0.35

TOOLS: list[dict[str, Any]] = [
    {
        "name": "orca_ps",
        "description": (
            "Orca pane status from `orca worktree ps`. This is the done/working/"
            "interrupted signal for every agent type (Grok, Codex, …). Not a "
            "per-agent hook. Optional query/state so you can fetch one project "
            "instead of every pane. You decide when to call again."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "Optional. Case-insensitive match on displayName, repo, "
                        "path, worktreeId, prompt, taskTitle, lastAssistantMessage."
                    ),
                },
                "state": {
                    "type": "string",
                    "description": "Optional. Only panes in this Orca state, e.g. working or done.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "orca_terminals",
        "description": "List live terminals for a worktree. Re-list before send; handles go stale.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "worktree": {
                    "type": "string",
                    "description": "Worktree selector, e.g. id:<repoId>::<path> or name:<displayName>",
                }
            },
            "required": ["worktree"],
            "additionalProperties": False,
        },
    },
    {
        "name": "orca_read",
        "description": (
            "Read a Grok/Codex TUI pane via orca terminal read (screen buffer, not a full "
            "transcript). Pass cursor=nextCursor to page. Response keeps truncated, limited, "
            "oldestCursor, nextCursor, latestCursor, returnedLineCount."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "terminal": {"type": "string", "description": "Runtime terminal handle"},
                "cursor": {
                    "type": "string",
                    "description": "nextCursor from a previous orca_read. Omit for the oldest retained page.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": READ_MAX_LIMIT,
                    "description": f"Rows to return. Default {READ_DEFAULT_LIMIT}.",
                },
            },
            "required": ["terminal"],
            "additionalProperties": False,
        },
    },
    {
        "name": "orca_send",
        "description": (
            "Paste text into a live Orca agent pane, then submit it. Paste and Enter are "
            "separate so Grok does not treat CR as a newline inside bracketed paste. "
            "Confirm with the user first."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "terminal": {"type": "string"},
                "text": {"type": "string"},
                "interrupt": {"type": "boolean"},
            },
            "required": ["terminal", "text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "orca_worker_read",
        "description": (
            "Read one supervised orchestration Dispatch (orca orchestration worker-read). "
            "source=auto uses a hook-reported transcript only when Orca can prove that "
            "worker session. Manual Grok/Codex windows have no dispatch id — use orca_read."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dispatch": {
                    "type": "string",
                    "description": "Dispatch id from worker-start / dispatch / worker-list, e.g. ctx_…",
                },
                "source": {
                    "type": "string",
                    "enum": ["auto", "transcript", "terminal"],
                    "description": "Default auto. transcript fails closed if this is not a proven worker session.",
                },
                "cursor": {
                    "type": "string",
                    "description": "Opaque cursor from a previous orca_worker_read. Drop it if source_changed.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": READ_MAX_LIMIT,
                    "description": f"Rows to return. Default {READ_DEFAULT_LIMIT}.",
                },
            },
            "required": ["dispatch"],
            "additionalProperties": False,
        },
    },
    {
        "name": "orca_inbox",
        "description": (
            "Optional leftover pull file (~/.config/orca-bridge/inbox.jsonl). "
            "Done/working status is orca_ps, not this file. Pass mark=<id> to mark read."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "unread_only": {
                    "type": "boolean",
                    "description": "Default true. Set false to include already-read items.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 200,
                    "description": "Newest N items after the unread filter. Default 20.",
                },
                "mark": {
                    "type": "string",
                    "description": "Item id to mark read. Then returns remaining unread.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "orca_gate_list",
        "description": (
            "List Orca decision gates. Optional run inspects that Run without binding. "
            "If no Run is bound, returns an empty list plus a note — not run_required."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "description": "Optional status filter, e.g. pending"},
                "run": {
                    "type": "string",
                    "description": "Optional run id. Inspects that Run without binding this terminal.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "orca_gate_resolve",
        "description": "Resolve a pending decision gate. Confirm with the user first.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "resolution": {"type": "string"},
            },
            "required": ["id", "resolution"],
            "additionalProperties": False,
        },
    },
]


def ok(id_: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def err(id_: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def text_result(text: str, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def run_orca(args: list[str], timeout: int = 30) -> tuple[int, str]:
    exe = shutil.which(ORCA)
    if exe is None:
        return 127, f"orca executable not found: {ORCA}"
    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s: {ORCA} {' '.join(args)}"
    out = (proc.stdout or "").strip()
    err_text = (proc.stderr or "").strip()
    if proc.returncode != 0:
        return proc.returncode, err_text or out or f"exit {proc.returncode}"
    return 0, out


def _need(args: dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing required argument: {key}")
    return value.strip()


def _optional_str(args: dict[str, Any], key: str) -> str | None:
    value = args.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _limit(args: dict[str, Any]) -> int:
    value = args.get("limit")
    if isinstance(value, bool) or not isinstance(value, int):
        return READ_DEFAULT_LIMIT
    return max(1, min(value, READ_MAX_LIMIT))


def _parse_orca(text: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _read_result(terminal: str, limit: int = 80) -> dict[str, Any] | None:
    code, text = run_orca(
        ["terminal", "read", "--terminal", terminal, "--limit", str(limit), "--json"]
    )
    if code != 0:
        return None
    payload = _parse_orca(text)
    if not payload or payload.get("ok") is not True:
        return None
    result = payload.get("result")
    return result if isinstance(result, dict) else None


def _composer_draft(result: dict[str, Any] | None) -> str:
    if not result:
        return ""
    terminal = result.get("terminal")
    tail = terminal.get("tail") if isinstance(terminal, dict) else None
    if not isinstance(tail, list):
        return ""
    for line in reversed(tail[-30:]):
        if not isinstance(line, str) or "❯" not in line:
            continue
        after = line.split("❯", 1)[1]
        if "│" in after:
            after = after.split("│", 1)[0]
        return after.strip()
    return ""


def _draft_still_ours(draft: str, text: str) -> bool:
    if not draft:
        return False
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if not first:
        return False
    return draft.startswith(first[:80]) or first[:80] in draft


def _blob(*parts: Any) -> str:
    bits: list[str] = []
    for part in parts:
        if part is None:
            continue
        bits.append(str(part))
    return " ".join(bits).lower()


def _pane_row(worktree: dict[str, Any], agent: dict[str, Any] | None) -> dict[str, Any]:
    row = {
        "displayName": worktree.get("displayName"),
        "repo": worktree.get("repo"),
        "path": worktree.get("path"),
        "worktreeId": worktree.get("worktreeId"),
        "workspaceStatus": worktree.get("workspaceStatus"),
        "worktreeStatus": worktree.get("status"),
        "unread": worktree.get("unread"),
        "comment": worktree.get("comment") or "",
        "liveTerminalCount": worktree.get("liveTerminalCount"),
        "paneKey": None,
        "agentType": None,
        "state": None,
        "interrupted": False,
        "prompt": None,
        "taskTitle": None,
        "lastAssistantMessage": None,
        "stateStartedAt": None,
        "updatedAt": None,
        "toolName": None,
    }
    if agent:
        row.update(
            {
                "paneKey": agent.get("paneKey"),
                "agentType": agent.get("agentType"),
                "state": agent.get("state"),
                "interrupted": bool(agent.get("interrupted")),
                "prompt": agent.get("prompt"),
                "taskTitle": agent.get("taskTitle"),
                "lastAssistantMessage": agent.get("lastAssistantMessage"),
                "stateStartedAt": agent.get("stateStartedAt"),
                "updatedAt": agent.get("updatedAt"),
                "toolName": agent.get("toolName"),
            }
        )
    return row


def _ps_matches(query: str, worktree: dict[str, Any], agent: dict[str, Any] | None) -> bool:
    if not query:
        return True
    hay = _blob(
        worktree.get("displayName"),
        worktree.get("repo"),
        worktree.get("path"),
        worktree.get("worktreeId"),
        worktree.get("branch"),
        worktree.get("comment"),
    )
    if agent:
        hay = _blob(
            hay,
            agent.get("paneKey"),
            agent.get("agentType"),
            agent.get("prompt"),
            agent.get("taskTitle"),
            agent.get("lastAssistantMessage"),
        )
    return query in hay


def _ps_call(args: dict[str, Any]) -> tuple[int, str]:
    code, text = run_orca(["worktree", "ps", "--json"])
    if code != 0:
        return code, text
    payload = _parse_orca(text)
    if not payload:
        return 1, text
    result = payload.get("result")
    if not isinstance(result, dict):
        return 1, text
    worktrees = result.get("worktrees")
    if not isinstance(worktrees, list):
        return 1, text
    query = (_optional_str(args, "query") or "").lower()
    state = (_optional_str(args, "state") or "").lower()
    panes: list[dict[str, Any]] = []
    for worktree in worktrees:
        if not isinstance(worktree, dict):
            continue
        agents = worktree.get("agents")
        agent_rows = [item for item in agents if isinstance(item, dict)] if isinstance(agents, list) else []
        if not agent_rows:
            if state:
                continue
            if _ps_matches(query, worktree, None):
                panes.append(_pane_row(worktree, None))
            continue
        for agent in agent_rows:
            if state and str(agent.get("state") or "").lower() != state:
                continue
            if not _ps_matches(query, worktree, agent):
                continue
            panes.append(_pane_row(worktree, agent))
    by_state: dict[str, int] = {}
    for pane in panes:
        key = str(pane.get("state") or "none")
        by_state[key] = by_state.get(key, 0) + 1
    body = {
        "source": "orca worktree ps",
        "note": (
            "state/interrupted/lastAssistantMessage come from Orca for every "
            "agent type. Call again when you want a fresh snapshot."
        ),
        "totalWorktrees": result.get("totalCount"),
        "matchedPanes": len(panes),
        "byState": by_state,
        "query": query or None,
        "stateFilter": state or None,
        "panes": panes,
    }
    return 0, json.dumps(body, ensure_ascii=False)


def _inbox_limit(args: dict[str, Any]) -> int:
    value = args.get("limit")
    if isinstance(value, bool) or not isinstance(value, int):
        return INBOX_DEFAULT_LIMIT
    return max(1, min(value, 200))


@contextmanager
def _inbox_lock() -> Iterator[None]:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = INBOX_DIR / "inbox.lock"
    with lock_path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _load_inbox() -> list[dict[str, Any]]:
    if not INBOX_PATH.is_file():
        return []
    items: list[dict[str, Any]] = []
    for raw in INBOX_PATH.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            items.append(item)
    return items


def _save_inbox(items: list[dict[str, Any]]) -> None:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    tmp = INBOX_PATH.with_suffix(".jsonl.tmp")
    body = "".join(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n" for item in items)
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(INBOX_PATH)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = [_text(item) for item in value]
        return "\n".join(part for part in parts if part)
    if isinstance(value, dict):
        for key in ("text", "content", "message", "summary"):
            found = _text(value.get(key))
            if found:
                return found
    return ""


def read_last_conclusion() -> dict[str, Any] | None:
    if not CONCLUSION_PATH.is_file():
        return None
    try:
        payload = json.loads(CONCLUSION_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def write_last_conclusion(
    summary: str,
    *,
    title: str | None = None,
    worktree: str | None = None,
    terminal: str | None = None,
) -> dict[str, Any]:
    item = {
        "ts": _now_iso(),
        "title": (title or "").strip() or "done",
        "worktree": (worktree or "").strip(),
        "terminal": (terminal or "").strip(),
        "summary": summary.strip(),
    }
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONCLUSION_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(item, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(CONCLUSION_PATH)
    return item


def _hook_last_message(payload: dict[str, Any]) -> str:
    for key in (
        "lastAssistantMessage",
        "last_assistant_message",
        "last_message",
        "assistant_message",
    ):
        msg = _text(payload.get(key))
        if msg:
            return msg
    nested = payload.get("payload")
    if isinstance(nested, dict):
        for key in ("lastAssistantMessage", "last_assistant_message"):
            msg = _text(nested.get(key))
            if msg:
                return msg
    return ""


def _pick_summary(payload: dict[str, Any], worktree: str, terminal: str) -> str:
    hook_msg = _hook_last_message(payload)
    if hook_msg:
        return hook_msg
    return _text((read_last_conclusion() or {}).get("summary"))


def _hook_event_name(payload: dict[str, Any]) -> str:
    raw = (
        payload.get("hookEventName")
        or payload.get("hook_event_name")
        or payload.get("event")
        or payload.get("type")
        or os.environ.get("GROK_HOOK_EVENT")
        or os.environ.get("CODEX_HOOK_EVENT")
        or ""
    )
    return str(raw).strip()


def _is_done_hook(payload: dict[str, Any]) -> bool:
    event = _hook_event_name(payload).lower().replace("-", "").replace("_", "")
    if event in {"subagentstop", "subagentstart", "sessionstart", "userpromptsubmit", "pretooluse", "posttooluse", "posttoolusefailure", "notification", "permissionrequest"}:
        return False
    reason = str(payload.get("reason") or "").strip().lower()
    if reason in {"channel_closed", "shutdown", "interrupted"}:
        return False
    if event in {"stop", "stopfailure", "sessionend"}:
        return True
    # Older runners omit hookEventName but still send the Stop envelope.
    if not event and reason in {"", "end_turn"}:
        if "lastAssistantMessage" in payload or "last_assistant_message" in payload:
            return True
        if "stopHookActive" in payload or "stop_hook_active" in payload:
            return True
    return False


def _inbox_state(payload: dict[str, Any]) -> str:
    event = _hook_event_name(payload).lower()
    if "fail" in event:
        return "failed"
    return "done"


def append_inbox_item(item: dict[str, Any]) -> dict[str, Any]:
    now = time.time()
    with _inbox_lock():
        items = _load_inbox()
        last = items[-1] if items else None
        if last:
            same_pane = str(last.get("terminal") or "") == str(item.get("terminal") or "")
            same_session = str(last.get("session") or "") == str(item.get("session") or "")
            same_summary = str(last.get("summary") or "") == str(item.get("summary") or "")
            try:
                last_ts = datetime.fromisoformat(str(last.get("ts") or ""))
                age = abs(now - last_ts.timestamp())
            except ValueError:
                age = INBOX_DEDUP_SEC + 1
            # Same Stop can fire twice (official wrap + user hook). A new
            # lastAssistantMessage is always a new inbox row.
            if same_pane and same_session and same_summary and age <= INBOX_DEDUP_SEC:
                return last
        items.append(item)
        _save_inbox(items)
    return item


def inbox_from_hook(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    data = payload if isinstance(payload, dict) else {}
    if data and not _is_done_hook(data):
        return None
    worktree = (
        os.environ.get("ORCA_WORKTREE_ID")
        or _text(data.get("worktreeId") or data.get("worktree") or data.get("cwd") or data.get("workspaceRoot"))
        or ""
    )
    terminal = (
        os.environ.get("ORCA_PANE_KEY")
        or _text(data.get("paneKey") or data.get("terminal") or data.get("pane"))
        or ""
    )
    hook_msg = _hook_last_message(data)
    sidecar = read_last_conclusion() or {}
    if not hook_msg:
        if sidecar.get("worktree") and not worktree:
            worktree = str(sidecar.get("worktree") or "")
        if sidecar.get("terminal") and not terminal:
            terminal = str(sidecar.get("terminal") or "")
    summary = _pick_summary(data, worktree, terminal)
    title = _text(data.get("taskTitle") or data.get("title") or data.get("prompt"))
    if not title:
        if hook_msg:
            title = hook_msg
        elif sidecar.get("title"):
            title = _text(sidecar.get("title"))
        else:
            title = "agent done"
    if "\n" in title:
        title = title.splitlines()[0].strip()
    if len(title) > 120:
        title = title[:117] + "..."
    if not summary:
        summary = title
    item = {
        "id": "evt_" + uuid.uuid4().hex[:12],
        "ts": _now_iso(),
        "worktree": worktree,
        "terminal": terminal,
        "title": title,
        "state": _inbox_state(data) if data else "done",
        "summary": summary,
        "unread": True,
        "session": _text(data.get("sessionId") or data.get("session_id") or os.environ.get("GROK_SESSION_ID")),
    }
    written = append_inbox_item(item)
    try:
        CONCLUSION_PATH.unlink(missing_ok=True)
    except OSError:
        pass
    return written


def _public_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "ts": item.get("ts"),
        "worktree": item.get("worktree"),
        "terminal": item.get("terminal"),
        "title": item.get("title"),
        "state": item.get("state"),
        "summary": item.get("summary"),
        "unread": item.get("unread", True),
    }


def _inbox_call(args: dict[str, Any]) -> tuple[int, str]:
    with _inbox_lock():
        items = _load_inbox()
        marked = None
        mark = _optional_str(args, "mark")
        if mark:
            for item in items:
                if str(item.get("id") or "") == mark:
                    item["unread"] = False
                    marked = mark
                    break
            if marked:
                _save_inbox(items)
        unread_only = args.get("unread_only")
        if unread_only is not False:
            filtered = [item for item in items if item.get("unread", True)]
        else:
            filtered = items
        limit = _inbox_limit(args)
        newest = filtered[-limit:]
        newest.reverse()
        body = {
            "ok": True,
            "path": str(INBOX_PATH),
            "unread": sum(1 for item in items if item.get("unread", True)),
            "returned": len(newest),
            "marked": marked,
            "items": [_public_item(item) for item in newest],
        }
    return 0, json.dumps(body, ensure_ascii=False)


def _gate_list(args: dict[str, Any]) -> tuple[int, str]:
    cmd = ["orchestration", "gate-list", "--json"]
    run = _optional_str(args, "run")
    if run:
        cmd.extend(["--run", run])
    status = args.get("status")
    if isinstance(status, str) and status.strip():
        cmd.extend(["--status", status.strip()])
    code, text = run_orca(cmd)
    payload = _parse_orca(text)
    err_obj = payload.get("error") if payload else None
    err_code = err_obj.get("code") if isinstance(err_obj, dict) else None
    if err_code == "run_required":
        return 0, json.dumps(
            {
                "ok": True,
                "gates": [],
                "note": (
                    "No Run is bound. Pass run=<run_id> to inspect a named Run "
                    "without binding, or bind with orchestration run-use. "
                    "This is an empty list, not a hard error."
                ),
            },
            ensure_ascii=False,
        )
    return code, text


def _send_submit(terminal: str, text: str, interrupt: bool) -> tuple[int, str]:
    # Paste and Enter must be separate. Combined --text/--enter puts CR inside
    # Grok's bracketed paste, so the composer shows Enter:send and never submits.
    payload = text.rstrip("\r\n")
    if not payload.strip():
        raise ValueError("missing required argument: text")
    steps: list[dict[str, Any]] = []

    if interrupt:
        code, raw = run_orca(["terminal", "send", "--terminal", terminal, "--interrupt", "--json"])
        steps.append({"step": "interrupt", "ok": code == 0, "raw": _parse_orca(raw) or raw})
        if code != 0:
            return code, json.dumps(
                {"submitted": False, "composerEmpty": False, "steps": steps},
                ensure_ascii=False,
            )
        time.sleep(SUBMIT_RETRY_SEC)

    code, raw = run_orca(
        ["terminal", "send", "--terminal", terminal, "--text", payload, "--json"]
    )
    steps.append({"step": "paste", "ok": code == 0, "raw": _parse_orca(raw) or raw})
    if code != 0:
        return code, json.dumps(
            {"submitted": False, "composerEmpty": False, "steps": steps},
            ensure_ascii=False,
        )

    submitted = False
    composer_empty = False
    for attempt in ("enter", "enter-retry"):
        time.sleep(SUBMIT_DELAY_SEC if attempt == "enter" else SUBMIT_RETRY_SEC)
        code, raw = run_orca(["terminal", "send", "--terminal", terminal, "--enter", "--json"])
        steps.append({"step": attempt, "ok": code == 0, "raw": _parse_orca(raw) or raw})
        if code != 0:
            return code, json.dumps(
                {"submitted": False, "composerEmpty": False, "steps": steps},
                ensure_ascii=False,
            )
        time.sleep(SUBMIT_RETRY_SEC)
        draft = _composer_draft(_read_result(terminal))
        composer_empty = not _draft_still_ours(draft, payload)
        if composer_empty:
            submitted = True
            break

    body = {
        "submitted": submitted,
        "composerEmpty": composer_empty,
        "user_prompt_submit": submitted,
        "steps": steps,
    }
    return (0 if submitted else 1), json.dumps(body, ensure_ascii=False)


def call_tool(name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    if name == "orca_ps":
        code, text = _ps_call(args)
    elif name == "orca_terminals":
        code, text = run_orca(["terminal", "list", "--worktree", _need(args, "worktree"), "--json"])
    elif name == "orca_read":
        cmd = [
            "terminal",
            "read",
            "--terminal",
            _need(args, "terminal"),
            "--limit",
            str(_limit(args)),
            "--json",
        ]
        cursor = _optional_str(args, "cursor")
        if cursor is not None:
            cmd.extend(["--cursor", cursor])
        code, text = run_orca(cmd)
    elif name == "orca_send":
        code, text = _send_submit(
            _need(args, "terminal"),
            _need(args, "text"),
            args.get("interrupt") is True,
        )
    elif name == "orca_worker_read":
        cmd = [
            "orchestration",
            "worker-read",
            "--dispatch",
            _need(args, "dispatch"),
            "--source",
            _optional_str(args, "source") or "auto",
            "--limit",
            str(_limit(args)),
            "--json",
        ]
        cursor = _optional_str(args, "cursor")
        if cursor is not None:
            cmd.extend(["--cursor", cursor])
        code, text = run_orca(cmd)
    elif name == "orca_inbox":
        code, text = _inbox_call(args)
    elif name == "orca_gate_list":
        code, text = _gate_list(args)
    elif name == "orca_gate_resolve":
        code, text = run_orca(
            [
                "orchestration",
                "gate-resolve",
                "--id",
                _need(args, "id"),
                "--resolution",
                _need(args, "resolution"),
                "--json",
            ]
        )
    else:
        return text_result(f"unknown tool: {name}", is_error=True)
    return text_result(text, is_error=code != 0)


def handle_rpc(msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    id_ = msg.get("id")
    if method is None:
        return None
    if id_ is None:
        return None
    if method == "initialize":
        params = msg.get("params") or {}
        requested = params.get("protocolVersion")
        proto = requested if isinstance(requested, str) and requested.strip() else PROTOCOL_VERSION
        return ok(
            id_,
            {
                "protocolVersion": proto,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )
    if method == "ping":
        return ok(id_, {})
    if method == "tools/list":
        return ok(id_, {"tools": TOOLS})
    if method == "tools/call":
        params = msg.get("params") or {}
        try:
            return ok(id_, call_tool(str(params.get("name") or ""), params.get("arguments") or {}))
        except ValueError as exc:
            return ok(id_, text_result(str(exc), is_error=True))
    return err(id_, -32601, f"method not found: {method}")
