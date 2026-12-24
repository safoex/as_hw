"""Per-model 2 × 2 usage matrices with linear, outlier-resistant color ranges."""
import csv
from html import escape
from statistics import median, quantiles

from .figures import Chart, INK, SOFT, LINE, NAMES, TASKS
from .study import ARMS, MODELS, write_csv

FIELDS = ("reported_input_tokens", "reported_cache_tokens", "reported_output_tokens", "agent_s")
COLUMNS = ("input_tokens", "cached_tokens", "output_tokens", "seconds")
TITLES = ("Input", "Cached", "Output", "Time")
LABELS = ("Nemotron 3.5 Lightning 30B", "Nemotron 3.5 Super VL 120B")
RAMP = ("eff6fa", "c6e4ec", "80bfce", "3892ad", "23587f", "162e56")
AMBER = "#ffe1aa"
BROWN = "#843901"


def fit(values):
    data = [v for v in values if v is not None]
    if not data:
        return dict(n=0, q1=None, median=None, q3=None, low_fence=None, high_fence=None,
                    minimum=None, maximum=None, n_outliers=0)
    if len(data) == 1:
        q1 = q3 = data[0]
    else:
        q1, _, q3 = quantiles(data, n=4, method="inclusive")
    margin = 1.5 * (q3 - q1)
    lo, hi = q1 - margin, q3 + margin
    retained = [v for v in data if lo <= v <= hi]
    return dict(n=len(data), q1=q1, median=median(data), q3=q3, low_fence=lo, high_fence=hi,
                minimum=min(retained), maximum=max(retained), n_outliers=len(data) - len(retained))


def scale(value, stats):
    if value is None or not stats["n"]:
        return None, "missing"
    if value < stats["low_fence"]:
        return None, "low"
    if value > stats["high_fence"]:
        return None, "high"
    lo, hi = stats["minimum"], stats["maximum"]
    if lo == hi:
        return 0.5, ""
    return min(1.0, max(0.0, (value-lo)/(hi-lo))), ""


def fit_models(rows):
    return {(model, key): fit(r[key] for r in rows if r["model"] == model)
            for model in MODELS for key in FIELDS}


def _colors(t):
    step = t * (len(RAMP)-1)
    index = min(int(step), len(RAMP)-2)
    a, b = [bytes.fromhex(code) for code in RAMP[index:index+2]]
    rgb = [round(start + (end-start)*(step-index)) for start, end in zip(a, b)]
    luminance = sum(factor * (v/3294.6 if v < 11 else ((v/255+0.055)/1.055)**2.4)
                    for factor, v in zip((0.2126, 0.7152, 0.0722), rgb))
    return "#" + bytes(rgb).hex(), "#ffffff" if luminance < 0.18 else "#071628"


def _short(v, seconds=False):
    if v is None:
        return "—"
    if seconds:
        return f"{v:.0f}s"
    if v >= 1_000_000:
        return f"{v/1_000_000:.1f}m"
    if v >= 10000:
        return f"{v/1000:.0f}k"
    if v >= 1000:
        return f"{v/1000:.1f}k"
    return str(v)


def _tile(g, x, y, metric, value, stats):
    t, flag = scale(value, stats)
    if flag == "missing":
        bg, ink = "#f3f5f7", SOFT
    elif flag:
        bg, ink = AMBER, BROWN
    else:
        bg, ink = _colors(t)
    info = f"{TITLES[metric]} {value if value is not None else 'unavailable'}"
    if flag in ("high", "low"):
        info += f" ({flag} outlier)"
    g.items.append(f'<g><title>{escape(info)}</title>')
    g.rect(x, y, 57, 36, bg, 3)
    if flag in ("high", "low"):
        corner = f"M{x+47} {y}h10v10z" if flag == "high" else f"M{x} {y+26}v10h10z"
        g.items.append(f'<path d="{corner}" fill="{BROWN}"/>')
    label = _short(value, metric == 3)
    g.text(x+28.5, y+24, label, 17 if len(label) >= 5 else 18, ink, True, "middle")
    g.items.append("</g>")


def _plot(path, rows, model, title, stats):
    selected = {(r["variant"], r["task"]): r for r in rows if r["model"] == model}
    g = Chart(1145, title, "Rows are agent implementations, columns are tasks. Each group shows "
              "input and cached tokens above output tokens and seconds. Amber values lie outside "
              "the Tukey fences and do not influence the linear color scale.", width=1520)
    g.text(26, 78, "Reported tokens and elapsed agent time", 21, SOFT)
    for i, label in enumerate(TITLES):
        x, y = 603+110*(i % 2), 14+37*(i//2)
        g.rect(x, y, 107, 34, "#e1eff5", 3)
        g.text(x+53, y+24, label, 19, INK, True, "middle")
    g.text(880, 41, "Low", 19, SOFT)
    for idx in range(90):
        g.rect(931+idx*2.7, 24, 2.85, 19, _colors(idx/89)[0])
    g.text(1184, 41, "High", 19, SOFT)
    g.rect(1260, 18, 30, 30, AMBER, 3)
    g.items.append(f'<path d="M1280 18h10v10z" fill="{BROWN}"/>')
    g.text(1301, 41, "Outlier", 20, BROWN, True)
    g.text(880, 78, "Each metric uses one scale across all 100 trials.", 19, SOFT)
    g.rect(26, 103, 1468, 1, LINE)
    for i, name in enumerate(("Offline", "Internet")):
        x = 225+642*i
        g.text(x+306, 135, name, 21, SOFT, True, "middle")
        g.rect(x, 145, 612, 2, LINE)
    g.text(29, 180, "Exp.", 18, SOFT, True)
    g.text(88, 180, "Agent", 18, SOFT, True)
    positions = [225 + i*124 + (i//5)*22 for i in range(len(TASKS))]
    for x, (_, name) in zip(positions, TASKS):
        g.text(x+58, 180, name, 19, INK, True, "middle")
    for idx, arm in enumerate(ARMS):
        y = 196+idx*84
        if idx % 2:
            g.rect(16, y-5, 1475, 84, "#f7f9fb")
        g.text(51, y+44, ARMS[arm][0], 19, SOFT, True, "middle")
        g.text(88, y+44, NAMES[idx], 20, INK, True)
        for x, (task, _) in zip(positions, TASKS):
            row = selected[arm, task]
            for i, key in enumerate(FIELDS):
                _tile(g, x+59*(i%2), y+38*(i//2), i, row[key], stats[model, key])
            if row["unmetered_events"]:
                g.items.append(f'<circle cx="{x+58}" cy="{y+37}" r="5" fill="#141826" '
                               'stroke="#fff" stroke-width="1.5"/>')
    g.rect(26, 1045, 1468, 1, LINE)
    g.text(26, 1082, "Inlier ranges", 20, INK, True)
    for i, key in enumerate(FIELDS):
        group = stats[model, key]
        lo, hi = (_short(group[k], i == 3) for k in ("minimum", "maximum"))
        g.text(225+i*321, 1082, f"{TITLES[i]}   {lo} – {hi}", 20, INK)
    count = sum(stats[model, key]["n_outliers"] for key in FIELDS)
    g.text(26, 1123, f"{count} outlying values excluded from color ranges only. Input includes cache hits. "
           "A center dot marks incomplete usage reporting.", 19, SOFT)
    g.write(path)


def export(rows, assets, details):
    """The numeric CSV retains the original quantities, even for excluded points."""
    details.mkdir(parents=True, exist_ok=True)
    stats = fit_models(rows)
    scales = [dict(model=m, metric=metric, **stats[m, k]) for m in MODELS
              for k, metric in zip(FIELDS, COLUMNS)]
    numeric, outliers = [], []
    for r in rows:
        meta = {key: r[key] for key in ("experiment", "features", "variant", "model", "suite", "task")}
        cell = {**meta, "status": r["status"], "passed": r["passed"],
                "unmetered_events": r["unmetered_events"],
                **{name: r[key] for key, name in zip(FIELDS, COLUMNS)}}
        for key, metric in zip(FIELDS, COLUMNS):
            group = stats[r["model"], key]
            scaled, flag = scale(r[key], group)
            cell[metric + "_scale"] = scaled
            cell[metric + "_flag"] = flag
            if flag in ("high", "low"):
                outliers.append({**meta, "metric": metric, "value": r[key], "flag": flag,
                                 "low_fence": group["low_fence"], "high_fence": group["high_fence"],
                                 "trace": r["trace"]})
        numeric.append({**cell, "trace": r["trace"]})
    write_csv(details / "metrics.csv", numeric)
    write_csv(details / "scales.csv", scales)
    if outliers:
        write_csv(details / "outliers.csv", outliers)
    else:
        with (details / "outliers.csv").open("w", newline="", encoding="utf-8") as file:
            csv.writer(file, lineterminator="\n").writerow([
                "experiment", "features", "variant", "model", "suite", "task",
                "metric", "value", "flag", "low_fence", "high_fence", "trace",
            ])
    for model, title in zip(MODELS, LABELS):
        _plot(assets / f"{model}.svg", rows, model, title, stats)
