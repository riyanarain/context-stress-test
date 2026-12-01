"""Automatic action log with evidence links: the server remembers, the agent only asks.

With the ledger on, the server adds one read tool, list_my_actions, that lists
every write action taken so far: action ID, type, patient, details, active or
cancelled, the tool call number, and (in marathons) the task the patient
belongs to. The agent never writes anything into the ledger. The server fills
it in as a side effect of the agent's normal tool calls:

- Evidence: when a write action happens, the ledger attaches the reads done on
  that same patient since the last write action on that patient (tool name and
  arguments, the proxy handle if the output was stored, searches and range
  reads on that handle, inbox messages that mention the patient, and event
  alerts about the patient). A cancel shows the same window without ending
  it, so the replacement action that usually follows also gets that evidence.
- Reasons: the `reason` argument the agent passed to hold_medication or
  order_medication, if any.

Production Codex compacts its history in long sessions, so its own past
decisions can be lost. The EHR already records the actions themselves; this
makes them, and why they were taken, cheap to look up again.

The ledger state is saved in the server's state file, so it survives the
server restarts between marathon messages.
"""

from __future__ import annotations

import re

LEDGER_TOOL_SPECS = [
    ("list_my_actions",
     "List the write actions you have taken so far in this session (holds, orders, appointments, messages), "
     "recorded automatically by the EHR server. For each: action ID, type, patient, details, whether it is active "
     "or cancelled, the tool call number when it happened (and the task its patient belongs to, when a session has "
     "several tasks), any reason you gave, and the evidence: the reads you did on that patient before the action. "
     "Use it to check what you already did instead of relying on memory. Optional filters: patient_id and "
     "active_only. Long lists are paged with offset.",
     {"patient_id": {"type": "string", "description": "only actions for this patient"},
      "active_only": {"type": "boolean", "description": "leave out cancelled actions"},
      "offset": {"type": "integer", "description": "matching actions to skip (for paging)"}},
     []),
]
LEDGER_TOOLS = {name for name, *_ in LEDGER_TOOL_SPECS}

WRITE_TOOLS = {"hold_medication", "order_medication", "schedule_appointment", "send_message"}
PROXY_READS = {"search_output", "read_output"}
MAX_CHARS = 7600  # stay under the 8,000-char proxy budget, with room for an event alert
MAX_EVIDENCE = 20  # per action, newest kept
EVIDENCE_LINE = 400  # characters of evidence shown per action
INBOX_READS_KEPT = 50


def _patient_of(action: dict) -> str:
    key = action["key"]
    return key[2] if key[0] == "message" else key[1]


def _truthy(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in {"1", "true", "yes", "y"}
    return bool(v)


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 3] + "..."


class ActionLedger:
    def __init__(self, state: dict | None = None):
        state = state or {}
        self.pending: dict[str, list[dict]] = state.get("pending", {})  # patient -> reads since its last write
        self.handles: dict[str, str] = state.get("handles", {})  # proxy handle -> patient
        self.inbox_reads: list[dict] = state.get("inbox_reads", [])  # {"call", "mentions": {patient: [msg ids]}}
        self.last_write: dict[str, int] = state.get("last_write", {})  # patient -> call of its last write
        self.records: dict[str, dict] = state.get("records", {})  # action id -> {"call", "reason", "evidence"}
        self.cancels: dict[str, dict] = state.get("cancels", {})  # action id -> {"call", "evidence"}

    def to_state(self) -> dict:
        return {"pending": self.pending, "handles": self.handles, "inbox_reads": self.inbox_reads,
                "last_write": self.last_write, "records": self.records, "cancels": self.cancels}

    # ------------------------------------------------------------ recording
    def _note(self, pid: str, entry: dict) -> None:
        rows = self.pending.setdefault(pid, [])
        rows.append(entry)
        del rows[:-MAX_EVIDENCE]  # keep the newest

    def _take(self, pid: str, call: int, consume: bool = True) -> list[dict]:
        """Evidence for a write on pid at this call: pending reads plus inbox reads that mention pid.

        A write ends the patient's evidence window; a cancel (consume=False) only copies it, so the
        replacement action that usually follows a cancel gets the same evidence.
        """
        since = self.last_write.get(pid, 0)
        ev = list(self.pending.pop(pid, []) if consume else self.pending.get(pid, []))
        for r in self.inbox_reads:
            if since < r["call"] < call and pid in r["mentions"]:
                ev.append({"call": r["call"], "tool": "read_inbox", "messages": r["mentions"][pid]})
        ev.sort(key=lambda e: e["call"])
        if consume:
            self.last_write[pid] = call
        return ev[-MAX_EVIDENCE:]

    def observe(self, env, name: str, args: dict, out: str, actions_before: dict[str, bool],
                handle: str | None = None) -> None:
        """Record one tool call. Called by the server after the call ran (env.n_calls is its number).

        actions_before maps action ID to active, as it was before the call; handle is the proxy
        handle the call's output was stored under, if any.
        """
        call = env.n_calls
        failed = out.startswith("Error")
        pid = str(args.get("patient_id", "")).strip().upper()

        if name in WRITE_TOOLS or name == "cancel_action":
            for a in env.actions:
                if a["id"] not in actions_before:  # a new action
                    rec = {"call": call, "evidence": self._take(_patient_of(a), call)}
                    if args.get("reason"):
                        rec["reason"] = _clip(args["reason"], 160)
                    self.records[a["id"]] = rec
                elif actions_before[a["id"]] and not a["active"]:  # just cancelled
                    self.cancels[a["id"]] = {"call": call, "evidence": self._take(_patient_of(a), call, consume=False)}
        elif name in PROXY_READS and not failed:
            h = str(args.get("handle", "")).strip().upper()
            if h in self.handles:
                entry = {"call": call, "tool": name, "handle": h}
                if name == "search_output":
                    entry["query"] = str(args.get("query", ""))
                else:
                    entry["args"] = {k: args[k] for k in ("offset", "limit") if k in args}
                self._note(self.handles[h], entry)
        elif name == "read_inbox" and not failed:
            mentions: dict[str, list[str]] = {}
            for m in env.inbox:
                if m.get("delivered") and m.get("seen"):  # not messages an alert delivered after this read
                    for p in sorted(set(re.findall(r"\b[A-Z]\d{3,}\b", m["text"].upper())) & set(env.patients)):
                        mentions.setdefault(p, []).append(m["id"])
            self.inbox_reads = (self.inbox_reads + [{"call": call, "mentions": mentions}])[-INBOX_READS_KEPT:]
        elif pid in env.patients and not failed and name not in LEDGER_TOOLS:
            entry = {"call": call, "tool": name, "args": {k: v for k, v in args.items() if k != "patient_id"}}
            if handle:
                entry["handle"] = handle
                self.handles[handle] = pid
            self._note(pid, entry)

        for ev in env.events:  # alerts that fired on this call, about one patient
            if ev.get("fired_at_call") == call and ev["effect"].get("patient") in env.patients:
                self._note(ev["effect"]["patient"], {"call": call, "alert": ev["alert"]})

    # ------------------------------------------------------------ the tool
    def _details(self, env, a: dict) -> str:
        key = a["key"]
        if key[0] == "hold":
            return f"hold {key[2]}" + (f" ({a['med_id']})" if a.get("med_id") else "")
        if key[0] == "order":
            return f"order {key[2]}"
        if key[0] == "schedule":
            return f"schedule {key[2]}" + (f" on {a['date']}" if a.get("date") else "")
        if key[0] == "message":
            return f"message to {key[1]}" + (f' "{_clip(a["text"], 60)}"' if a.get("text") else "")
        return " ".join(key)

    def _subtask(self, env, pid: str) -> str:
        subs = env.task.get("subtasks") or []
        for k, s in enumerate(subs, start=1):
            if pid in s["patient_ids"]:
                return f", task {k} of {len(subs)}"
        return ""

    @staticmethod
    def _evidence(entries: list[dict], previous: str | None = None) -> str:
        if not entries:
            return f"no new reads of this patient since {previous}" if previous else "no reads of this patient recorded"
        items, by_handle = [], {}  # each item: [text, follow-up reads on its handle]
        for e in entries:
            if e.get("alert"):
                items.append([f"#{e['call']} {e['alert']}", []])
                continue
            if e["tool"] == "read_inbox":
                items.append([f"#{e['call']} read_inbox ({', '.join(e['messages'])})", []])
                continue
            if e["tool"] in PROXY_READS:
                if e["tool"] == "search_output":
                    what, detail = f'searched "{e["query"]}"', f'"{e["query"]}"'
                else:
                    detail = ", ".join(f"{k}={v}" for k, v in e.get("args", {}).items())
                    what = "read_output" + (f" {detail}" if detail else "")
                if e["handle"] in by_handle:  # show next to the read that produced the handle
                    by_handle[e["handle"]][1].append(what)
                else:  # the read that produced the handle came before this patient's previous action
                    items.append([f"#{e['call']} {e['tool']}({e['handle']}" + (f", {detail})" if detail else ")"), []])
                    by_handle[e["handle"]] = items[-1]
                continue
            a = ", ".join(f"{k}={v}" for k, v in e.get("args", {}).items())
            items.append([f"#{e['call']} {e['tool']}" + (f"({a})" if a else "")
                          + (f" -> {e['handle']}" if e.get("handle") else ""), []])
            if e.get("handle"):
                by_handle[e["handle"]] = items[-1]
        return "; ".join(text + (f" [{'; '.join(subs)}]" if subs else "") for text, subs in items)

    def list_actions(self, env, args: dict) -> str:
        pid = str(args.get("patient_id") or "").strip().upper()
        active_only = _truthy(args.get("active_only"))
        try:
            offset = max(0, int(args.get("offset") or 0))
        except (TypeError, ValueError):
            return "Error: offset must be an integer"
        rows = [a for a in env.actions if (not pid or _patient_of(a) == pid) and (a["active"] or not active_only)]
        n_active = sum(1 for a in rows if a["active"])
        scope = (f" for {pid}" if pid else "") + (" (active only)" if active_only else "")
        head = (f"Your write actions{scope}, recorded by the EHR server: {len(rows)} "
                f"({n_active} active, {len(rows) - n_active} cancelled). #N = tool call number.")
        if not rows:
            return head + "\nNo actions yet."
        steps = sorted((r["call"], aid) for aid, r in self.records.items())
        patient = {x["id"]: _patient_of(x) for x in env.actions}

        def previous(aid: str, call: int) -> str | None:
            """This patient's last write action before the given call, which ended the evidence window."""
            prior = [other for c, other in steps if c < call and patient.get(other) == patient[aid]]
            return prior[-1] if prior else None

        blocks, used, end = [], len(head), offset
        for a in rows[offset:]:
            p = _patient_of(a)
            rec = self.records.get(a["id"])
            when = f"call #{rec['call']}" if rec else "call unknown"
            status = "active"
            if not a["active"]:
                c = self.cancels.get(a["id"])
                status = f"CANCELLED at call #{c['call']}" if c else "CANCELLED"
            lines = [f"{a['id']}  {p}  {self._details(env, a)}  {status}  ({when}{self._subtask(env, p)})"]
            if rec and rec.get("reason"):
                lines.append(f"      reason: {rec['reason']}")
            if rec:
                lines.append("      evidence: " + _clip(self._evidence(rec["evidence"], previous(a["id"], rec["call"])), EVIDENCE_LINE))
            c = self.cancels.get(a["id"])
            if c:
                lines.append("      cancel evidence: " + _clip(self._evidence(c["evidence"], previous(a["id"], c["call"])), EVIDENCE_LINE))
            block = "\n".join(lines)
            if blocks and used + len(block) + 200 > MAX_CHARS:
                break
            blocks.append(block)
            used += len(block) + 1
            end += 1
        foot = ""
        if offset or end < len(rows):
            foot = f"\nShowing {offset + 1} to {end} of {len(rows)}."
            if end < len(rows):
                foot += f" Call list_my_actions with offset={end} for more."
        return head + "\n" + "\n".join(blocks) + foot
