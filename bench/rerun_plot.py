"""Static comparison of Lightning's original trial and two revised runs."""
from pathlib import Path

from .figures import BLUE, Chart, INK, LINE, SOFT, TASKS, TEAL, WIDTH

RUNS = (("original", 1, "Original"), ("revised", 1, "Revised 1"), ("revised", 2, "Revised 2"))


def _tile(chart, x, y, row):
    passed = row.get("passed") is True
    done, total = row.get("methods_ok"), row.get("methods_run")
    known = done is not None and total
    label = f"{done}/{total}" if known else "—"
    if passed:
        chart.rect(x, y, 77, 41, TEAL, 5)
        chart.items.append(f'<path d="M{x+11} {y+20} l5 5 9 -10" fill="none" stroke="#fff" '
                           'stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>')
        chart.text(x+48, y+27, label, 18, "#ffffff", True, "middle")
    else:
        chart.rect(x, y, 77, 41, "#f1f5f9", 5)
        chart.text(x+38.5, y+24, label, 18, INK if known else SOFT, False, "middle")
        if known:
            chart.rect(x+10, y+31, 57, 4, "#dce4ef", 2)
            if done:
                chart.rect(x+10, y+31, 57*done/total, 4, BLUE, 2)


def draw(path, rows):
    """Write all six scheduled rows, retaining gaps for missing results."""
    data = {(r["variant"], r["phase"], r["repeat"], r["task"]): r for r in rows}
    chart = Chart(490, "Lightning 30B · Original and revised runs",
                  "Test methods passed out of methods run by task. Green checks mark fully passed tasks. "
                  "Each agent has one original run and two separate revised runs.")
    chart.rect(806, 24, 27, 11, BLUE, 3)
    chart.text(843, 36, "Test pass rate", 17, SOFT)
    chart.rect(1000, 20, 20, 20, TEAL, 4)
    chart.text(1031, 36, "Full task pass", 17, SOFT)
    chart.rect(26, 61, WIDTH-52, 1, LINE)
    for x, label in ((206, "Offline"), (633, "Internet")):
        chart.text(x+204.5, 89, label, 18, BLUE, True, "middle")
        chart.rect(x, 98, 409, 2, LINE)
    chart.text(1140, 89, "Totals", 18, SOFT, True, "middle")
    chart.rect(1060, 98, 154, 2, LINE)
    for x, label in ((26, "Agent"), (105, "Run")):
        chart.text(x, 123, label, 16, SOFT, True)
    for x, label in ((1097, "Tests"), (1178, "Tasks")):
        chart.text(x, 123, label, 16, SOFT, True, "middle")
    columns = [(206 + 83*i + 12*(i//5), task, name) for i, (task, name) in enumerate(TASKS)]
    for x, _, title in columns:
        chart.text(x+38.5, 123, title, 15, SOFT, True, "middle")

    for group, (variant, label) in enumerate((("baseline", "Base"), ("combined", "A + B"))):
        top = 136 + 154*group
        chart.text(26, top+74, label, 20, INK, True)
        chart.rect(89, top+2, 2, 129, LINE)
        for i, (phase, repeat, name) in enumerate(RUNS):
            y = top + 46*i
            chart.text(105, y+27, name, 18, INK, i == 0)
            trials = []
            for x, task, _ in columns:
                row = data.get((variant, phase, repeat, task), {})
                _tile(chart, x, y, row)
                trials.append(row)
            tests = [r for r in trials if r.get("methods_run") and r.get("methods_ok") is not None]
            scored = [r for r in trials if r.get("passed") is not None]
            methods = f"{sum(r['methods_ok'] for r in tests)}/{sum(r['methods_run'] for r in tests)}" if tests else "—"
            wins = sum(r["passed"] for r in scored)
            chart.text(1097, y+27, methods, 18, INK, True, "middle")
            chart.text(1178, y+27, f"{wins}/{len(scored)}" if scored else "—", 20,
                       TEAL if wins else INK, True, "middle")
    chart.rect(26, 279, WIDTH-52, 1, LINE)
    chart.rect(26, 438, WIDTH-52, 1, LINE)
    chart.text(26, 468, "Cells show tests passed / run. Dashes mark missing counts. "
               "Task totals show passes / scored trials.", 17, SOFT)
    chart.write(Path(path))
