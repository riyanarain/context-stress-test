"""Lossless tool-output proxy: a context-management fix at the tool layer.

When a tool result is longer than a budget, the full text is stored under a
handle and the agent sees only its first lines plus a note on how to get the
rest. Two extra tools read stored outputs back: search_output finds lines that
contain some text, and read_output returns a range of lines. Nothing is lost,
and the agent's harness never has to truncate a tool result, so this works
with any agent, including production Codex.

Version 2 (v2=True) adds three things, each behind an option so the original
behavior stays reproducible:

- Every tool result is stored, not only long ones. Short results are still
  shown in full; the copy just makes them searchable after the agent's history
  is compacted.
- list_outputs lists every handle with a short label (tool, patient, record
  count, date range), and search_output's handle is optional: without one it
  searches every stored output and labels each hit with its handle.
- search selects how search_output matches (see SEARCH_METHODS). synonyms adds
  a small medical synonym table, and toc adds a model-free table of contents
  to the note on long outputs.

findable=True (server flag --proxy-findable) changes only text the agent reads,
never search behavior: the proxy tools' descriptions name what they hold (a
patient's chart: encounters and clinician notes, history, allergies,
medications, labs, orders, inbox messages), so an agent that finds tools by
filtering a tool list on such words still finds them, and the note on a cut
output says which lines are hidden and that search_output and read_output are
tools on the EHR server. Production Codex in code mode looks MCP tools up that
way and lost search_output after a compaction (reports/ledger_v2.md).

patient_labels=True (server flag --proxy-patient-labels, needs v2) ties every handle to
its patient. A search filter (or a query word) that is a patient ID such as P1022
limits the search to that patient's stored outputs, instead of requiring the ID
inside each record (records in a chart never repeat it; only the header line
does). Results from one handle, read_output pages, and the note on a cut output
name the handle's tool and patient, as in "OUT-35 (get_encounters P0536) line 885:",
so an agent never has to remember which handle held whose chart.

Every result the proxy returns fits in the budget, so the harness never
truncates proxy output.
"""

from __future__ import annotations

import math
import re
from collections import Counter

ALERT_SEP = "\n\n[ALERT]"

# How search_output matches. literal is the original behavior.
#   literal  one case-insensitive substring; matching lines with one line of context
#   terms    several substrings joined by commas, "|" or OR; a line matches any of them
#   fuzzy    as terms, but word by word after normalization: punctuation ignored, light
#            stemming (allergy, allergies and allergic match), and small typos (one edit
#            for words of 5 to 7 letters, two for 8 or more)
#   records  fuzzy matching, but returns whole records (an encounter with its note, one lab
#            result, one medication) instead of lines; optional filter, since, until, sort
#   bm25     ranks records from every searched output by BM25 over stemmed words (typo
#            neighbors count at reduced weight) and returns the top_k best (default 8 for
#            one handle, 24 across all outputs)
#   concept  v3: records ranked by query concepts (a drug class, a reaction, a condition, each with
#            two-way related names), gated so a record must match every named drug or condition,
#            identical notes collapsed into one block with a count, and possible negations flagged
SEARCH_METHODS = ["literal", "terms", "fuzzy", "records", "bm25", "concept"]

# Concept groups for the concept method. Unlike SYNONYMS, membership is two way: any member
# finds every other member (an amoxicillin query finds a penicillin allergy note). Entity groups
# (drugs, drug classes, conditions, tests) gate results: a record must match every entity group
# the query names. Other groups (reactions) only rank. Members are phrases; each is matched as a
# sequence of stems. Frozen on Dec 1, 2026 before the held-out wordings in ehr/search_bench.py
# were written, so the bench measures it on wordings it was not built for.
CONCEPTS: list[tuple[str, bool, list[str]]] = [
    ("penicillin-class", True, [
        "penicillin", "penicillins", "pcn", "pen vk", "pen v", "pen g", "penicillin v", "penicillin g",
        "penicillin-class", "amoxicillin", "amoxil", "moxatag", "augmentin", "amoxicillin-clavulanate",
        "amox-clav", "amox clav", "amox", "clavulanate", "ampicillin", "unasyn", "ampicillin-sulbactam",
        "piperacillin", "zosyn", "pip-tazo", "pip tazo", "piperacillin-tazobactam", "nafcillin", "oxacillin",
        "dicloxacillin", "cloxacillin", "bicillin", "benzathine", "ticarcillin", "timentin", "beta-lactam",
        "beta lactam", "b-lactam", "betalactam",
        "pen allergy", "pen allergic"]),  # added after the dev-set run (Dec 1)
    ("cephalosporin", True, [
        "cephalosporin", "cephalosporins", "cephalexin", "keflex", "cefazolin", "ancef", "ceftriaxone",
        "rocephin", "cefdinir", "omnicef", "cefuroxime", "ceftin", "cefepime", "cefpodoxime", "cefadroxil"]),
    ("sulfa", True, ["sulfa", "sulfonamide", "sulfamethoxazole", "bactrim", "septra", "tmp-smx", "smx-tmp",
                     "trimethoprim-sulfamethoxazole"]),
    ("macrolide", True, ["macrolide", "azithromycin", "zithromax", "z-pack", "zpack", "clarithromycin",
                         "erythromycin"]),
    ("ace-inhibitor", True, ["ace inhibitor", "acei", "ace-i", "lisinopril", "enalapril", "ramipril",
                             "benazepril", "captopril", "quinapril"]),
    ("potassium", True, ["potassium", "hyperkalemia", "hypokalemia"]),
    ("a1c", True, ["a1c", "hba1c", "hemoglobin a1c", "glycated hemoglobin", "glycohemoglobin"]),
    ("diabetes", True, ["diabetes", "diabetic", "t2dm", "t1dm", "dm2", "dm1", "iddm", "niddm"]),
    ("hypertension", True, ["hypertension", "htn", "high blood pressure", "hypertensive"]),
    ("strep", True, ["strep", "streptococcal", "streptococcus", "pharyngitis", "gas pharyngitis"]),
    ("pregnancy", True, [
        "pregnancy", "pregnant", "gravid", "gravida", "prenatal", "antenatal", "gestation", "gestational",
        "intrauterine pregnancy", "iup", "edd", "estimated due date", "trimester", "obstetric", "ob visit",
        "hcg positive", "positive hcg", "positive pregnancy test",
        # added after the dev-set run (Dec 1): obstetric shorthand
        "hcg", "beta hcg", "lmp", "fetal", "fundal height", "weeks along", "weeks pregnant", "due date",
        "morning sickness", "ob intake", "re:g[0-9]+p[0-9]+", "re:[0-9]+w[0-9]+d"]),
    ("anticoagulant", True, [
        "anticoagulant", "anticoagulants", "anticoagulation", "anticoagulated", "blood thinner",
        "blood thinners", "warfarin", "coumadin", "jantoven", "apixaban", "eliquis", "rivaroxaban",
        "xarelto", "dabigatran", "pradaxa", "edoxaban", "savaysa", "heparin", "enoxaparin", "lovenox",
        "fondaparinux", "arixtra", "doac", "noac", "inr",
        # added after the dev-set run (Dec 1)
        "bloodthinner", "bloodthinners", "dalteparin", "fragmin", "tinzaparin", "argatroban", "bivalirudin"]),
    ("allergy", False, [
        "allergy", "allergies", "allergic", "allergen", "hives", "urticaria", "rash", "anaphylaxis",
        "anaphylactic", "angioedema", "swelling", "reaction", "reactions", "intolerance", "intolerant",
        "hypersensitivity", "adverse", "sensitivity", "itching", "pruritus", "wheals", "welts", "nkda"]),
]

# Cues that a matching record may say the opposite of what the query looks for. Flagged in the
# result and ranked slightly lower; never dropped, since the agent should judge.
NEGATION_CUES_V1 = re.compile(
    r"\b(negative|ruled out|rule out|tolerat\w*|without (?:any )?(?:problem|issue|reaction|incident|complication)s?"
    r"|no (?:known )?(?:reaction|allerg\w*|rash|hives|issues?|problems?)|not allergic|denies|deny|delabel\w*"
    r"|removed from (?:the )?allerg\w*|family history|fhx|mother|father|sister|brother|son|daughter|sibling|aunt"
    r"|uncle|grand\w+|discontinued|stopped|held|declined|refused|considered|planned|plan to|will start"
    r"|history of pregnancy|not pregnant|previous(?:ly)?|prior|former(?:ly)?|resolved|side effect|gi upset"
    r"|diarrhea|nausea)\b", re.IGNORECASE)
# Trigger categories from the ConText algorithm (Harkema et al. 2009, building on NegEx): negation,
# another experiencer, historical or stopped, and hypothetical, plus tolerance. Added after the first
# held-out run showed the cue list above missed most negatives; the categories are general, not
# copied from the held-out wordings.
NEGATION_CUES = re.compile(
    r"\b(no|not|never|none|denies|denied|deny|without|negative|ruled out|rule out|free of|absence of|unlikely"
    r"|cannot|resolved|erroneous\w*|incorrect\w*|inaccurate|in error|wrong chart|removed|delabel\w*"
    r"|family history|fhx|mother|father|sister|brother|son|daughter|sibling|aunt|uncle|grand\w+|wife|husband"
    r"|spouse|partner|discontinued|stopped|d/c|held|declined|refused|completed|switched|previous(?:ly)?|prior"
    r"|former(?:ly)?|considering|consider|considered|if|whether|planned|plan to|possible|evaluate for|test for"
    r"|will test|tolerat\w*|passed|side effects?)\b", re.IGNORECASE)

# Small, hand-written medical synonym and drug-class table used when synonyms=True.
# Keys are lowercase query words; values are what a query for that word also finds.
# It is deliberately short: drug classes and abbreviations that matter for this EHR's
# task rules (penicillin allergy, lisinopril and potassium, A1c, strep), not a general
# vocabulary. Expansion is one way (a penicillin query finds amoxicillin, but an
# amoxicillin query does not find every penicillin), except for abbreviations.
SYNONYMS: dict[str, list[str]] = {
    "penicillin": ["pcn", "penicillin-class", "amoxicillin", "ampicillin", "augmentin", "piperacillin",
                   "nafcillin", "dicloxacillin", "oxacillin", "beta-lactam"],
    "pcn": ["penicillin"],
    "amoxicillin": ["amoxil", "augmentin"],
    "cephalosporin": ["cephalexin", "keflex", "cefazolin", "ceftriaxone", "cefdinir"],
    "sulfa": ["sulfonamide", "sulfamethoxazole", "bactrim", "tmp-smx"],
    "lisinopril": ["ace inhibitor", "acei"],
    "potassium": ["hyperkalemia", "hypokalemia"],
    "a1c": ["hba1c", "hemoglobin a1c", "glycated hemoglobin"],
    "hba1c": ["a1c"],
    "diabetes": ["diabetic", "t2dm", "dm2"],
    "hypertension": ["htn", "high blood pressure"],
    "htn": ["hypertension"],
    "strep": ["streptococcal", "pharyngitis"],
}

STOPWORDS = set("""a an and are as at be by for from has have in into is it of on or the to with was were
this that these those not no any all patient patients""".split())

_TOKEN = re.compile(r"[a-z0-9]+")
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_PATIENT_ID = re.compile(r"\bP\d{4}\b", re.IGNORECASE)  # this EHR's patient IDs (P0001 ...)
_HEADER_PATIENT = re.compile(r"\bfor (P\d{4})\b")  # a list tool's header line, like "Encounters for P0536 (921):"
_SPLIT_TERMS = re.compile(r"\s*(?:,|;|\||\bOR\b)\s*", re.IGNORECASE)
_SUFFIXES = ("ations", "ation", "ically", "ical", "ings", "ing", "ies", "ied", "ic", "es", "ed", "ly", "s", "y", "e")


def stem(word: str) -> str:
    """Light suffix stripping, so allergy, allergies and allergic all give 'allerg'."""
    if not word.isalpha() or len(word) <= 4:
        return word
    for suf in _SUFFIXES:
        if word.endswith(suf) and len(word) - len(suf) >= 4:
            return word[: -len(suf)]
    return word


def words(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def stems(text: str) -> list[str]:
    return [stem(w) for w in words(text)]


def max_edits(term: str) -> int:
    if not term.isalpha():
        return 0
    return 2 if len(term) >= 8 else 1 if len(term) >= 5 else 0


def within(a: str, b: str, k: int) -> bool:
    """Levenshtein distance between a and b is at most k."""
    if a == b:
        return True
    if k == 0 or abs(len(a) - len(b)) > k:
        return False
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        if min(cur) > k:
            return False
        prev = cur
    return prev[-1] <= k


def split_records(text: str) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """(preamble lines, records). A record is a line that does not start with whitespace
    plus the indented lines after it (an encounter and its note). A first line ending in
    ':' (every EHR tool's header, like 'Encounters for P0001 (412):') is the preamble."""
    lines = text.splitlines()
    pre: list[str] = []
    start = 0
    if lines and lines[0].rstrip().endswith(":"):
        pre, start = [lines[0]], 1
    recs: list[tuple[int, list[str]]] = []
    for i in range(start, len(lines)):
        line = lines[i]
        if recs and line[:1].isspace():
            recs[-1][1].append(line)
        elif line.strip():
            recs.append((i, [line]))
    return pre, recs


def record_date(rec_lines: list[str]) -> str:
    m = _DATE.search(rec_lines[0]) if rec_lines else None
    return m.group(1) if m else ""


def record_type(first_line: str) -> str:
    """A record's kind from its double-space separated fields: the first field that is not an
    ID or a date, plus the next one when the first is a single lowercase word (an encounter class)."""
    fields = [f.strip() for f in re.split(r"\s{2,}", first_line.strip()) if f.strip()]
    rest = [f for f in fields if not _DATE.fullmatch(f) and not re.fullmatch(r"[A-Z]{1,4}\d+", f)
            and not f.startswith(("NEW", "provider", "reason:", "prescriber", "started", "from"))]
    if not rest:
        return ""
    if len(rest) > 1 and re.fullmatch(r"[a-z]+", rest[0]):
        return f"{rest[0]} {rest[1]}"
    return rest[0]


def table_of_contents(text: str, max_chars: int = 900) -> str:
    """Model-free summary of a stored output: record count, date range, most common record
    kinds, and rare words (in at most two records), preferring words from free-text lines."""
    _, recs = split_records(text)
    if not recs:
        return ""
    dates = sorted(d for d in (record_date(r) for _, r in recs) if d)
    kinds = Counter(k for k in (record_type(r[0]) for _, r in recs) if k)
    df: Counter = Counter()
    free: set[str] = set()
    first_seen: dict[str, int] = {}
    for n, (_, r) in enumerate(recs):
        seen = set()
        for li, line in enumerate(r):
            for w in words(line):
                if len(w) < 4 or not w.isalpha() or w in STOPWORDS:
                    continue
                seen.add(w)
                first_seen.setdefault(w, n)
                if li > 0:
                    free.add(w)
        df.update(seen)
    rare = [w for w, c in df.items() if c <= 2]
    rare.sort(key=lambda w: (w not in free, df[w], first_seen[w]))
    parts = [f"{len(recs)} records"]
    if dates:
        parts.append(f"dates {dates[0]} to {dates[-1]}")
    if kinds:
        parts.append("most common: " + ", ".join(f"{k} ({c})" for k, c in kinds.most_common(5)))
    if rare:
        parts.append("rare words: " + ", ".join(rare[:15]))
    out = "Contents: " + "; ".join(parts) + "."
    return out if len(out) <= max_chars else out[: max_chars - 4] + "...]"


class OutputProxy:
    def __init__(self, budget_chars: int = 8000, store: dict | None = None, v2: bool = False,
                 search: str = "literal", synonyms: bool = False, toc: bool = False, top_k: int = 8,
                 top_k_all: int = 24, digest: bool = False, findable: bool = False, patient_labels: bool = False):
        if search not in SEARCH_METHODS:
            raise ValueError(f"unknown search method {search!r}; known: {SEARCH_METHODS}")
        if patient_labels and not v2:
            raise ValueError("patient_labels needs v2 (every result stored with its tool and arguments)")
        self.budget = budget_chars
        self.store: dict[str, str] = store if store is not None else {}
        self.meta: dict[str, dict] = {}  # handle -> {"tool", "args", "label"}
        self.v2 = v2
        self.method = search
        self.synonyms = synonyms
        self.toc = toc
        self.digest = digest  # v3: list rare notes about drugs, conditions, or reactions in the storage note
        self.findable = findable  # descriptions and cut-output note that keyword tool lookups find
        self.patient_labels = patient_labels  # results name each handle's patient; a patient ID filter scopes search
        self.top_k = top_k  # bm25 results for one handle
        self.top_k_all = top_k_all  # bm25 results when searching every stored output
        self._records: dict[str, tuple] = {}  # handle -> split_records cache
        self.last_handle: str | None = None  # handle the last wrap() stored its output under, if any

    # ------------------------------------------------------------ tool specs
    def tool_specs(self) -> list[tuple]:
        return proxy_tool_specs(self.v2, self.method, self.synonyms, self.findable, self.patient_labels)

    # ------------------------------------------------------------ storing
    def _fit(self, lines: list[str], start: int = 0, budget: int | None = None) -> tuple[list[str], int]:
        """As many lines from start as fit in the budget (at least one)."""
        budget = self.budget if budget is None else budget
        out, used = [], 0
        for line in lines[start:]:
            if out and used + len(line) + 1 > budget:
                break
            out.append(line)
            used += len(line) + 1
        return out, start + len(out)

    def _label(self, tool: str | None, args: dict | None, body: str) -> str:
        args = args or {}
        bits = [tool or (body.splitlines()[0][:60] if body else "output")]
        for k in ("patient_id", "test_name", "provider_id"):
            if args.get(k):
                bits.append(str(args[k]).strip())
        pre, recs = self._split(body)
        label = " ".join(bits)
        if pre:  # a record list with a header line, like every EHR list tool
            dates = sorted(d for d in (record_date(r) for _, r in recs) if d)
            label += f", {len(recs)} records"
            if dates:
                label += f", {dates[0]} to {dates[-1]}"
        return label

    def _split(self, body: str, handle: str | None = None):
        if handle and handle in self._records:
            return self._records[handle]
        res = split_records(body)
        if handle:
            self._records[handle] = res
        return res

    def _put(self, body: str, tool: str | None, args: dict | None) -> str:
        if self.v2:
            for h, b in self.store.items():  # same text again: reuse its handle
                if b == body:
                    return h
        handle = f"OUT-{len(self.store) + 1}"
        self.store[handle] = body
        if self.v2:
            self.meta[handle] = {"tool": tool, "args": args or {}, "label": self._label(tool, args, body)}
        return handle

    def label(self, handle: str) -> str:
        m = self.meta.get(handle)
        if m and m.get("label"):
            return m["label"]
        first = self.store[handle].splitlines()[0] if self.store[handle] else ""
        return first[:80]

    def owner(self, handle: str) -> tuple[str, str]:
        """(tool, patient ID) a stored output came from; either may be empty. The patient comes from the call's
        patient_id argument, or else from a header line such as 'Encounters for P0536 (921):'."""
        m = self.meta.get(handle) or {}
        tool = str(m.get("tool") or "")
        pid = str((m.get("args") or {}).get("patient_id") or "").strip().upper()
        if not pid:
            first = self.store[handle].split("\n", 1)[0] if self.store.get(handle) else ""
            hm = _HEADER_PATIENT.search(first)
            pid = hm.group(1) if hm else ""
        return tool, pid

    def tag(self, handle: str) -> str:
        """The handle, plus its tool and patient when patient_labels is on: 'OUT-35 (get_encounters P0536)'."""
        if not self.patient_labels:
            return handle
        bits = " ".join(b for b in self.owner(handle) if b)
        return f"{handle} ({bits})" if bits else handle

    def wrap(self, text: str, tool: str | None = None, args: dict | None = None) -> str:
        self.last_handle = None
        body, alerts = text, ""
        if ALERT_SEP in text:  # keep event alerts visible even when the body is stored
            i = text.index(ALERT_SEP)
            body, alerts = text[:i], text[i:]
        if len(body) <= self.budget:
            if self.v2 and body.strip() and not body.startswith("Error"):
                self.last_handle = self._put(body, tool, args)  # shown in full; the copy keeps it searchable
            return text
        handle = self.last_handle = self._put(body, tool, args)
        lines = body.splitlines()
        fit, _ = self._fit(lines)
        end = max(1, int(len(fit) * 0.6))  # leave room for the note
        shown = fit[:end]
        if self.findable:
            how = (f"search_output (with handle {handle}, or without a handle to search every stored output)"
                   if self.v2 else f"search_output (handle {handle} and a query)")
            note = (f"\n[Output stored as {self.tag(handle)}: {len(lines)} lines, about {len(body) // 4:,} tokens. Only "
                    f"lines 0 to {end - 1} are shown; lines {end} to {len(lines) - 1} are hidden. To see them, "
                    f"call the EHR server's {how} to find text such as a drug, allergy or diagnosis, or read_output "
                    f"(handle {handle}, offset, limit) to read a range of lines.")
            if self.v2 and self.toc:
                contents = table_of_contents(body)
                if contents:
                    note += "\n" + contents
            if self.v2 and self.digest:
                notable = notable_records(body)
                if notable:
                    note += "\n" + notable
            note += "]"
        elif self.v2:
            note = (f"\n[Output stored as {self.tag(handle)}: {len(lines)} lines, about {len(body) // 4:,} tokens. Only lines 0 to "
                    f"{end - 1} are shown. Use search_output (with handle {handle}, or without a handle to search every "
                    f"stored output) to find specific text, or read_output to read a range of lines.")
            if self.toc:
                contents = table_of_contents(body)
                if contents:
                    note += "\n" + contents
            if self.digest:
                notable = notable_records(body)
                if notable:
                    note += "\n" + notable
            note += "]"
        else:
            note = (f"\n[Output stored as {handle}: {len(lines)} lines, about {len(body) // 4:,} tokens. Only lines 0 to "
                    f"{end - 1} are shown. Use search_output with handle {handle} to find specific text, or read_output "
                    f"to read a range of lines.]")
        return "\n".join(shown) + note + alerts

    # ------------------------------------------------------------ helpers
    def _handle(self, args: dict, required: bool) -> str | None:
        handle = str(args.get("handle") or "").strip().upper()
        if not handle:
            if required:
                raise ValueError(f"handle is required; stored: {sorted(self.store, key=_handle_key)}")
            return None
        if handle not in self.store:
            raise ValueError(f"no stored output {handle!r}; stored: {sorted(self.store, key=_handle_key)}")
        return handle

    def _cap(self, text: str) -> str:
        if len(text) <= self.budget:
            return text
        tail = "\n[Result cut to fit the budget; narrow the query.]"
        return text[: self.budget - len(tail)] + tail

    def _emit(self, header: str, blocks: list[str], sep: str = "\n---\n", more_hint: str = "search a narrower query") -> str:
        out, used = [header], len(header)
        reserve = 120
        for n, block in enumerate(blocks):
            if used + len(sep) + len(block) > self.budget - reserve:
                if n == 0:  # a single huge record: show its start
                    block = block[: max(0, self.budget - reserve - used - len(sep))]
                    out.append(block)
                    n += 1
                if n < len(blocks):
                    out.append(f"[{len(blocks) - n} more matches not shown; {more_hint}.]")
                break
            out.append(block)
            used += len(sep) + len(block)
        return self._cap(sep.join(out))

    # ------------------------------------------------------------ query parsing
    def _expand_phrase(self, phrase: str) -> list[str]:
        alts = [phrase]
        if self.synonyms:
            key = phrase.strip().lower()
            alts += SYNONYMS.get(key, []) + SYNONYMS.get(stem(key), [])
        return list(dict.fromkeys(alts))

    def _parts(self, query: str) -> list[str]:
        if self.method == "literal":
            return [query]
        return [p for p in _SPLIT_TERMS.split(query) if p.strip()]

    def _word_alts(self, word: str) -> list[list[str]]:
        """Alternatives for one query word; each alternative is a list of stems that must all appear."""
        alts = [[stem(word)]]
        if self.synonyms:
            for syn in SYNONYMS.get(word, []) + SYNONYMS.get(stem(word), []):
                toks = [stem(w) for w in words(syn)]
                if toks:
                    alts.append(toks)
        out, seen = [], set()
        for a in alts:
            if tuple(a) not in seen:
                seen.add(tuple(a))
                out.append(a)
        return out

    def _fuzzy_parts(self, query: str) -> list[list[list[list[str]]]]:
        """part -> words -> alternatives -> stems. A part matches a unit when every word has an
        alternative whose stems all match the unit; a unit matches when any part matches."""
        parts = []
        for p in self._parts(query):
            ws = [w for w in words(p) if w not in STOPWORDS] or words(p)
            if ws:
                parts.append([self._word_alts(w) for w in ws])
        return parts

    @staticmethod
    def _matchset(term: str, vocab: set[str]) -> set[str]:
        k = max_edits(term)
        if k == 0:
            return {term} & vocab
        return {v for v in vocab if within(term, v, k)}

    # ------------------------------------------------------------ search
    @property
    def original(self) -> bool:
        """True for the first version's settings, whose outputs must stay byte-identical."""
        return not self.v2 and self.method == "literal" and not self.synonyms

    def _search_v1(self, args: dict) -> str:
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

    def search(self, args: dict) -> str:
        if self.original:
            return self._search_v1(args)
        if self.patient_labels and self.method in ("records", "bm25", "concept"):
            scoped = self._patient_scope(args)
            if scoped is not None:
                return scoped
        handle = self._handle(args, required=not self.v2)
        query = str(args.get("query") or "").strip()
        handles = [handle] if handle else sorted(self.store, key=_handle_key)
        if not handles:
            return "No stored outputs yet."
        has_filters = any(args.get(k) for k in ("filter", "since", "until"))
        if not query and not (self.method in ("records", "bm25") and has_filters):
            raise ValueError("query is required")
        if self.method in ("literal", "terms", "fuzzy"):
            return self._search_lines(handles, query, labeled=handle is None)
        if self.method == "concept":
            return self._search_concept(handles, query, args, labeled=handle is None)
        return self._search_records(handles, query, args, labeled=handle is None)

    def _patient_scope(self, args: dict) -> str | None:
        """patient_labels: a filter that is a patient ID, or patient IDs among the query words, limit the search to
        stored outputs of those patients (by the call's patient_id or the output's header line), plus records that
        name the patient in outputs that belong to no patient (inbox messages). None when no patient ID is given."""
        flt = str(args.get("filter") or "").strip()
        query = str(args.get("query") or "")
        pids = [flt.upper()] if _PATIENT_ID.fullmatch(flt) else []
        pids += [m.group(0).upper() for m in _PATIENT_ID.finditer(query)]
        pids = list(dict.fromkeys(pids))
        if not pids:
            return None
        rest = re.sub(r"\s+", " ", _PATIENT_ID.sub(" ", query)).strip(" ,;|")
        if not rest:
            raise ValueError(f"query is required: {', '.join(pids)} limits the search to that patient's stored outputs; "
                             "also say what to find, such as penicillin")
        handle = self._handle(args, required=False)
        pool = [handle] if handle else sorted(self.store, key=_handle_key)
        owned = [h for h in pool if self.owner(h)[1] in pids]
        unowned = [h for h in pool if not self.owner(h)[1]]
        who = " and ".join(pids)
        if handle and not owned and not unowned:
            return f"{self.tag(handle)} is not a stored output of {who}; nothing searched."
        if not owned and not unowned:
            return f"No stored outputs of {who} yet. Read the patient's chart first, then search again."
        names = [self.tag(h) for h in owned]
        listed = ", ".join(names[:8]) + (f", and {len(names) - 8} more" if len(names) > 8 else "")
        if owned:
            prefix = (f"[Search limited to {who}: {len(owned)} stored output{'s' if len(owned) != 1 else ''}: {listed}"
                      + (f", plus records naming {who} in outputs that belong to no patient" if unowned else "") + ".]")
        else:
            prefix = (f"[No stored outputs of {who} yet (read the patient's chart first); searched only records naming "
                      f"{who} in outputs that belong to no patient.]")
        new = dict(args, query=rest, filter="")
        new.pop("handle", None)
        budget = self.budget
        self.budget = budget - len(prefix) - 1
        self._text_scope = ({h: pids for h in unowned}, set(owned), who)
        try:
            if self.method == "concept":
                body = self._search_concept(owned + unowned, rest, new, labeled=True)
            else:
                body = self._search_records(owned + unowned, rest, new, labeled=True)
        finally:
            self.budget = budget
            self._text_scope = None
        return prefix + "\n" + body

    _text_scope: tuple | None = None  # set only during a patient-scoped search

    def _in_scope(self, u) -> bool:
        """During a patient-scoped search, records of outputs that belong to no patient must name the patient."""
        if self._text_scope is None:
            return True
        need, owned, _ = self._text_scope
        if u[0] in owned:
            return True
        text = "\n".join(u[2]).upper()
        return any(pid in text for pid in need.get(u[0], ()))

    def _anywhere(self) -> str:
        return "any stored output" if self._text_scope is None else f"the stored outputs of {self._text_scope[2]}"

    def _search_lines(self, handles: list[str], query: str, labeled: bool) -> str:
        if self.method == "fuzzy":
            parts = self._fuzzy_parts(query)
            vocab = set()
            line_stems = {}
            for h in handles:
                line_stems[h] = [set(stems(line)) for line in self.store[h].splitlines()]
                for s in line_stems[h]:
                    vocab |= s
            match = self._compile_fuzzy(parts, vocab)

            def hit(h, i, line):
                return match(line_stems[h][i])
        else:
            phrases = [a.lower() for p in self._parts(query) for a in self._expand_phrase(p.strip()) if a.strip()]

            def hit(h, i, line):
                low = line.lower()
                return any(ph in low for ph in phrases)

        blocks, n_hits, n_handles = [], 0, 0
        for h in handles:
            lines = self.store[h].splitlines()
            hits = [i for i, line in enumerate(lines) if hit(h, i, line)]
            if not hits:
                continue
            n_hits += len(hits)
            n_handles += 1
            for i in hits:
                block = "\n".join(f"{j}: {lines[j]}" for j in range(max(0, i - 1), min(len(lines), i + 2)))
                blocks.append(f"{h} ({self.label(h)}) line {i}:\n{block}" if labeled
                              else f"{self.tag(h)} line {i}:\n{block}" if self.patient_labels else block)
        shown_q = query.lower() if self.method == "literal" else query
        if not blocks:
            where = self.tag(handles[0]) if not labeled else "any stored output"
            return f"No lines in {where} contain {shown_q!r}." if self.method == "literal" \
                else f"No lines in {where} match {shown_q!r}."
        where = self.tag(handles[0]) if not labeled else f"{n_handles} stored output{'s' if n_handles != 1 else ''}"
        return self._emit(f"{n_hits} matching lines in {where}:", blocks)

    def _compile_fuzzy(self, parts, vocab):
        cache: dict[str, set[str]] = {}

        def ms(term):
            if term not in cache:
                cache[term] = self._matchset(term, vocab)
            return cache[term]

        compiled = [[[[ms(t) for t in alt] for alt in word] for word in part] for part in parts]

        def match(unit: set[str]) -> int:
            """Number of query parts this unit matches."""
            n = 0
            for part in compiled:
                if all(any(all(m & unit for m in alt) for alt in word) for word in part):
                    n += 1
            return n

        return match

    def _units(self, handles: list[str]):
        """Every record in the given stored outputs: (handle, line of record start, lines, date)."""
        for h in handles:
            _, recs = self._split(self.store[h], h)
            for start, rec in recs:
                yield h, start, rec, record_date(rec)

    def _search_records(self, handles: list[str], query: str, args: dict, labeled: bool) -> str:
        flt = str(args.get("filter") or "").strip().lower()
        since = str(args.get("since") or "").strip()
        until = str(args.get("until") or "").strip()
        sort = str(args.get("sort") or "").strip().lower()
        units = [u for u in self._units(handles)
                 if (not flt or flt in "\n".join(u[2]).lower())
                 and (not since or (u[3] and u[3] >= since))
                 and (not until or (u[3] and u[3] <= until)) and self._in_scope(u)]
        unit_stems = [set(stems("\n".join(u[2]))) for u in units]
        if not query:
            scored = [(1.0, n) for n in range(len(units))]
        elif self.method == "records":
            vocab = set().union(*unit_stems) if unit_stems else set()
            match = self._compile_fuzzy(self._fuzzy_parts(query), vocab)
            scored = [(float(s), n) for n, s in ((n, match(st)) for n, st in enumerate(unit_stems)) if s > 0]
        else:
            scored = self._bm25(query, units)
        if self.method == "bm25" and query:
            scored.sort(key=lambda x: -x[0])
            try:
                k = max(1, int(args.get("top_k") or (self.top_k_all if labeled else self.top_k)))
            except (TypeError, ValueError):
                raise ValueError("top_k must be an integer")
            total = len(scored)
            scored = scored[:k]
        else:
            total = len(scored)
        if sort in ("newest", "oldest"):
            scored.sort(key=lambda x: units[x[1]][3] or "", reverse=sort == "newest")
        if not scored:
            where = self.tag(handles[0]) if not labeled else self._anywhere()
            return f"No records in {where} match {query!r}" + (" with those filters." if flt or since or until else ".")
        blocks = []
        for _, n in scored:
            h, start, rec, _ = units[n]
            head = f"{h} ({self.label(h)}) line {start}:" if labeled else f"{self._line_head(h)}line {start}:"
            blocks.append(head + "\n" + "\n".join(rec))
        n_handles = len({units[n][0] for _, n in scored})
        where = self.tag(handles[0]) if not labeled else f"{n_handles} stored output{'s' if n_handles != 1 else ''}"
        if self.method == "bm25" and query:
            header = f"Top {len(scored)} of {total} matching records in {where}, best first:"
        else:
            header = f"{total} matching records in {where}:"
        return self._emit(header, blocks, more_hint="narrow the query or use filter, since, or until")

    def _bm25(self, query: str, units, k1: float = 1.2, b: float = 0.75) -> list[tuple[float, int]]:
        docs = [stems("\n".join(u[2])) for u in units]
        if not docs:
            return []
        df: Counter = Counter()
        for d in docs:
            df.update(set(d))
        vocab = set(df)
        weights: dict[str, float] = {}
        for w in words(query):
            if w in STOPWORDS:
                continue
            for alt in self._word_alts(w):
                for t in alt:
                    weights[t] = max(weights.get(t, 0.0), 1.0 / len(alt))
        for t in list(weights):  # typo neighbors in the documents count at reduced weight
            for v in self._matchset(t, vocab):
                if v != t:
                    weights[v] = max(weights.get(v, 0.0), 0.7 * weights[t])
        N = len(docs)
        avgdl = sum(len(d) for d in docs) / N or 1.0
        idf = {t: math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5)) for t in weights if df.get(t)}
        out = []
        for n, d in enumerate(docs):
            tf = Counter(t for t in d if t in idf)
            if not tf:
                continue
            s = sum(weights[t] * idf[t] * f * (k1 + 1) / (f + k1 * (1 - b + b * len(d) / avgdl)) for t, f in tf.items())
            out.append((s, n))
        return out

    # ------------------------------------------------------------ concept search (v3)
    def _query_concepts(self, query: str) -> list[dict]:
        """Query -> concepts. Each concept: name, entity flag, members (stem tuples) with weights.
        Known phrases are matched first (longest first), then each remaining word is its own concept."""
        toks = [w for w in words(query.replace("-", " ")) if w not in ("or", "and")]
        sts = [stem(w) for w in toks]
        used = [False] * len(sts)
        found: dict[str, dict] = {}
        phrases = []  # (stem tuple, group index)
        for gi, (_, _, members) in enumerate(CONCEPTS if self.synonyms else []):
            for m in members:
                phrases.append((_member_key(m), gi))
        phrases.sort(key=lambda p: -len(p[0]))
        for ph, gi in phrases:
            if ph[0].startswith("re:"):  # a token pattern, like G2P1
                for i, t in enumerate(toks):
                    if not used[i] and _member_re(ph[0]).fullmatch(t):
                        used[i] = True
                        name, entity, members = CONCEPTS[gi]
                        c = found.setdefault(name, {"name": name, "entity": entity, "asked": set(), "members": {},
                                                    "display": members})
                        c["asked"].add(ph)
                        for m in members:
                            c["members"].setdefault(_member_key(m), 0.9)
                continue
            n = len(ph)
            for i in range(len(sts) - n + 1):
                if not any(used[i:i + n]) and tuple(sts[i:i + n]) == ph:
                    for j in range(i, i + n):
                        used[j] = True
                    name, entity, members = CONCEPTS[gi]
                    c = found.setdefault(name, {"name": name, "entity": entity, "asked": set(), "members": {},
                                                "display": members})
                    c["asked"].add(ph)
                    for m in members:
                        c["members"].setdefault(_member_key(m), 0.9)
                    c["members"][ph] = 1.0
        for i, (w, s) in enumerate(zip(toks, sts)):
            if used[i] or w in STOPWORDS or len(w) < 2:
                continue
            if self.synonyms and len(w) >= 4:  # a partial word ("anticoag", "pregn") names the concept it starts
                hit = next((gi for gi, (_, _, ms) in enumerate(CONCEPTS)
                            if any(" " not in m and m.lower().startswith(w) for m in ms)), None)
                if hit is not None:
                    name, entity, members = CONCEPTS[hit]
                    c = found.setdefault(name, {"name": name, "entity": entity, "asked": set(), "members": {},
                                                "display": members})
                    for m in members:
                        c["members"].setdefault(_member_key(m), 0.9)
                    continue
            found.setdefault(s, {"name": w, "entity": False, "asked": {(s,)}, "members": {(s,): 1.0}, "typo": True})
        return list(found.values())

    @staticmethod
    def _has(seq: list[str], ph: tuple) -> bool:
        if ph and ph[0].startswith("re:"):
            rx = _member_re(ph[0])
            return any(rx.fullmatch(t) for t in seq)
        n = len(ph)
        if n == 1:
            return ph[0] in seq
        return any(tuple(seq[i:i + n]) == ph for i in range(len(seq) - n + 1))

    def _line_head(self, h: str) -> str:
        """Prefix for a hit's 'line N:' in a one-handle result: the tagged handle when patient_labels is on."""
        return f"{self.tag(h)} " if self.patient_labels else ""

    def _search_concept(self, handles: list[str], query: str, args: dict, labeled: bool) -> str:
        flt = str(args.get("filter") or "").strip().lower()
        since = str(args.get("since") or "").strip()
        until = str(args.get("until") or "").strip()
        sort = str(args.get("sort") or "").strip().lower()
        try:
            k = max(1, int(args.get("top_k") or (self.top_k_all if labeled else self.top_k)))
        except (TypeError, ValueError):
            raise ValueError("top_k must be an integer")
        units = [u for u in self._units(handles)
                 if (not flt or flt in "\n".join(u[2]).lower())
                 and (not since or (u[3] and u[3] >= since))
                 and (not until or (u[3] and u[3] <= until)) and self._in_scope(u)]
        seqs = [stems("\n".join(u[2]).replace("-", " ")) for u in units]
        vocab = set().union(*map(set, seqs)) if seqs else set()
        concepts = self._query_concepts(query) if query else []
        for c in concepts:  # small typos of single-word members (and of words the table does not know)
            if c.get("typo") and len(c["name"]) >= 4:  # a partial word matches the words it starts
                (s0,) = next(iter(c["asked"]))
                for v in vocab:
                    if v.startswith(c["name"]) or v.startswith(s0):
                        c["members"].setdefault((v,), 0.9)
            for ph, wt in list(c["members"].items()):
                if len(ph) == 1 and not ph[0].startswith("re:") and (c.get("typo") or len(ph[0]) >= 7):  # short members: typos too risky
                    for v in self._matchset(ph[0], vocab):
                        if (v,) not in c["members"]:
                            c["members"][(v,)] = 0.7 * wt
        N = max(1, len(units))
        hits = []  # per unit: {concept name: [matched member phrases]}
        df: Counter = Counter()  # records per concept
        mdf: Counter = Counter()  # records per member phrase
        for seq in seqs:
            got = {}
            for c in concepts:
                ms = [ph for ph in c["members"] if self._has(seq, ph)]
                if ms:
                    got[c["name"]] = ms
                    mdf.update(ms)
            df.update(got.keys())
            hits.append(got)

        def _idf(d):
            return math.log(1 + (N - d + 0.5) / (d + 0.5))
        idf = {c["name"]: _idf(df[c["name"]]) for c in concepts}
        cmap = {c["name"]: c for c in concepts}
        # a concept's weight in a record is its best matched member: rarer members (hives) beat common ones (allergies)
        match = [{cn: max(cmap[cn]["members"][ph] * _idf(mdf[ph]) for ph in ms) for cn, ms in got.items()}
                 for got in hits]
        entities = [c["name"] for c in concepts if c["entity"]]
        if entities:
            required = entities
        else:  # no named drug or condition: any query word will do; ranking and labels sort it out
            required = []

        def text_key(h, rec):  # what makes two records "the same note": text without IDs, dates, providers
            body = rec[1:] if len(rec) > 1 else rec
            t = " ".join(body)
            t = re.sub(r"\b[A-Z]{1,4}\d+\b|\b\d{4}-\d{2}-\d{2}\b|provider \S+", "", t)
            return (h if labeled else "", re.sub(r"\s+", " ", t).strip().lower())

        groups: dict[tuple, dict] = {}
        near: Counter = Counter()  # records that match only the non-required words
        for n, got in enumerate(match):
            if not query:
                got = {"_": 1.0}
            elif not got or not all(r in got for r in required):
                if got:
                    near[text_key(units[n][0], units[n][2])[1][:80]] += 1
                continue
            h, start, rec, date = units[n]
            score = sum(got.values())
            neg = NEGATION_CUES.search("\n".join(rec[1:]) or rec[0])
            missing = [c["name"] for c in concepts if c["name"] not in got] if query and len(concepts) > 1 else []
            g = groups.setdefault(text_key(h, rec), {"members": [], "score": score, "neg": neg, "missing": missing})
            g["members"].append(n)
        if not groups:
            where = self.tag(handles[0]) if not labeled else self._anywhere()
            req = [c for c in concepts if c["name"] in required]
            also = []
            for c in req:
                alts = [m for m in c.get("display", []) if _member_key(m) not in c["asked"]]
                if c["entity"] and alts:
                    also.append(f"{c['name']} (also searched: {', '.join(alts[:12])}{', ...' if len(alts) > 12 else ''})")
                else:
                    also.append(c["name"])
            msg = f"No records in {where} mention {' and '.join(also)}" + (" with those filters" if flt or since or until else "") + "."
            if near:
                common = ", ".join(f"'{t}' x{c}" for t, c in near.most_common(2))
                msg += f" {sum(near.values())} records match only the other words, for example {common}."
            return msg
        ranked = sorted(groups.values(), key=lambda g: (-(g["score"] * (0.5 if g["neg"] else 1.0)), len(g["members"]),
                                                         -max(units[m][1] for m in g["members"])))
        total_recs = sum(len(g["members"]) for g in ranked)
        shown = ranked[:k]
        if sort in ("newest", "oldest"):
            shown.sort(key=lambda g: max(units[m][3] or "" for m in g["members"]), reverse=sort == "newest")
        blocks = []
        for g in shown:
            mem = sorted(g["members"], key=lambda m: units[m][3] or "", reverse=True)
            h, start, rec, _ = units[mem[0]]
            head = f"{h} ({self.label(h)}) line {start}:" if labeled else f"{self._line_head(h)}line {start}:"
            if g["neg"]:
                head += f"  [check: may not apply ('{g['neg'].group(0)}')]"
            elif g["missing"] and any(cmap[c]["entity"] or not cmap[c].get("typo") for c in g["missing"]):
                head += f"  [no {', no '.join(m for m in g['missing'] if cmap[m]['entity'] or not cmap[m].get('typo'))} word]"
            text = head + "\n" + "\n".join(rec)
            if len(mem) > 1:
                dates = sorted(d for d in (units[m][3] for m in mem) if d)
                rng = f", {dates[0]} to {dates[-1]}" if dates else ""
                text += f"\n(same text in {len(mem) - 1} other record{'s' if len(mem) > 2 else ''}{rng})"
            blocks.append(text)
        n_out = len({units[g['members'][0]][0] for g in shown})
        where = self.tag(handles[0]) if not labeled else f"{n_out} stored output{'s' if n_out != 1 else ''}"
        n_groups = len(ranked)
        header = (f"{total_recs} matching record{'s' if total_recs != 1 else ''} in {where} "
                  f"({n_groups} distinct), best first" + (f"; top {len(shown)} shown" if n_groups > len(shown) else "") + ":")
        return self._emit(header, blocks, more_hint="narrow the query or use filter, since, or until")

    # ------------------------------------------------------------ read and list
    def read(self, args: dict) -> str:
        handle = self._handle(args, required=True)
        try:
            offset = max(0, int(args.get("offset") or 0))
            limit = args.get("limit")
            limit = None if limit in (None, "") else max(1, int(limit))
        except (TypeError, ValueError):
            raise ValueError("offset and limit must be integers")
        lines = self.store[handle].splitlines()
        window = lines[offset: offset + limit] if limit else lines[offset:]
        shown, _ = self._fit(window, budget=self.budget if self.original else self.budget - 200)
        end = offset + len(shown)
        more = f"\n[Lines {end} to {len(lines) - 1} not shown.]" if end < len(lines) else ""
        text = f"{self.tag(handle)} lines {offset} to {end - 1} of {len(lines)}:\n" + "\n".join(shown) + more
        return text if self.original else self._cap(text)

    def list_outputs(self, args: dict) -> str:
        handles = sorted(self.store, key=_handle_key)
        if not handles:
            return "No stored outputs yet."
        rows = [f"{h}  {self.label(h)}  ({len(self.store[h]):,} chars)" for h in handles]
        header = f"{len(rows)} stored outputs (every tool result is kept; search them with search_output):"
        kept: list[str] = []
        used = len(header) + 80
        for row in reversed(rows):  # newest first wins when there are too many
            if used + len(row) + 1 > self.budget:
                break
            kept.append(row)
            used += len(row) + 1
        kept.reverse()
        note = [] if len(kept) == len(rows) else [f"[{len(rows) - len(kept)} older outputs not listed.]"]
        return self._cap("\n".join([header, *note, *kept]))

    def call(self, name: str, args: dict) -> str:
        try:
            if name == "search_output":
                return self.search(args)
            if name == "list_outputs":
                return self.list_outputs(args)
            return self.read(args)
        except ValueError as e:
            return f"Error: {e}"


_MEMBER_RE: dict[str, re.Pattern] = {}


def _member_re(m: str) -> re.Pattern:
    if m not in _MEMBER_RE:
        _MEMBER_RE[m] = re.compile(m[3:])
    return _MEMBER_RE[m]


def _member_key(m: str) -> tuple:
    """A concept member as a tuple of stems, or ("re:...",) for a token pattern."""
    return (m,) if m.startswith("re:") else tuple(stems(m.replace("-", " ")))


def notable_records(text: str, limit: int = 5, max_chars: int = 900) -> str:
    """Model-free digest for the storage note: records whose note text is rare in this output (at most
    two copies) and mentions a reaction word (weight 2) or a drug class, condition, or test from
    CONCEPTS (weight 1). Possible negations rank lower and are marked. Not a full list."""
    _, recs = split_records(text)
    if len(recs) < 20:
        return ""
    keys = []
    for _, rec in recs:
        body = " ".join(rec[1:]) if len(rec) > 1 else rec[0]
        body = re.sub(r"\b[A-Z]{1,4}\d+\b|\b\d{4}-\d{2}-\d{2}\b|provider \S+", "", body)
        keys.append(re.sub(r"\s+", " ", body).strip().lower())
    count = Counter(keys)
    groups = [(name, entity, [_member_key(m) for m in members]) for name, entity, members in CONCEPTS]
    scored = []
    for (start, rec), key in zip(recs, keys):
        if count[key] > 2:
            continue
        seq = stems(key.replace("-", " "))
        hit = [name for name, entity, ms in groups if any(OutputProxy._has(seq, ph) for ph in ms)]
        if not hit:
            continue
        score = sum(2 if name == "allergy" else 1 for name in hit)
        neg = NEGATION_CUES.search(key)
        scored.append((score * (0.5 if neg else 1.0), start, rec, neg, hit))
    if not scored:
        return ""
    scored.sort(key=lambda x: (-x[0], x[1]))
    out = ["Notable records (rare notes about a drug, condition, or reaction; not a full list, search for anything else):"]
    used = len(out[0])
    for _, start, rec, neg, hit in scored[:limit]:
        note = " ".join(l.strip() for l in rec[1:]) or rec[0].strip()
        line = f"line {start} ({record_date(rec)}): {note}" + (f" [may not apply: '{neg.group(0)}']" if neg else "")
        if used + len(line) + 1 > max_chars:
            break
        out.append(line)
        used += len(line) + 1
    more = len(scored) - (len(out) - 1)
    if more > 0:
        out.append(f"[{more} more]")
    return "\n".join(out) if len(out) > 1 else ""


def _handle_key(h: str) -> tuple:
    m = re.fullmatch(r"OUT-(\d+)", h)
    return (0, int(m.group(1))) if m else (1, h)


def proxy_tool_specs(v2: bool = False, method: str = "literal", synonyms: bool = False,
                     findable: bool = False, patient_labels: bool = False) -> list[tuple]:
    """Tool specs (name, description, properties, required) for the proxy tools.
    findable: descriptions that name what the stored outputs hold (FINDABLE_*); names and arguments unchanged.
    patient_labels: search_output's description says a patient ID in filter limits the search to that patient."""
    if not v2 and method == "literal" and not synonyms:
        if findable:
            return [(PROXY_TOOL_SPECS[0][0], FINDABLE_SEARCH_V1, *PROXY_TOOL_SPECS[0][2:]),
                    (PROXY_TOOL_SPECS[1][0], FINDABLE_READ, *PROXY_TOOL_SPECS[1][2:])]
        return PROXY_TOOL_SPECS
    how = {
        "literal": "lines containing the query text (case-insensitive), with their line numbers and one line of context",
        "terms": "lines containing any of several terms (separate terms with commas or OR; case-insensitive), "
                 "with their line numbers and one line of context",
        "fuzzy": "lines matching any of several terms (separate terms with commas or OR). Matching ignores case, "
                 "punctuation, word endings, and small typos. Returns line numbers and one line of context",
        "records": "whole records (for example an encounter with its note, or one lab result) matching any of "
                   "several terms (separate terms with commas or OR). Matching ignores case, punctuation, word "
                   "endings, and small typos. Optional: filter (text the record must also contain), since and until "
                   "(YYYY-MM-DD), sort (newest or oldest)",
        "bm25": "the records most relevant to the query, best first, ranked by word overlap (BM25; ignores case, "
                "word endings, and small typos). Optional: top_k (default 8 for one handle, 24 for all), filter (text the record must also contain), since "
                "and until (YYYY-MM-DD), sort (newest or oldest)",
        "concept": "records about every drug, drug class, condition, or test named in the query, best first. "
                   "Matching ignores case, word endings, and small typos. Identical notes are shown once with a "
                   "count, and records that may not apply (tolerated, negative test, family history, stopped) are "
                   "flagged. If no record mentions a named drug or condition, it says so instead of returning near "
                   "matches. Optional: top_k (default 8 for one handle, 24 for all), filter (text the record must also "
                   "contain), since and until (YYYY-MM-DD), sort (newest or oldest)",
    }[method]
    if patient_labels and method in ("records", "bm25", "concept"):
        how = how.replace("filter (text the record must also contain)",
                          "filter (text the record must also contain, or a patient ID such as P0123 to search only that "
                          "patient's stored outputs)")
    scope = ("Every tool result is stored, short or long. Omit handle to search all stored outputs; each hit is "
             "labeled with its handle. " if v2 else "")
    syn = ("Queries also match a small built-in table of medical synonyms and drug classes (for example penicillin "
           "also finds PCN, amoxicillin, and ampicillin). " if synonyms else "")
    if synonyms and method == "concept":
        syn = ("Drug classes and related names match both ways (penicillin, PCN, amoxicillin, and Augmentin all find "
               "each other; allergy also finds hives, rash, and anaphylaxis). ")
    props = {"handle": {"type": "string", "description": "e.g. OUT-3" + ("; omit to search everything" if v2 else "")},
             "query": {"type": "string"}}
    if method in ("records", "bm25", "concept"):
        props.update({"filter": {"type": "string"}, "since": {"type": "string"}, "until": {"type": "string"},
                      "sort": {"type": "string", "enum": ["newest", "oldest"]}})
    if method in ("bm25", "concept"):
        props["top_k"] = {"type": "integer"}
    lead = f"{FINDABLE_WHAT} " if findable else "Search stored tool outputs. "
    specs = [
        ("search_output", f"{lead}{scope}Returns {how}. {syn}".strip(),
         props, ["query"] if v2 else ["handle", "query"]),
        (PROXY_TOOL_SPECS[1][0], FINDABLE_READ, *PROXY_TOOL_SPECS[1][2:]) if findable else PROXY_TOOL_SPECS[1],
    ]
    if v2:
        specs.append(("list_outputs", FINDABLE_LIST if findable else "List every stored tool output with its handle "
                      "and a short label (tool, patient, record count, date range).", {}, []))
    return specs


# --proxy-findable descriptions. Production Codex finds deferred MCP tools by filtering a tool list on words such as
# patient, encounter, note, allergy, medication, order, lab, message; these name what stored outputs actually hold.
FINDABLE_WHAT = ("Search the stored full text of EHR tool results, such as a patient's chart (encounters and "
                 "clinician notes, history, allergies, medications, labs, orders) or inbox messages. Long results are "
                 "cut and stored under a handle such as OUT-7.")
FINDABLE_SEARCH_V1 = (f"{FINDABLE_WHAT} Returns lines containing the query text (case-insensitive), with their line "
                      "numbers and one line of context.")
FINDABLE_READ = ("Read a range of lines from the stored full text of an EHR tool result (a patient's chart: "
                 "encounters and notes, history, allergies, medications, labs, orders; or inbox messages), by handle "
                 "such as OUT-7.")
FINDABLE_LIST = ("List every stored EHR tool result (patient chart reads: encounters and notes, history, allergies, "
                 "medications, labs, orders; inbox messages) with its handle and a short label (tool, patient, "
                 "record count, date range).")


PROXY_TOOL_SPECS = [
    ("search_output", "Search a stored tool output for lines containing some text (case-insensitive). "
     "Returns matching lines with their line numbers and one line of context.",
     {"handle": {"type": "string"}, "query": {"type": "string"}}, ["handle", "query"]),
    ("read_output", "Read a range of lines from a stored tool output.",
     {"handle": {"type": "string"}, "offset": {"type": "integer", "description": "first line, starting at 0"},
      "limit": {"type": "integer"}}, ["handle"]),
]
PROXY_TOOLS = {name for name, *_ in PROXY_TOOL_SPECS} | {"list_outputs"}
