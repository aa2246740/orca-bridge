const PROTOCOL_VERSION = "2024-11-05";
const TOOLS = [
  {
    name: "orca_ps",
    description:
      "Orca pane status from `orca worktree ps`. This is the done/working/interrupted signal for every agent type (Grok, Codex, …). Not a per-agent hook. Optional query/state so you can fetch one project instead of every pane. You decide when to call again.",
    inputSchema: {
      type: "object",
      properties: {
        query: {
          type: "string",
          description:
            "Optional. Case-insensitive match on displayName, repo, path, worktreeId, prompt, taskTitle, lastAssistantMessage.",
        },
        state: {
          type: "string",
          description: "Optional. Only panes in this Orca state, e.g. working or done.",
        },
      },
      additionalProperties: false,
    },
  },
  {
    name: "orca_terminals",
    description: "List live terminals for a worktree. Re-list before send; handles go stale.",
    inputSchema: {
      type: "object",
      properties: {
        worktree: {
          type: "string",
          description: "Worktree selector, e.g. id:<repoId>::<path> or name:<displayName>",
        },
      },
      required: ["worktree"],
      additionalProperties: false,
    },
  },
  {
    name: "orca_read",
    description:
      "Read a Grok/Codex TUI pane via orca terminal read (screen buffer, not a full transcript). Pass cursor=nextCursor to page. Response keeps truncated, limited, oldestCursor, nextCursor, latestCursor, returnedLineCount.",
    inputSchema: {
      type: "object",
      properties: {
        terminal: { type: "string", description: "Runtime terminal handle" },
        cursor: {
          type: "string",
          description: "nextCursor from a previous orca_read. Omit for the oldest retained page.",
        },
        limit: {
          type: "integer",
          minimum: 1,
          maximum: 2000,
          description: "Rows to return. Default 200.",
        },
      },
      required: ["terminal"],
      additionalProperties: false,
    },
  },
  {
    name: "orca_send",
    description:
      "Paste text into a live Orca agent pane, then submit it. Paste and Enter are separate so Grok does not treat CR as a newline inside bracketed paste. Confirm with the user first.",
    inputSchema: {
      type: "object",
      properties: {
        terminal: { type: "string" },
        text: { type: "string" },
        interrupt: { type: "boolean" },
      },
      required: ["terminal", "text"],
      additionalProperties: false,
    },
  },
  {
    name: "orca_worker_read",
    description:
      "Read one supervised orchestration Dispatch (orca orchestration worker-read). source=auto uses a hook-reported transcript only when Orca can prove that worker session. Manual Grok/Codex windows have no dispatch id — use orca_read.",
    inputSchema: {
      type: "object",
      properties: {
        dispatch: {
          type: "string",
          description: "Dispatch id from worker-start / dispatch / worker-list, e.g. ctx_…",
        },
        source: {
          type: "string",
          enum: ["auto", "transcript", "terminal"],
          description: "Default auto. transcript fails closed if this is not a proven worker session.",
        },
        cursor: {
          type: "string",
          description: "Opaque cursor from a previous orca_worker_read. Drop it if source_changed.",
        },
        limit: {
          type: "integer",
          minimum: 1,
          maximum: 2000,
          description: "Rows to return. Default 200.",
        },
      },
      required: ["dispatch"],
      additionalProperties: false,
    },
  },
  {
    name: "orca_inbox",
    description:
      "Optional leftover pull file (~/.config/orca-bridge/inbox.jsonl). Done/working status is orca_ps, not this file. Pass mark=<id> to mark one read.",
    inputSchema: {
      type: "object",
      properties: {
        unread_only: {
          type: "boolean",
          description: "Default true. Set false to include already-read items.",
        },
        limit: {
          type: "integer",
          minimum: 1,
          maximum: 200,
          description: "Newest N items after the unread filter. Default 20.",
        },
        mark: {
          type: "string",
          description: "Item id to mark read. Then returns remaining unread.",
        },
      },
      additionalProperties: false,
    },
  },
  {
    name: "orca_gate_list",
    description:
      "List Orca decision gates. Optional run inspects that Run without binding. If no Run is bound, returns an empty list plus a note — not run_required.",
    inputSchema: {
      type: "object",
      properties: {
        status: { type: "string", description: "Optional status filter, e.g. pending" },
        run: {
          type: "string",
          description: "Optional run id. Inspects that Run without binding this terminal.",
        },
      },
      additionalProperties: false,
    },
  },
  {
    name: "orca_gate_resolve",
    description: "Resolve a pending decision gate. Confirm with the user first.",
    inputSchema: {
      type: "object",
      properties: {
        id: { type: "string" },
        resolution: { type: "string" },
      },
      required: ["id", "resolution"],
      additionalProperties: false,
    },
  },
];

const CALL_WAIT_MS = 20000;
const POLL_WAIT_MS = 20000;

function json(status, payload, extra) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "content-type": "application/json",
      "cache-control": "no-store",
      ...(extra || {}),
    },
  });
}

function rpcOk(id, result) {
  return { jsonrpc: "2.0", id, result };
}

function rpcErr(id, code, message) {
  return { jsonrpc: "2.0", id, error: { code, message } };
}

function textResult(text, isError) {
  return { content: [{ type: "text", text }], isError: Boolean(isError) };
}

function bearer(req) {
  const header = req.headers.get("authorization") || "";
  const match = /^Bearer\s+(.+)$/i.exec(header);
  return (match && match[1]) || req.headers.get("x-orca-bridge-token") || "";
}

export class OrcaBridge {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
    this.pending = [];
    this.pollers = [];
    this.waiters = new Map();
  }

  async fetch(request) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";

    if (request.method === "GET" && (path === "/health" || path === "/")) {
      return json(200, { ok: true, name: "orca-bridge", pending: this.pending.length });
    }

    if (path === "/agent/poll" && request.method === "POST") {
      if (!this._agentOk(request)) return json(401, { error: "unauthorized" });
      return this._poll();
    }

    if (path === "/agent/result" && request.method === "POST") {
      if (!this._agentOk(request)) return json(401, { error: "unauthorized" });
      const body = await request.json().catch(() => null);
      if (!body || typeof body.id !== "string") return json(400, { error: "missing id" });
      this._resolve(body.id, {
        content: body.content || [{ type: "text", text: String(body.text || "") }],
        isError: Boolean(body.isError),
      });
      return json(200, { ok: true });
    }

    const mcp = this._mcpPath(path, url);
    if (mcp && (request.method === "POST" || request.method === "GET")) {
      if (!this._mcpOk(request, mcp.token)) return json(401, { error: "unauthorized" });
      if (request.method === "GET") {
        return json(405, { error: "POST JSON-RPC to this URL" });
      }
      return this._mcp(request);
    }

    return json(404, { error: "not found" });
  }

  _mcpPath(path, url) {
    if (path === "/mcp") return { token: url.searchParams.get("token") || "" };
    const tagged = /^\/t\/([^/]+)\/mcp$/.exec(path);
    if (tagged) return { token: decodeURIComponent(tagged[1]) };
    return null;
  }

  _mcpOk(request, pathToken) {
    const expected = this.env.MCP_TOKEN || "";
    if (!expected) return false;
    const got = bearer(request) || pathToken || "";
    return got !== "" && got === expected;
  }

  _agentOk(request) {
    const expected = this.env.AGENT_TOKEN || "";
    if (!expected) return false;
    return bearer(request) === expected;
  }

  async _poll() {
    if (this.pending.length) {
      return json(200, this.pending.shift());
    }
    const job = await new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.pollers = this.pollers.filter((item) => item.resolve !== resolve);
        resolve(null);
      }, POLL_WAIT_MS);
      this.pollers.push({ resolve, timer });
    });
    if (!job) return new Response(null, { status: 204 });
    return json(200, job);
  }

  _flushJob(job) {
    const poller = this.pollers.shift();
    if (poller) {
      clearTimeout(poller.timer);
      poller.resolve(job);
      return true;
    }
    this.pending.push(job);
    return false;
  }

  _resolve(id, result) {
    const waiter = this.waiters.get(id);
    if (!waiter) return;
    clearTimeout(waiter.timer);
    this.waiters.delete(id);
    waiter.resolve(result);
  }

  async _callTool(name, args) {
    const id = crypto.randomUUID();
    const job = { id, name, arguments: args || {} };
    const result = await new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.waiters.delete(id);
        resolve(
          textResult(
            "mac relay timeout: Orca agent on the host Mac is not connected",
            true,
          ),
        );
      }, CALL_WAIT_MS);
      this.waiters.set(id, { resolve, timer });
      this._flushJob(job);
    });
    return result;
  }

  async _mcp(request) {
    const extra = { "Mcp-Session-Id": request.headers.get("mcp-session-id") || crypto.randomUUID() };
    let msg;
    try {
      msg = await request.json();
    } catch (exc) {
      return json(400, rpcErr(null, -32700, `parse error: ${exc}`), extra);
    }
    if (Array.isArray(msg)) {
      const replies = [];
      for (const item of msg) {
        if (item && typeof item === "object") {
          const reply = await this._rpc(item);
          if (reply) replies.push(reply);
        }
      }
      return json(200, replies, extra);
    }
    if (!msg || typeof msg !== "object") {
      return json(400, rpcErr(null, -32600, "invalid request"), extra);
    }
    const reply = await this._rpc(msg);
    if (!reply) return new Response(null, { status: 202, headers: extra });
    return json(200, reply, extra);
  }

  async _rpc(msg) {
    const method = msg.method;
    const id = msg.id;
    if (method == null) return null;
    if (id == null) return null;
    if (method === "initialize") {
      return rpcOk(id, {
        protocolVersion: PROTOCOL_VERSION,
        capabilities: { tools: {} },
        serverInfo: { name: "orca-bridge", version: "0.3.3" },
      });
    }
    if (method === "ping") return rpcOk(id, {});
    if (method === "tools/list") return rpcOk(id, { tools: TOOLS });
    if (method === "tools/call") {
      const params = msg.params || {};
      const name = String(params.name || "");
      const known = TOOLS.some((tool) => tool.name === name);
      if (!known) return rpcOk(id, textResult(`unknown tool: ${name}`, true));
      const result = await this._callTool(name, params.arguments || {});
      return rpcOk(id, result);
    }
    return rpcErr(id, -32601, `method not found: ${method}`);
  }
}

export default {
  async fetch(request, env) {
    const id = env.BRIDGE.idFromName("main");
    return env.BRIDGE.get(id).fetch(request);
  },
};
