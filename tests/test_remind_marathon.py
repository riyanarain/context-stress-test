from ehr.remind_marathon import REMINDER, add_reminder


def test_reminder_goes_after_the_first_line_from_task_4_on():
    task = {"follow_ups": [f"Task {k} of 6. Patients for this task: P1.\nDo the thing." for k in range(2, 7)], "metadata": {}}
    out = add_reminder(task)
    assert out["follow_ups"][:2] == task["follow_ups"][:2]  # tasks 2 and 3 are unchanged
    for k, text in zip(range(4, 7), out["follow_ups"][2:]):
        assert text == f"Task {k} of 6. Patients for this task: P1.\n{REMINDER}\nDo the thing."
    assert task["metadata"] == {} and "reminder" in out["metadata"]  # the input is not modified
