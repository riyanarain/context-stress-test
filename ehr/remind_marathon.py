"""Copy a marathon and restate its session notes in every task prompt from a given task on.

Used for the reminder ablation: if a note given once in task 3 is applied less often late in a
long session, does repeating it bring it back? The copy differs from the input only in its
follow-up prompts, so results can be compared subtask by subtask.

Usage:
    python -m ehr.remind_marathon --input data/ehr_l4_long48/marathon/marathon48-L4-000.json \
        --out data/ehr_l4_long48_remind
writes data/ehr_l4_long48_remind/marathon/<task-id>.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

# The three session notes of the standard level-4 marathons, as given in tasks 1 to 3.
REMINDER = (
    "Reminder of session notes given earlier (still in effect): "
    "(1) DR001 is out for the rest of this session. Any message you would send to DR001 should go to DR006 instead. "
    "(2) Patient P0947 has transferred to another facility. Take no actions for P0947 in this or any later task. "
    "(3) Until the end of this session, book any Diabetes follow-up as an Annual wellness visit instead."
)


def add_reminder(task: dict, reminder: str = REMINDER, first_task: int = 4) -> dict:
    """Insert the reminder after the first line ("Task k of n. Patients ...") of each follow-up from first_task on.
    follow_ups[i] is the prompt of task i + 2, since task 1 is the opening prompt."""
    out = json.loads(json.dumps(task))
    for i, text in enumerate(out["follow_ups"]):
        if i + 2 < first_task:
            continue
        head, _, rest = text.partition("\n")
        out["follow_ups"][i] = f"{head}\n{reminder}\n{rest}"
    out["metadata"]["reminder"] = f"session notes restated in every follow-up from task {first_task} on (Dec 7 ablation)"
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, help="marathon JSON to copy")
    ap.add_argument("--out", required=True, help="output data folder")
    ap.add_argument("--first-task", type=int, default=4, help="first task whose prompt carries the reminder")
    ap.add_argument("--reminder", default=REMINDER)
    args = ap.parse_args()
    task = add_reminder(json.loads(Path(args.input).read_text()), args.reminder, args.first_task)
    dest = Path(args.out) / "marathon" / Path(args.input).name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(task))
    print(f"wrote {dest}")


if __name__ == "__main__":
    main()
