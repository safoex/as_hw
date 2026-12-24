"""Static, self-contained charts for the Markdown report. No external fonts or scripts."""
from html import escape

from .study import ARMS, MODELS

INK = "#172c43"
SOFT = "#50657a"
LINE = "#e4eaf0"
TEAL = "#087962"
BLUE = "#355c96"
ORANGE = "#c06a10"
RED = "#b1354d"
WIDTH = 1240
NAMES = ("Baseline", "Discovery", "Compaction", "A + B", "Fixed rules", "A + B + C",
         "Classifier", "A + B + D", "Fold output", "A + B + E")
TASKS = (("downloads", "Downloads"), ("lending", "Lending"), ("profiles", "Profiles"),
         ("rollout", "Rollout"), ("telemetry", "Telemetry"), ("airports", "Airports"),
         ("emoji", "Emoji"), ("jsonpatch", "JSON Patch"), ("palette", "Palette"), ("timezones", "Time zones"))


class Chart:
    def __init__(self, height, title, alt, width=WIDTH):
        self.items = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
                      f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
                      f"<title id=\"title\">{escape(title)}</title><desc id=\"description\">{escape(alt)}</desc>",
                      '<style>text {font-family:Arial,Helvetica,sans-serif;font-variant-numeric:tabular-nums}</style>']
        self.rect(0, 0, width, height, "#ffffff")
        self.text(26, 42, title, 30, bold=True)

    def rect(self, x, y, w, h, color, radius=0):
        self.items.append(f'<rect x="{x}" y="{y}" width="{w:.3f}" height="{h}" rx="{radius}" fill="{color}"/>')

    def text(self, x, y, label, size=18, color=INK, bold=False, anchor="start", angle=0):
        rotate = f' transform="rotate({angle} {x} {y})"' if angle else ""
        self.items.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
                          f'font-weight="{700 if bold else 400}" fill="{color}"{rotate}>{escape(str(label))}</text>')

    def label(self, idx, arm, y):
        self.text(50, y, ARMS[arm][0], 17, SOFT, True, "middle")
        self.text(84, y, NAMES[idx], 19, bold=True)

    def write(self, file):
        file.write_text("\n".join([*self.items, "</svg>"]) + "\n", encoding="utf-8")


def _cell(g, x, y, passed, status):
    if passed is True:
        g.rect(x, y, 30, 30, TEAL, 4)
        g.items.append(f'<path d="M{x+8} {y+15} l5 5 9 -11" fill="none" stroke="#fff" '
                       'stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>')
    elif passed is False:
        g.rect(x, y, 30, 30, "#e5ebf1", 4)
        g.rect(x+10, y+14, 10, 2, "#7d8fa1", 1)
    elif status == "error":
        g.rect(x, y, 30, 30, "#f9e3e7", 4)
        g.text(x+15, y+22, "×", 22, RED, True, "middle")
    else:
        g.rect(x, y, 30, 30, "#f4f6f9", 4)
    if status == "timeout":
        g.items.append(f'<path d="M{x+18} {y}h12v12z" fill="{ORANGE}"/>')


def _score(rows):
    graded = [row for row in rows if row["passed"] is not None]
    return f"{sum(row['passed'] for row in graded)}/{len(graded)}" if graded else "—"


def outcomes(file, rows):
    g = Chart(685, "Task outcomes by model",
              "A tile for each model, agent and task. Check marks show passes, dashes show failures. "
              "A corner marks a timeout. Totals exclude unscored trials.")
    samples = [(True, "", "Pass"), (False, "", "Fail"), (False, "timeout", "Hit time limit"),
               (None, "error", "API or setup error")]
    for x, (passed, state, label) in zip((600, 719, 826, 1010), samples):
        _cell(g, x, 18, passed, state)
        g.text(x+39, 39, label, 18, SOFT)
    g.rect(26, 66, WIDTH-52, 1, LINE)
    cells = {(r["variant"], r["model"], r["task"]): r for r in rows}
    starts = (232, 664)
    for x, model, name in zip(starts, MODELS, ("Lightning 30B", "Super VL 120B")):
        selected = [r for r in rows if r["model"] == model]
        g.text(x, 101, name, 23, bold=True)
        g.text(x+395, 101, _score(selected), 21, TEAL, True, "end")
        for i, group in enumerate(("Offline", "Internet")):
            g.text(x+83+179*i, 136, group, 17, SOFT, True, "middle")
            g.rect(x+179*i, 145, 166, 2, LINE)
        for i, (_, name) in enumerate(TASKS):
            g.text(x+14+i*34+9*(i//5), 249, name, 17, SOFT, angle=-57)
    g.text(26, 246, "Exp.", 17, SOFT, True)
    g.text(84, 246, "Agent", 17, SOFT, True)
    g.text(1169, 226, "Both", 18, SOFT, True, "middle")
    g.text(1169, 247, "models", 18, SOFT, True, "middle")
    for idx, arm in enumerate(ARMS):
        y = 266+idx*38
        if idx % 2:
            g.rect(16, y-4, WIDTH-32, 38, "#f8fafc")
        g.label(idx, arm, y+22)
        selected = [r for r in rows if r["variant"] == arm]
        for x, model in zip(starts, MODELS):
            group = [r for r in selected if r["model"] == model]
            for i, (task, _) in enumerate(TASKS):
                d = cells[arm, model, task]
                _cell(g, x + i*34 + 9*(i//5), y, d["passed"], d["status"])
            g.text(x+395, y+21, _score(group), 17, SOFT, True, "end")
        g.text(1169, y+22, _score(selected), 22, INK, True, "middle")
    g.text(26, 667, "Passes / scored trials. The grader still checks work after a timeout.", 17, SOFT)
    g.write(file)


def _tokens(value):
    if value is None:
        return "—"
    if value < 1000:
        return f"{value:.0f}"
    return f"{value/1000:,.1f}k"


def usage(file, summaries):
    g = Chart(696, "Mean usage per scored trial",
              "Side calls are included. Input bars separate uncached and cached tokens. "
              "Output, agent time and reported costs have independent scales.")
    columns = [
        ("reported_input_tokens", 233, 312, "Input tokens", BLUE),
        ("reported_output_tokens", 582, 190, "Output tokens", "#7054ad"),
        ("agent_s", 812, 166, "Agent time", "#477188"),
        ("reported_cost_usd", 1017, 192, "Reported cost", "#aa5a1f"),
    ]
    g.rect(773, 24, 21, 12, BLUE, 2)
    g.text(803, 37, "Uncached input", 18, SOFT)
    g.rect(989, 24, 21, 12, TEAL, 2)
    g.text(1019, 37, "Cached input", 18, SOFT)
    g.rect(26, 64, WIDTH-52, 1, LINE)
    g.text(26, 98, "Exp.", 17, SOFT, True)
    g.text(84, 98, "Agent", 17, SOFT, True)
    data = {s["variant"]: s for s in summaries if s["model"] == "all"}
    for _, x, _, title, _ in columns:
        g.text(x, 98, title, 19, INK, True)
    for idx, arm in enumerate(ARMS):
        s = data[arm]
        y = 117+idx*53
        if idx % 2:
            g.rect(16, y-4, WIDTH-32, 53, "#f8fafc")
        g.label(idx, arm, y+26)
        for key, x, w, _, color in columns:
            field = "mean_" + key
            value = s[field]
            if value is None:
                g.text(x, y+23, "—", 18, SOFT)
                continue
            peak = max(row[field] or 0 for row in data.values()) or 1
            g.rect(x, y+30, w, 8, LINE)
            g.rect(x, y+30, w*value/peak, 8, color)
            if key == "reported_input_tokens":
                cached = s["mean_reported_cache_tokens"]
                if cached is not None:
                    g.rect(x+w*(value-cached)/peak, y+30, w*cached/peak, 8, TEAL)
                    g.text(x+w, y+20, _tokens(cached) + " cached", 17, TEAL, False, "end")
            label = (f"\u0024{value:.4f}" if key.endswith("usd") else f"{value:.1f} s" if key == "agent_s"
                     else _tokens(value))
            g.text(x, y+20, label, 19, INK, True)
    g.text(26, 679, "Each column starts at zero and has its own scale. Input includes cache hits. Side requests count once.",
           17, SOFT)
    g.write(file)


def draw(folder, rows, summaries):
    outcomes(folder / "outcomes.svg", rows)
    usage(folder / "usage.svg", summaries)
