#!/usr/bin/env python3
"""Mac-side doorbell for Grok Bot.

Watches `orca worktree ps` and pending gates. Writes the pull inbox, then
knocks exactly one of Linear or Slack. Does not wrap ~/.orca/agent-hooks.
Does not change the HTTPS MCP path.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from orca_bridge import (  # noqa: E402
    INBOX_DIR,
    ORCA,
    append_inbox_item,
    _now_iso,
    _parse_orca,
    _text,
)

CONF_DIR = INBOX_DIR
CONFIG_PATH = CONF_DIR / "notify.json"
STATE_PATH = CONF_DIR / "notify.state.json"
HEARTBEAT_PATH = CONF_DIR / "notify.heartbeat"
DEFAULT_POLL_SEC = 15
TITLE_PREFIX = "[orca]"
KINDS = ("done", "gate", "fail")
CHANNELS = ("linear", "slack", "off")
GATE_SCAN_RUNS = 12
DEFAULT_INBOX_PROJECT = "bot-inbox"
SENT_KEEP = 200


@dataclass
class Event:
    kind: str
    fingerprint: str
    project: str
    pane_key: str
    worktree: str
    agent_type: str
    summary: str
    gate_id: str = ""

    def title(self) -> str:
        name = _one_line(self.project, 60) or "orca"
        return f"{TITLE_PREFIX} {name} · {self.kind}"

    def body(self) -> str:
        lines = [
            "orca-bridge knock. This Linear/Slack item is only a doorbell.",
            "Do not implement this ticket. Pull orca_ps and orca_inbox, then report.",
            "",
            f"status: {self.kind}",
            f"project: {self.project or '-'}",
        ]
        if self.pane_key:
            lines.append(f"paneKey: {self.pane_key}")
        if self.worktree:
            lines.append(f"worktree: {self.worktree}")
        if self.agent_type:
            lines.append(f"agentType: {self.agent_type}")
        if self.gate_id:
            lines.append(f"gateId: {self.gate_id}")
        if self.summary:
            lines.append("")
            lines.append(self.summary[:400])
        return "\n".join(lines).strip() + "\n"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Event":
        return cls(
            kind=str(data.get("kind") or ""),
            fingerprint=str(data.get("fingerprint") or ""),
            project=str(data.get("project") or ""),
            pane_key=str(data.get("pane_key") or ""),
            worktree=str(data.get("worktree") or ""),
            agent_type=str(data.get("agent_type") or ""),
            summary=str(data.get("summary") or ""),
            gate_id=str(data.get("gate_id") or ""),
        )


def _one_line(value: Any, limit: int = 80) -> str:
    text = _text(value).replace("\n", " ").strip()
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _atomic_write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    tmp.replace(path)


def default_config() -> dict[str, Any]:
    return {
        "channel": "off",
        "pollSec": DEFAULT_POLL_SEC,
        "linear": {
            "team": "",
            "teamId": "",
            "workspace": "",
            "project": DEFAULT_INBOX_PROJECT,
            "projectId": "",
            "state": "Backlog",
            "priority": "low",
        },
        "slack": {
            "webhook": "",
            "channel": "",
        },
    }


def load_config() -> dict[str, Any]:
    cfg = default_config()
    if not CONFIG_PATH.is_file():
        return cfg
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return cfg
    if not isinstance(data, dict):
        return cfg
    cfg["channel"] = str(data.get("channel") or "off").strip().lower() or "off"
    poll = data.get("pollSec")
    if isinstance(poll, int) and not isinstance(poll, bool) and 5 <= poll <= 300:
        cfg["pollSec"] = poll
    linear = data.get("linear")
    if isinstance(linear, dict):
        for key in ("team", "teamId", "workspace", "project", "projectId", "state", "priority"):
            if isinstance(linear.get(key), str):
                cfg["linear"][key] = linear[key].strip()
    slack = data.get("slack")
    if isinstance(slack, dict):
        for key in ("webhook", "channel"):
            if isinstance(slack.get(key), str):
                cfg["slack"][key] = slack[key].strip()
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    _atomic_write(CONFIG_PATH, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")


def validate_config(cfg: dict[str, Any]) -> str | None:
    channel = str(cfg.get("channel") or "off")
    if channel not in CHANNELS:
        return f"channel must be one of {', '.join(CHANNELS)}"
    if channel == "linear":
        team = (cfg.get("linear") or {}).get("team") or (cfg.get("linear") or {}).get("teamId")
        if not str(team or "").strip():
            return "linear channel needs linear.team (or teamId)"
        project = (cfg.get("linear") or {}).get("project") or (cfg.get("linear") or {}).get("projectId")
        if not str(project or "").strip():
            return "linear channel needs an inbox project (default bot-inbox); do not create issues on the team root"
    if channel == "slack":
        hook = str((cfg.get("slack") or {}).get("webhook") or "")
        if not hook.startswith("https://hooks.slack.com/"):
            return "slack channel needs a Slack incoming webhook URL"
    return None


def load_state() -> dict[str, Any]:
    empty = {"version": 1, "baselineAt": "", "panes": {}, "gates": [], "sent": {}, "pending": []}
    if not STATE_PATH.is_file():
        return empty
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not isinstance(data, dict):
        return empty
    empty.update(data)
    if not isinstance(empty.get("panes"), dict):
        empty["panes"] = {}
    if not isinstance(empty.get("gates"), list):
        empty["gates"] = []
    if not isinstance(empty.get("sent"), dict):
        empty["sent"] = {}
    if not isinstance(empty.get("pending"), list):
        empty["pending"] = []
    return empty


def save_state(state: dict[str, Any]) -> None:
    _atomic_write(STATE_PATH, json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def write_heartbeat(note: str, extra: dict[str, Any] | None = None) -> None:
    payload = {"ts": time.time(), "pid": os.getpid(), "note": note}
    if extra:
        payload.update(extra)
    _atomic_write(HEARTBEAT_PATH, json.dumps(payload, ensure_ascii=False) + "\n")


def _run_orca(args: list[str], timeout: int = 30) -> tuple[int, str, str]:
    exe = shutil.which(ORCA)
    if exe is None:
        return 127, "", f"orca executable not found: {ORCA}"
    try:
        proc = subprocess_run(exe, args, timeout)
    except TimeoutError:
        return 124, "", f"timeout after {timeout}s: {ORCA} {' '.join(args)}"
    return proc


def subprocess_run(exe: str, args: list[str], timeout: int) -> tuple[int, str, str]:
    import subprocess

    try:
        proc = subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(str(exc)) from exc
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def _orca_result(args: list[str], timeout: int = 30) -> tuple[int, dict[str, Any] | None, str]:
    code, out, err = _run_orca(args, timeout=timeout)
    payload = _parse_orca(out) or _parse_orca(err)
    if code != 0:
        return code, payload, err or out or f"exit {code}"
    return 0, payload, out


_GENERIC_NAMES = {
    "main",
    "master",
    "dev",
    "develop",
    "trunk",
    "default",
    "worktree",
    "untitled",
}


def _project_name(worktree: dict[str, Any]) -> str:
    display = _one_line(worktree.get("displayName"), 80)
    repo = _one_line(worktree.get("repo"), 80)
    if repo and "/" in repo:
        repo = repo.rstrip("/").rsplit("/", 1)[-1]
    if repo and repo.endswith(".git"):
        repo = repo[:-4]
    path = _one_line(worktree.get("path"), 80)
    folder = path.rstrip("/").rsplit("/", 1)[-1] if path else ""
    if display and display.lower() not in _GENERIC_NAMES:
        return display
    return repo or folder or display or "orca"


def _stamp(value: Any) -> str:
    """Orca timestamps are often epoch-ms ints. Do not run them through _text()."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        number = int(value)
        return str(number) if number else ""
    if isinstance(value, str):
        return value.strip()
    return ""


def _settled_kind(state: str, interrupted: bool) -> str:
    if interrupted:
        return "fail"
    if state == "done":
        return "done"
    if state and state not in {"working", "done"}:
        return "fail"
    return ""


def _cycle_of(prev: dict[str, Any] | None, curr: dict[str, Any]) -> int:
    prev = prev if isinstance(prev, dict) else {}
    try:
        cycle = int(prev.get("cycle") or 0)
    except (TypeError, ValueError):
        cycle = 0
    prev_kind = _settled_kind(str(prev.get("state") or ""), bool(prev.get("interrupted")))
    curr_state = str(curr.get("state") or "")
    curr_int = bool(curr.get("interrupted"))
    now_active = curr_state == "working" or (curr_int and curr_state != "done")
    if prev_kind and now_active:
        return cycle + 1
    return cycle


def _pane_fingerprint(kind: str, pane_key: str, curr: dict[str, Any], cycle: int) -> str:
    stamp = _stamp(curr.get("stateStartedAt")) or _stamp(curr.get("updatedAt")) or "-"
    return f"{kind}:{pane_key}:c{cycle}:{stamp}"


def snapshot_panes() -> tuple[dict[str, dict[str, Any]], str | None]:
    code, payload, err = _orca_result(["worktree", "ps", "--json"])
    if code != 0 or not payload:
        return {}, err or "orca worktree ps failed"
    result = payload.get("result")
    if not isinstance(result, dict):
        return {}, "orca worktree ps: missing result"
    worktrees = result.get("worktrees")
    if not isinstance(worktrees, list):
        return {}, "orca worktree ps: missing worktrees"
    panes: dict[str, dict[str, Any]] = {}
    for worktree in worktrees:
        if not isinstance(worktree, dict):
            continue
        project = _project_name(worktree)
        worktree_id = _text(worktree.get("worktreeId") or worktree.get("id") or "")
        agents = worktree.get("agents")
        if not isinstance(agents, list):
            continue
        for index, agent in enumerate(agents):
            if not isinstance(agent, dict):
                continue
            pane_key = _text(agent.get("paneKey")) or f"{worktree_id}:{index}"
            panes[pane_key] = {
                "paneKey": pane_key,
                "project": project,
                "worktree": worktree_id,
                "agentType": _text(agent.get("agentType")),
                "state": _text(agent.get("state")).lower(),
                "interrupted": bool(agent.get("interrupted")),
                "stateStartedAt": _stamp(agent.get("stateStartedAt")),
                "updatedAt": _stamp(agent.get("updatedAt")),
                "summary": _one_line(
                    agent.get("lastAssistantMessage") or agent.get("taskTitle") or agent.get("prompt") or "",
                    200,
                ),
            }
    return panes, None


def _gate_id(gate: dict[str, Any], run_id: str) -> str:
    return _text(gate.get("id") or gate.get("gateId") or gate.get("gate_id")) or f"{run_id}:{_text(gate.get('title'))}"


def _gate_pending(gate: dict[str, Any]) -> bool:
    status = _text(gate.get("status") or gate.get("state")).lower()
    if status in {"resolved", "cancelled", "canceled", "closed", "done", "approved", "rejected"}:
        return False
    if status:
        return status in {"pending", "open", "waiting", "blocked", "unresolved"}
    return True


def _gates_from_payload(payload: dict[str, Any] | None, run_id: str) -> list[dict[str, Any]]:
    if not payload:
        return []
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    if not isinstance(result, dict):
        return []
    gates = result.get("gates")
    if not isinstance(gates, list):
        return []
    bound = _text(result.get("runId") or run_id)
    out: list[dict[str, Any]] = []
    for gate in gates:
        if not isinstance(gate, dict) or not _gate_pending(gate):
            continue
        gid = _gate_id(gate, bound)
        if not gid:
            continue
        project = _one_line(
            gate.get("title") or gate.get("taskTitle") or gate.get("question") or bound or "gate",
            80,
        )
        out.append(
            {
                "id": gid,
                "runId": bound,
                "project": project,
                "summary": _one_line(gate.get("prompt") or gate.get("question") or gate.get("title") or "", 200),
            }
        )
    return out


def snapshot_gates() -> tuple[dict[str, dict[str, Any]], str | None]:
    found: dict[str, dict[str, Any]] = {}
    code, payload, _err = _orca_result(["orchestration", "gate-list", "--json"])
    if code == 0:
        for gate in _gates_from_payload(payload, ""):
            found[gate["id"]] = gate

    code, payload, _err = _orca_result(["orchestration", "run-list", "--limit", str(GATE_SCAN_RUNS), "--json"])
    if code != 0 or not payload:
        return found, None
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    runs = result.get("runs") if isinstance(result, dict) else None
    if not isinstance(runs, list):
        return found, None
    for run in runs[:GATE_SCAN_RUNS]:
        if not isinstance(run, dict):
            continue
        run_id = _text(run.get("id"))
        if not run_id:
            continue
        _code, gate_payload, _ = _orca_result(
            ["orchestration", "gate-list", "--run", run_id, "--status", "pending", "--json"]
        )
        for gate in _gates_from_payload(gate_payload, run_id):
            if not gate.get("project") or gate["project"] in {"gate", run_id}:
                obj = _one_line(run.get("objective"), 60)
                if obj:
                    gate["project"] = obj
            found[gate["id"]] = gate
    return found, None


def pane_events(prev_panes: dict[str, Any], curr_panes: dict[str, dict[str, Any]], *, baseline: bool) -> list[Event]:
    """One knock per settled round, not per paneKey forever.

    Dedup key: kind:paneKey:c{cycle}:{stateStartedAt or updatedAt}.
    Cycle increments when a settled pane is working/interrupted again.
    A later done/fail with a new stamp still knocks if the working window was missed.
    Same cycle + same stamp in one round does not knock again.
    """
    if baseline:
        return []
    events: list[Event] = []
    for pane_key, curr in curr_panes.items():
        prev = prev_panes.get(pane_key) if isinstance(prev_panes.get(pane_key), dict) else None
        if not prev:
            continue
        state = str(curr.get("state") or "")
        interrupted = bool(curr.get("interrupted"))
        kind = _settled_kind(state, interrupted)
        if not kind:
            continue
        prev_state = str(prev.get("state") or "")
        prev_int = bool(prev.get("interrupted"))
        prev_kind = _settled_kind(prev_state, prev_int)
        curr_stamp = _stamp(curr.get("stateStartedAt")) or _stamp(curr.get("updatedAt"))
        prev_stamp = _stamp(prev.get("stateStartedAt")) or _stamp(prev.get("updatedAt"))
        cycle = _cycle_of(prev, curr)
        same_round = prev_kind == kind and (not curr_stamp or curr_stamp == prev_stamp)
        if same_round:
            continue
        prev_active = prev_state == "working" or (prev_int and prev_kind != kind)
        stamp_changed = bool(curr_stamp and prev_stamp and curr_stamp != prev_stamp)
        try:
            prev_cycle = int(prev.get("cycle") or 0)
        except (TypeError, ValueError):
            prev_cycle = 0
        if not (prev_active or stamp_changed or cycle != prev_cycle or (prev_kind and prev_kind != kind)):
            continue
        events.append(
            Event(
                kind=kind,
                fingerprint=_pane_fingerprint(kind, pane_key, curr, cycle),
                project=str(curr.get("project") or ""),
                pane_key=pane_key,
                worktree=str(curr.get("worktree") or ""),
                agent_type=str(curr.get("agentType") or ""),
                summary=str(curr.get("summary") or ""),
            )
        )
    return events


def gate_events(prev_ids: list[str], curr_gates: dict[str, dict[str, Any]], *, baseline: bool) -> list[Event]:
    if baseline:
        return []
    known = set(prev_ids)
    events: list[Event] = []
    for gid, gate in curr_gates.items():
        if gid in known:
            continue
        events.append(
            Event(
                kind="gate",
                fingerprint=f"gate:{gid}",
                project=str(gate.get("project") or "gate"),
                pane_key="",
                worktree=str(gate.get("runId") or ""),
                agent_type="",
                summary=str(gate.get("summary") or ""),
                gate_id=gid,
            )
        )
    return events


def merge_pane_state(prev_panes: dict[str, Any], curr_panes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for pane_key, curr in curr_panes.items():
        prev = prev_panes.get(pane_key) if isinstance(prev_panes.get(pane_key), dict) else {}
        out[pane_key] = {
            "state": curr.get("state"),
            "interrupted": bool(curr.get("interrupted")),
            "cycle": _cycle_of(prev, curr),
            "project": curr.get("project"),
            "updatedAt": _stamp(curr.get("updatedAt")),
            "stateStartedAt": _stamp(curr.get("stateStartedAt")),
        }
    return out


def _prune_sent(sent: dict[str, Any]) -> dict[str, Any]:
    if len(sent) <= SENT_KEEP:
        return sent
    def _ts(item: Any) -> str:
        if isinstance(item, dict):
            return str(item.get("ts") or "")
        return ""
    keep = sorted(sent.items(), key=lambda pair: _ts(pair[1]))[-SENT_KEEP:]
    return dict(keep)


def write_inbox(event: Event) -> dict[str, Any]:
    item = {
        "id": "evt_" + uuid.uuid4().hex[:12],
        "ts": _now_iso(),
        "worktree": event.worktree,
        "terminal": event.pane_key,
        "title": event.title(),
        "state": event.kind,
        "summary": event.summary or event.title(),
        "unread": True,
        "source": "notify-watch",
        "fingerprint": event.fingerprint,
    }
    return append_inbox_item(item)


def _linear_identifier(payload: dict[str, Any] | None) -> str:
    if not payload:
        return ""
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    if not isinstance(result, dict):
        return ""
    issue = result.get("issue") if isinstance(result.get("issue"), dict) else result
    if not isinstance(issue, dict):
        return ""
    return _text(issue.get("identifier") or issue.get("key") or issue.get("id") or issue.get("url"))


def knock_linear(cfg: dict[str, Any], event: Event) -> tuple[bool, str]:
    linear = cfg.get("linear") or {}
    team = _text(linear.get("team") or linear.get("teamId"))
    if not team:
        return False, "linear.team missing"
    project = _text(linear.get("projectId") or linear.get("project"))
    if not project:
        return False, "linear inbox project missing; refuse to create on the team root"
    args = [
        "linear",
        "create",
        "--title",
        event.title(),
        "--team",
        team,
        "--project",
        project,
        "--json",
    ]
    workspace = _text(linear.get("workspace"))
    if workspace:
        args.extend(["--workspace", workspace])
    state = _text(linear.get("state"))
    if state:
        args.extend(["--state", state])
    priority = _text(linear.get("priority"))
    if priority:
        args.extend(["--priority", priority])
    args.extend(["--body-file", "-"])
    exe = shutil.which(ORCA)
    if exe is None:
        return False, f"orca executable not found: {ORCA}"
    import subprocess

    def _create(extra: list[str]) -> tuple[int, dict[str, Any] | None, str]:
        try:
            proc = subprocess.run(
                [exe, *args, *extra],
                input=event.body(),
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return 124, None, "timeout creating Linear issue"
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        payload = _parse_orca(out) or _parse_orca(err)
        text = err or out or f"exit {proc.returncode}"
        return proc.returncode, payload, text

    code, payload, text = _create([])
    if code != 0:
        err_obj = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(err_obj, dict) and err_obj.get("code") == "linear_write_unconfirmed":
            write_id = ""
            data = err_obj.get("data") if isinstance(err_obj.get("data"), dict) else {}
            write_id = _text(data.get("writeId") or data.get("write_id"))
            if write_id:
                code, payload, text = _create(["--write-id", write_id])
    if code != 0:
        return False, text
    ident = _linear_identifier(payload) or "created"
    return True, ident


def knock_slack(cfg: dict[str, Any], event: Event) -> tuple[bool, str]:
    hook = _text((cfg.get("slack") or {}).get("webhook"))
    if not hook.startswith("https://hooks.slack.com/"):
        return False, "slack webhook missing"
    channel = _text((cfg.get("slack") or {}).get("channel"))
    text = event.title()
    if channel:
        text = f"{text} (#{channel.lstrip('#')})"
    payload = json.dumps({"text": text + "\n" + event.body()}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        hook,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "orca-bridge-notify/0.3.5"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", "replace")
            if resp.status >= 300:
                return False, body or f"http {resp.status}"
            return True, "ok"
    except urllib.error.HTTPError as exc:
        return False, exc.read().decode("utf-8", "replace") or str(exc)
    except urllib.error.URLError as exc:
        return False, str(exc.reason or exc)


def knock(cfg: dict[str, Any], event: Event, *, dry_run: bool = False) -> tuple[bool, str]:
    channel = str(cfg.get("channel") or "off")
    if dry_run:
        return True, f"dry-run:{channel}"
    if channel == "off":
        return True, "off"
    if channel == "linear":
        return knock_linear(cfg, event)
    if channel == "slack":
        return knock_slack(cfg, event)
    return False, f"unknown channel {channel}"


def tick(*, dry_run: bool = False, force_baseline: bool = False) -> dict[str, Any]:
    cfg = load_config()
    state = load_state()
    panes, pane_err = snapshot_panes()
    if pane_err and not panes:
        write_heartbeat("ps-error", {"error": pane_err[:200]})
        return {"ok": False, "error": pane_err, "events": []}
    gates, _gate_err = snapshot_gates()
    baseline = force_baseline or not state.get("baselineAt")
    events = pane_events(state.get("panes") or {}, panes, baseline=baseline)
    events.extend(gate_events(list(state.get("gates") or []), gates, baseline=baseline))

    sent = state.get("sent") if isinstance(state.get("sent"), dict) else {}
    pending_rows: list[dict[str, Any]] = []
    seen_fp: set[str] = set()
    if not dry_run:
        for raw in state.get("pending") or []:
            if not isinstance(raw, dict):
                continue
            fp = str(raw.get("fingerprint") or "")
            if not fp or fp in sent or fp in seen_fp:
                continue
            pending_rows.append(raw)
            seen_fp.add(fp)
    for event in events:
        if event.fingerprint in sent or event.fingerprint in seen_fp:
            continue
        pending_rows.append({**event.to_dict(), "inboxWritten": False})
        seen_fp.add(event.fingerprint)

    delivered: list[dict[str, Any]] = []
    still_pending: list[dict[str, Any]] = []
    for raw in pending_rows:
        event = Event.from_dict(raw)
        if not dry_run and not raw.get("inboxWritten"):
            write_inbox(event)
            raw["inboxWritten"] = True
        ok, ref = knock(cfg, event, dry_run=dry_run)
        row = {"title": event.title(), "kind": event.kind, "ok": ok, "ref": ref, "fingerprint": event.fingerprint}
        delivered.append(row)
        if ok and not dry_run:
            if event.kind != "gate":
                sent[event.fingerprint] = {
                    "ts": _now_iso(),
                    "channel": cfg.get("channel"),
                    "ref": ref,
                    "title": event.title(),
                }
        elif not dry_run:
            still_pending.append(raw)

    if not dry_run:
        state["version"] = 1
        if baseline:
            state["baselineAt"] = _now_iso()
        state["panes"] = merge_pane_state(state.get("panes") or {}, panes)
        state["gates"] = sorted(gates.keys())
        state["sent"] = _prune_sent(sent)
        state["pending"] = still_pending
        save_state(state)
    write_heartbeat(
        "tick",
        {
            "baseline": baseline,
            "panes": len(panes),
            "gates": len(gates),
            "events": len(delivered),
            "channel": cfg.get("channel"),
        },
    )
    return {
        "ok": True,
        "baseline": baseline,
        "channel": cfg.get("channel"),
        "dryRun": dry_run,
        "panes": len(panes),
        "gates": len(gates),
        "events": delivered,
        "pending": len(still_pending),
    }


def write_config_cli(args: argparse.Namespace) -> int:
    cfg = load_config()
    if args.channel:
        cfg["channel"] = args.channel
    if args.poll_sec:
        cfg["pollSec"] = args.poll_sec
    linear = cfg.setdefault("linear", {})
    if args.team:
        linear["team"] = args.team
    if args.team_id:
        linear["teamId"] = args.team_id
    if args.workspace:
        linear["workspace"] = args.workspace
    if args.state:
        linear["state"] = args.state
    if args.priority:
        linear["priority"] = args.priority
    if args.project:
        linear["project"] = args.project
    if args.project_id:
        linear["projectId"] = args.project_id
    slack = cfg.setdefault("slack", {})
    if args.webhook:
        slack["webhook"] = args.webhook
    if args.slack_channel:
        slack["channel"] = args.slack_channel
    err = validate_config(cfg)
    if err:
        print(err, file=sys.stderr)
        return 2
    save_config(cfg)
    print(f"wrote {CONFIG_PATH} channel={cfg['channel']}")
    return 0


def status_cli() -> int:
    cfg = load_config()
    state = load_state()
    err = validate_config(cfg)
    body = {
        "config": CONFIG_PATH.as_posix(),
        "channel": cfg.get("channel"),
        "valid": err is None,
        "error": err,
        "pollSec": cfg.get("pollSec"),
        "linearTeam": (cfg.get("linear") or {}).get("team"),
        "linearProject": (cfg.get("linear") or {}).get("project"),
        "linearProjectId": (cfg.get("linear") or {}).get("projectId"),
        "slackChannel": (cfg.get("slack") or {}).get("channel"),
        "slackWebhookSet": bool((cfg.get("slack") or {}).get("webhook")),
        "baselineAt": state.get("baselineAt") or None,
        "trackedPanes": len(state.get("panes") or {}),
        "trackedGates": len(state.get("gates") or []),
        "sent": len(state.get("sent") or {}),
        "pending": len(state.get("pending") or []),
        "heartbeat": HEARTBEAT_PATH.is_file(),
    }
    print(json.dumps(body, ensure_ascii=False, indent=2))
    return 0 if err is None or cfg.get("channel") == "off" else 2


def knock_test_cli(title_kind: str) -> int:
    cfg = load_config()
    err = validate_config(cfg)
    if err:
        print(err, file=sys.stderr)
        return 2
    event = Event(
        kind=title_kind if title_kind in KINDS else "done",
        fingerprint=f"test:{uuid.uuid4().hex[:8]}",
        project="orca-bridge",
        pane_key="",
        worktree="",
        agent_type="",
        summary="setup knock. Pull orca_ps / orca_inbox. You can close this ticket.",
    )
    if title_kind == "test":
        # Keep the same prefix + project so the Grok Bot filter still matches.
        event.kind = "test"
    ok, ref = knock(cfg, event, dry_run=False)
    print(json.dumps({"ok": ok, "ref": ref, "title": event.title(), "channel": cfg.get("channel")}, ensure_ascii=False))
    return 0 if ok else 1


def list_linear_teams() -> list[dict[str, Any]]:
    code, payload, _ = _orca_result(["linear", "team", "list", "--workspace", "all", "--json"])
    if code != 0 or not payload:
        return []
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    teams = result.get("teams") if isinstance(result, dict) else None
    if not isinstance(teams, list):
        return []
    return [team for team in teams if isinstance(team, dict)]


def list_linear_projects(workspace: str | None = None, query: str | None = None) -> list[dict[str, Any]]:
    args = ["linear", "project", "list", "--limit", "50", "--json"]
    if workspace:
        args.extend(["--workspace", workspace])
    else:
        args.extend(["--workspace", "all"])
    if query:
        args.extend(["--query", query])
    code, payload, _ = _orca_result(args)
    if code != 0 or not payload:
        return []
    result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    projects = result.get("projects") if isinstance(result, dict) else None
    if not isinstance(projects, list):
        return []
    return [project for project in projects if isinstance(project, dict)]


def project_on_team(project: dict[str, Any], team_key: str, team_id: str) -> bool:
    teams = project.get("teams")
    if not isinstance(teams, list) or not teams:
        return True
    for team in teams:
        if not isinstance(team, dict):
            continue
        if team_key and _text(team.get("key")) == team_key:
            return True
        if team_id and _text(team.get("id")) == team_id:
            return True
    return False


def find_inbox_project(
    *,
    name: str,
    team_key: str = "",
    team_id: str = "",
    workspace: str = "",
) -> dict[str, Any] | None:
    wanted = (name or DEFAULT_INBOX_PROJECT).strip()
    if not wanted:
        return None
    matches = list_linear_projects(workspace or None, wanted)
    if not matches:
        matches = list_linear_projects(workspace or None, None)
    exact: list[dict[str, Any]] = []
    for project in matches:
        if _text(project.get("name")) != wanted and _text(project.get("id")) != wanted:
            continue
        if project_on_team(project, team_key, team_id):
            exact.append(project)
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1 and team_id:
        for project in exact:
            if project_on_team(project, team_key, team_id):
                return project
    return exact[0] if exact else None


def ensure_inbox_cli(args: argparse.Namespace) -> int:
    name = (args.name or DEFAULT_INBOX_PROJECT).strip()
    found = find_inbox_project(
        name=name,
        team_key=args.team or "",
        team_id=args.team_id or "",
        workspace=args.workspace or "",
    )
    if found:
        print(
            json.dumps(
                {
                    "ok": True,
                    "created": False,
                    "project": found,
                    "note": "inbox project exists. This is a doorbell box, not a development board.",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    team = args.team or args.team_id or "TEAM"
    url = f"https://linear.app/team/{team}/projects"
    if args.workspace and args.team:
        # Best-effort Oops-style URL when we know the org from an existing team list.
        for team_row in list_linear_teams():
            if _text(team_row.get("key")) == args.team or _text(team_row.get("id")) == args.team_id:
                org = _text((team_row.get("workspace") or {}).get("urlKey") or (team_row.get("workspace") or {}).get("name"))
                key = _text(team_row.get("key")) or team
                if org:
                    url = f"https://linear.app/{org}/team/{key}/projects"
                break
    print(
        json.dumps(
            {
                "ok": False,
                "created": False,
                "missing": name,
                "openUrl": url,
                "note": (
                    f"Linear has no project named {name!r} on this team. "
                    "Orca cannot create Linear projects. Open that URL, New project, "
                    f"name it exactly {name!r}. It is a doorbell box, not a development board."
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 3


def self_test() -> int:
    failed = 0

    def check(name: str, cond: bool) -> None:
        nonlocal failed
        if not cond:
            print(f"FAIL {name}")
            failed += 1
        else:
            print(f"ok   {name}")

    working = {
        "p1": {
            "project": "demo",
            "worktree": "wt1",
            "agentType": "grok",
            "state": "working",
            "interrupted": False,
            "stateStartedAt": "t1",
            "updatedAt": "t1",
            "summary": "busy",
        }
    }
    done = {
        "p1": {
            **working["p1"],
            "state": "done",
            "stateStartedAt": "t2",
            "updatedAt": "t2",
            "summary": "shipped",
        }
    }
    failed_pane = {**done["p1"], "interrupted": True, "stateStartedAt": "t3"}
    prev_empty: dict[str, Any] = {}
    check("baseline silent", pane_events(prev_empty, done, baseline=True) == [])
    check("no working yet silent", pane_events({}, done, baseline=False) == [])
    prev_working = merge_pane_state({}, working)
    ev = pane_events(prev_working, done, baseline=False)
    check("working to done", len(ev) == 1 and ev[0].kind == "done" and ev[0].title() == "[orca] demo · done")
    check("stamp fingerprint", ev[0].fingerprint == "done:p1:c0:t2")
    prev_done = merge_pane_state(prev_working, done)
    check("stay done silent", pane_events(prev_done, done, baseline=False) == [])
    ev_fail = pane_events(prev_working, {"p1": failed_pane}, baseline=False)
    check("working to fail", len(ev_fail) == 1 and ev_fail[0].kind == "fail")
    working2 = {**working["p1"], "state": "working", "stateStartedAt": "t4"}
    prev_again = merge_pane_state(prev_done, {"p1": working2})
    check("cycle bumps after done", prev_again["p1"]["cycle"] == 1)
    done2 = {**done["p1"], "stateStartedAt": "t5", "updatedAt": "t5"}
    ev2 = pane_events(prev_again, {"p1": done2}, baseline=False)
    check("second completion knocks", len(ev2) == 1 and ev2[0].fingerprint == "done:p1:c1:t5")
    check("second fp differs", ev2[0].fingerprint != ev[0].fingerprint)
    # Missed the working window: done stamp1 -> done stamp2
    ev_miss = pane_events(prev_done, {"p1": {**done["p1"], "stateStartedAt": 1786867911727, "updatedAt": 1786867911727}}, baseline=False)
    check("numeric stamp kept", len(ev_miss) == 1 and ev_miss[0].fingerprint.endswith(":1786867911727"))
    empty_working = merge_pane_state({}, {"p1": {**working["p1"], "stateStartedAt": "", "updatedAt": ""}})
    empty_done = {**done["p1"], "stateStartedAt": "", "updatedAt": ""}
    ev_empty = pane_events(empty_working, {"p1": empty_done}, baseline=False)
    check("empty stamp uses cycle", len(ev_empty) == 1 and ev_empty[0].fingerprint == "done:p1:c0:-")
    empty_prev_done = merge_pane_state(empty_working, {"p1": empty_done})
    check("same empty round silent", pane_events(empty_prev_done, {"p1": empty_done}, baseline=False) == [])
    empty_work2 = merge_pane_state(empty_prev_done, {"p1": {**working["p1"], "stateStartedAt": "", "updatedAt": ""}})
    ev_empty2 = pane_events(empty_work2, {"p1": empty_done}, baseline=False)
    check("second empty cycle knocks", len(ev_empty2) == 1 and ev_empty2[0].fingerprint == "done:p1:c1:-")
    # Old bug: int timestamps became "" so every done shared done:pane:
    check("int not dropped", _stamp(1786867911727) == "1786867911727")
    check("_text would drop int", _text(1786867911727) == "")
    check("new gate", len(gate_events([], {"g1": {"project": "ask"}}, baseline=False)) == 1)
    check("known gate silent", gate_events(["g1"], {"g1": {"project": "ask"}}, baseline=False) == [])
    check("gate baseline silent", gate_events([], {"g1": {"project": "ask"}}, baseline=True) == [])

    cfg = default_config()
    cfg["channel"] = "linear"
    check("linear needs team", validate_config(cfg) is not None)
    cfg["linear"]["team"] = "OOP"
    cfg["linear"]["project"] = ""
    cfg["linear"]["projectId"] = ""
    check("linear needs inbox project", validate_config(cfg) is not None)
    cfg["linear"]["project"] = DEFAULT_INBOX_PROJECT
    check("linear ok", validate_config(cfg) is None)
    check("default inbox name", default_config()["linear"]["project"] == DEFAULT_INBOX_PROJECT)
    cfg["channel"] = "slack"
    check("slack needs webhook", validate_config(cfg) is not None)
    cfg["slack"]["webhook"] = "https://hooks.slack.com/services/T/X/Y"
    check("slack ok", validate_config(cfg) is None)
    cfg["channel"] = "both"
    check("no dual channel", validate_config(cfg) is not None)
    ev_title = Event("gate", "x", "My App", "", "", "", "")
    check("gate title", ev_title.title() == "[orca] My App · gate")
    check("project from repo", _project_name({"displayName": "main", "repo": "orcaBot"}) == "orcaBot")
    check("project from display", _project_name({"displayName": "personal-website", "repo": "x"}) == "personal-website")
    return 1 if failed else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="orca-bridge Grok Bot notify")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("self-test")
    sub.add_parser("teams")
    sub.add_parser("projects")
    ensure = sub.add_parser("ensure-inbox")
    ensure.add_argument("--name", default=DEFAULT_INBOX_PROJECT)
    ensure.add_argument("--team")
    ensure.add_argument("--team-id")
    ensure.add_argument("--workspace")
    tick_p = sub.add_parser("tick")
    tick_p.add_argument("--dry-run", action="store_true")
    tick_p.add_argument("--baseline", action="store_true")
    watch = sub.add_parser("watch")
    watch.add_argument("--once", action="store_true")
    test = sub.add_parser("knock-test")
    test.add_argument("--kind", default="test")
    write = sub.add_parser("write-config")
    write.add_argument("--channel", choices=CHANNELS)
    write.add_argument("--poll-sec", type=int)
    write.add_argument("--team")
    write.add_argument("--team-id")
    write.add_argument("--workspace")
    write.add_argument("--state")
    write.add_argument("--priority")
    write.add_argument("--project")
    write.add_argument("--project-id")
    write.add_argument("--webhook")
    write.add_argument("--slack-channel")
    return parser


def watch_loop(*, once: bool = False) -> int:
    cfg = load_config()
    err = validate_config(cfg)
    if err and cfg.get("channel") != "off":
        print(err, file=sys.stderr)
        return 2
    poll = int(cfg.get("pollSec") or DEFAULT_POLL_SEC)
    while True:
        result: dict[str, Any] = {"ok": False}
        try:
            result = tick()
            print(json.dumps(result, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001 — daemon must stay up
            result = {"ok": False, "error": str(exc)}
            write_heartbeat("error", {"error": str(exc)[:200]})
            print(json.dumps(result), flush=True)
        if once:
            return 0 if result.get("ok") else 1
        time.sleep(poll)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "status":
        return status_cli()
    if args.cmd == "self-test":
        return self_test()
    if args.cmd == "teams":
        print(json.dumps(list_linear_teams(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "projects":
        print(json.dumps(list_linear_projects(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "ensure-inbox":
        return ensure_inbox_cli(args)
    if args.cmd == "tick":
        result = tick(dry_run=args.dry_run, force_baseline=args.baseline)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    if args.cmd == "watch":
        return watch_loop(once=args.once)
    if args.cmd == "knock-test":
        return knock_test_cli(args.kind)
    if args.cmd == "write-config":
        return write_config_cli(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
