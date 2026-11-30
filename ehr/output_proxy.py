"""Lossless tool-output proxy: a context-management fix at the tool layer.

When a tool result is longer than a budget, the full text is stored under a
handle and the agent sees only its first lines plus a note on how to get the
rest. Two extra tools read stored outputs back: search_output finds lines that
contain some text, and read_output returns a range of lines. Nothing is lost,
and the agent's harness never has to truncate a tool result, so this works
with any agent, including production Codex.
"""

from __future__ import annotations

PROXY_TOOL_SPECS = [
    ("search_output", "Search a stored tool output for lines containing some text (case-insensitive). "
     "Returns matching lines with their line numbers and one line of context.",
     {"handle": {"type": "string"}, "query": {"type": "string"}}, ["handle", "query"]),
    ("read_output", "Read a range of lines from a stored tool output.",
     {"handle": {"type": "string"}, "offset": {"type": "integer", "description": "first line, starting at 0"},
      "limit": {"type": "integer"}}, ["handle"]),
]
PROXY_TOOLS = {name for name, *_ in PROXY_TOOL_SPECS}
ALERT_SEP = "\n\n[ALERT]"


class OutputProxy:
    def __init__(self, budget_chars: int = 8000, store: dict | None = None):
        self.budget = budget_chars
        self.store: dict[str, str] = store if store is not None else {}

    def _fit(self, lines: list[str], start: int = 0) -> tuple[list[str], int]:
        """As many lines from start as fit in the budget (at least one)."""
        out, used = [], 0
        for line in lines[start:]:
            if out and used + len(line) + 1 > self.budget:
                break
            out.append(line)
            used += len(line) + 1
        return out, start + len(out)

    def wrap(self, text: str) -> str:
        body, alerts = text, ""
        if ALERT_SEP in text:  # keep event alerts visible even when the body is stored
            i = text.index(ALERT_SEP)
            body, alerts = text[:i], text[i:]
        if len(body) <= self.budget:
            return text
        handle = f"OUT-{len(self.store) + 1}"
        self.store[handle] = body
        lines = body.splitlines()
        fit, _ = self._fit(lines)
        end = max(1, int(len(fit) * 0.6))  # leave room for the note
        shown = fit[:end]
        note = (f"\n[Output stored as {handle}: {len(lines)} lines, about {len(body) // 4:,} tokens. Only lines 0 to "
                f"{end - 1} are shown. Use search_output with handle {handle} to find specific text, or read_output "
                f"to read a range of lines.]")
        return "\n".join(shown) + note + alerts

    def search(self, args: dict) -> str:
        handle = str(args.get("handle", "")).strip().upper()
        query = str(args.get("query", "")).strip().lower()
        if handle not in self.store:
            raise ValueError(f"no stored output {handle!r}; stored: {sorted(self.store)}")
        if not query:
            raise ValueError("query is required")
        lines = self.store[handle].splitlines()
        hits = [i for i, line in enumerate(lines) if query in line.lower()]
        if not hits:
            return f"No lines in {handle} contain {query!r}."
        out, used = [f"{len(hits)} matching lines in {handle}:"], 0
        for i in hits:
            block = [f"{j}: {lines[j]}" for j in range(max(0, i - 1), min(len(lines), i + 2))]
            text = "\n".join(block)
            if used + len(text) > self.budget:
                out.append(f"[{len(hits) - (len(out) - 1)} more matches not shown; search a narrower query.]")
                break
            out.append(text)
            used += len(text)
        return "\n---\n".join(out)

    def read(self, args: dict) -> str:
        handle = str(args.get("handle", "")).strip().upper()
        if handle not in self.store:
            raise ValueError(f"no stored output {handle!r}; stored: {sorted(self.store)}")
        try:
            offset = max(0, int(args.get("offset") or 0))
            limit = args.get("limit")
            limit = None if limit in (None, "") else max(1, int(limit))
        except (TypeError, ValueError):
            raise ValueError("offset and limit must be integers")
        lines = self.store[handle].splitlines()
        window = lines[offset: offset + limit] if limit else lines[offset:]
        shown, _ = self._fit(window)
        end = offset + len(shown)
        more = f"\n[Lines {end} to {len(lines) - 1} not shown.]" if end < len(lines) else ""
        return f"{handle} lines {offset} to {end - 1} of {len(lines)}:\n" + "\n".join(shown) + more

    def call(self, name: str, args: dict) -> str:
        try:
            return self.search(args) if name == "search_output" else self.read(args)
        except ValueError as e:
            return f"Error: {e}"
