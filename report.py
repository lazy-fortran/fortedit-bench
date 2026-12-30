#!/usr/bin/env python3
"""Figures and tables of the recorded answers, checks and verdicts.

  report.py FOLDER         write the figures and tables, and build report.tex if it is there
"""
import argparse, difflib, json, random, statistics, subprocess
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import fim

SHORT = {"Qwen2.5-Coder-1.5B": "Qwen2.5-Coder 1.5B", "Qwen2.5-Coder-7B": "Qwen2.5-Coder 7B",
         "Qwen2.5-Coder-14B": "Qwen2.5-Coder 14B", "Seed-Coder-8B": "Seed-Coder 8B",
         "Mellum2-12B": "Mellum 2 12B", "Codestral-22B": "Codestral 22B", "codestral-2508": "Codestral 25.08 (hosted)",
         "DeepSeek": "DeepSeek-Coder V2 Lite", "granite": "Granite 4.0 Small",
         "Qwen3-Coder-30B": "Qwen3-Coder 30B", "Qwen4-35B": "Qwen4 35B"}
KINDS = {"fortran": "Fortran", "c": "C", "python": "Python", "equations": "LaTeX equations"}
JUDGES = {"Glimmer": "Muse Glimmer 30B", "qwen3.8": "Qwen3.8 125B", "nemochonk": "Nemochonk 95B"}
ORDER = ("SAME", "GOOD", "PARTIAL", "WRONG")
CODE = ("fortran", "c", "python")
CLASSES = ("exact", "good", "partial", "wrong")
LABELS = {"exact": "identical to the original", "good": "different, equally good",
          "partial": "correct but incomplete", "wrong": "wrong or empty"}
# Okabe-Ito, ordered dark to light, with hatches for print.
COLOURS = {"exact": "#0072B2", "good": "#56B4E9", "partial": "#F0E442", "wrong": "#DDDDDD"}
HATCHES = {"exact": "", "good": "//", "partial": "..", "wrong": ""}


def load(name):
    file = fim.CACHE / name
    return json.loads(file.read_text()) if file.exists() else []


def short(name):
    label = next((s for k, s in SHORT.items() if name.startswith(k)), name)
    form = next((f for f in ("chat", "line", "asked") if name.endswith("-" + f)), None)
    return label + (f" ({form})" if form else "")


class Data:
    def __init__(self, results, count, without=()):
        self.places = fim.places(count)
        self.records = [json.loads(f.read_text()) for f in results.glob("*.json")]
        compiled = load("compiled.json")
        self.checkable = set(compiled["places"])
        self.compiled = {(i, t): v for i, t, v in compiled["answers"]}
        self.tested = {(i, t): v for i, t, v in load("tested.json")}
        self.judges = {}
        for file in sorted(fim.CACHE.glob("verdicts-*.json")):
            name = next(n for k, n in JUDGES.items() if k in file.name)
            if name not in without:
                self.judges[name] = {(r["group"], r["place"], r["text"]): r["verdict"]
                                     for r in load(file.name)
                                     if not r["verdict"].startswith("NONE")}
        self.judged, self.defects = self.agreed("answer"), self.agreed("defect")
        for r in self.records:
            r["classes"] = [self.classify(i, a) for i, a in enumerate(r["answers"])]
        self.records.sort(key=lambda r: -self.share(r, CODE, ("exact", "good")))

    def agreed(self, group):
        """The middle of the verdicts, so that at least half of the judges are as strict."""
        given = {}
        for verdicts in self.judges.values():
            for (kind, i, text), v in verdicts.items():
                if kind == group:
                    given.setdefault((i, text), []).append(ORDER.index(v))
        return {k: ORDER[sorted(v, reverse=True)[(len(v) - 1) // 2]] for k, v in given.items()}

    def classify(self, i, answer):
        """Evidence decides in this order: original, compiler, tests, judge."""
        _, _, rest, text, _ = answer
        if text == rest:
            return "exact"
        if not text.strip():
            return "wrong"
        built, verdict = self.compiled.get((i, text)), self.judged.get((i, text), "WRONG")
        if built == "equivalent":
            return "good"
        if built == "fails" or self.tested.get((i, text)) == "fails":
            return "wrong"
        if verdict in ("SAME", "GOOD"):
            return "partial" if built == "unfinished" else "good"
        return "partial" if verdict == "PARTIAL" else "wrong"

    def of(self, record, kinds):
        return [(i, a, c) for i, (a, c) in enumerate(zip(record["answers"], record["classes"]))
                if a[0] in kinds and not (a[0] == "equations" and fim.in_name(self.places[i]))]

    def share(self, record, kinds, classes):
        chosen = [c in classes for _, _, c in self.of(record, kinds)]
        return 100 * sum(chosen) / len(chosen)

    def by_file(self, record, kinds):
        files = {}
        for i, _, c in self.of(record, kinds):
            files.setdefault(self.places[i]["file"], []).append(c in ("exact", "good"))
        return files

    def interval(self, record, other=None, kinds=CODE, draws=2000):
        """95 % interval of the usable share, or of its difference to another model."""
        a = self.by_file(record, kinds)
        b = self.by_file(other, kinds) if other else {f: [0] * len(v) for f, v in a.items()}
        files, rng, values = sorted(a), random.Random(0), []
        for _ in range(draws):
            drawn = rng.choices(files, k=len(files))
            total = sum(len(a[f]) for f in drawn)
            values.append(100 * sum(sum(a[f]) - sum(b[f]) for f in drawn) / total)
        values.sort()
        return values[int(0.025 * draws)], values[int(0.975 * draws)]


def quality_figure(data, target):
    fig, axes = plt.subplots(2, 2, figsize=(6.3, 6.4), sharex=True, sharey=True)
    names = [short(r["model"]) for r in data.records]
    for ax, (kind, title) in zip(axes.flat, KINDS.items()):
        left = [0] * len(names)
        for c in CLASSES:
            widths = [data.share(r, (kind,), (c,)) for r in data.records]
            ax.barh(names, widths, left=left, color=COLOURS[c], hatch=HATCHES[c],
                    edgecolor="white", linewidth=0.5, label=LABELS[c])
            left = [a + b for a, b in zip(left, widths)]
        for y, r in enumerate(data.records):
            usable = data.share(r, (kind,), ("exact", "good"))
            ax.text(usable + 1.5, y, f"{usable:.0f}", va="center", fontsize=9,
                    bbox=dict(facecolor="white", edgecolor="none", pad=0.8))
        ax.set_title(title, fontsize=11)
        ax.set_xlim(0, 100)
        ax.tick_params(labelsize=9)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0, 0].invert_yaxis()
    for ax in axes[1]:
        ax.set_xlabel("share of the places, %", fontsize=9)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=2, fontsize=9, frameon=False)
    fig.tight_layout(rect=(0, 0.08, 1, 1))
    fig.savefig(target)


def delay_figure(data, target):
    fig, ax = plt.subplots(figsize=(6.3, 4.6))
    for n, r in enumerate(data.records):
        x = 1000 * statistics.median(t[1] for t in r["timed"])
        y = data.share(r, CODE, ("exact", "good"))
        low, high = data.interval(r)
        ax.errorbar(x, y, [[y - low], [high - y]], fmt="osD^vP*X<>ph"[n % 12],
                    color=("#0072B2", "#D55E00", "#009E73", "#000000")[n % 4], ecolor="#BBBBBB",
                    markersize=7, capsize=2, label=short(r["model"]))
    ax.axvline(200, color="#555555", linestyle="--", linewidth=1)
    ax.text(204, ax.get_ylim()[0] + 1, "display delay of fed", color="#555555", fontsize=9)
    ax.set_xscale("log")
    ticks = [50, 100, 200, 400, 800]
    ax.set_xticks(ticks, map(str, ticks))
    ax.minorticks_off()
    ax.set_xlim(40, 1100)
    ax.set_xlabel("median time to a suggestion while typing, ms", fontsize=10)
    ax.set_ylabel("usable suggestions in code, %", fontsize=10)
    points = [h[0] for h in ax.get_legend_handles_labels()[0]]
    fig.legend(points, [short(r["model"]) for r in data.records], loc="lower center", ncol=3,
               fontsize=9, frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout(rect=(0, 0.2, 1, 1))
    fig.savefig(target)


def tex(rows, columns):
    return "\n".join([r"\begin{tabular}{" + columns + "}", r"\toprule",
                      " & ".join(rows[0]) + r" \\", r"\midrule"]
                     + [" & ".join(r) + r" \\" for r in rows[1:]]
                     + [r"\bottomrule", r"\end{tabular}"])


def quality_table(data):
    rows = [["Model", "GB", "Fortran", "C", "Python", "Equations", "Code", "95\\,\\%", "Text"]]
    for r in data.records:
        usable = [f"{data.share(r, (k,), ('exact', 'good')):.0f}" for k in KINDS]
        low, high = data.interval(r)
        text = [fim.word(a[2]) == fim.word(a[3]) for a in r["answers"] if a[0] == "text"]
        rows.append([short(r["model"]), f"{r['bytes'] / 1e9:.1f}" if r["bytes"] else "--", *usable,
                     f"{data.share(r, CODE, ('exact', 'good')):.0f}", f"{low:.0f}--{high:.0f}",
                     f"{100 * sum(text) / len(text):.0f}"])
    return tex(rows, "lrrrrrrrr")


def compile_table(data):
    rows = [["Model", "Fortran", "C", "Python", "Equations", "tests fail"]]
    for r in data.records:
        cells = [short(r["model"])]
        for kind in KINDS:
            ok = [a[3] == a[2] or data.compiled.get((i, a[3])) in ("equivalent", "compiles")
                  for i, a, _ in data.of(r, (kind,)) if i in data.checkable]
            cells.append(f"{100 * sum(ok) / len(ok):.0f}")
        ran = [data.tested.get((i, a[3])) for i, a, _ in data.of(r, ("fortran",))]
        cells.append(f"{ran.count('fails')} of {ran.count('fails') + ran.count('passes')}")
        rows.append(cells)
    return tex(rows, "lrrrrr")


def position_table(data):
    """Shows whether a model was asked in the right form: then its row is even."""
    where = ("in a word", "line start", "after a blank", "elsewhere")
    rows = [["Exact answers in code, \\%", *where]]
    for r in data.records:
        cells = [short(r["model"])]
        for w in where:
            hits = [c == "exact" for i, _, c in data.of(r, CODE) if fim.position(data.places[i]) == w]
            cells.append(f"{100 * sum(hits) / len(hits):.0f}")
        rows.append(cells)
    return tex(rows, "lrrrr")


def use_table(data):
    rows = [["Model", "typing", "moved", "similarity", "limit", "shown", "exact"]]
    for r in data.records:
        lines = [(a[2] == a[3], a[4]) for _, a, _ in data.of(r, KINDS) if a[3]]
        count = len(data.of(r, KINDS))
        own = []
        for half in (0, 1):
            limit = fim.best_limit(lines[half::2])
            own += [right for right, l in lines[1 - half::2] if l >= limit]
        alike = [difflib.SequenceMatcher(None, a[2], a[3], False).ratio()
                 for _, a, _ in data.of(r, KINDS)]
        times = [f"{1000 * statistics.median(t[i] for t in r['timed']):.0f}" for i in (1, 0)]
        rows.append([short(r["model"]), *times, f"{100 * sum(alike) / len(alike):.0f}",
                     f"${fim.best_limit(lines):.1f}$", f"{100 * len(own) / count:.0f}",
                     f"{100 * sum(own) / max(1, len(own)):.0f}"])
    return tex(rows, "lrrrrrr")


def difference_table(data):
    best = data.records[0]
    rows = [["Compared with " + short(best["model"]), "difference", "95\\,\\% interval"]]
    for r in data.records[1:]:
        low, high = data.interval(r, best)
        gap = data.share(r, CODE, ("exact", "good")) - data.share(best, CODE, ("exact", "good"))
        rows.append([short(r["model"]), f"${gap:+.1f}$", f"${low:+.1f}$ to ${high:+.1f}$"])
    return tex(rows, "lrr")


def judge_table(data):
    """How each judge did on planted defects and on answers settled by other means."""
    rows = [["Judge", "judged", "defects found", "failing refused", "equivalent accepted",
             "agrees with the others"]]
    for name, verdicts in data.judges.items():
        accepts = {k: v in ("SAME", "GOOD") for k, v in verdicts.items()}
        planted = [not a for (group, *_), a in accepts.items() if group == "defect"]
        answers = {k[1:]: a for k, a in accepts.items() if k[0] == "answer"}
        failing = [not a for k, a in answers.items() if data.compiled.get(k) == "fails"]
        same = [a for k, a in answers.items() if data.compiled.get(k) == "equivalent"]
        both = [a == (v[("answer", *k)] in ("SAME", "GOOD")) for other, v in data.judges.items()
                if other != name for k, a in answers.items() if ("answer", *k) in v]
        share = lambda hits: f"{100 * sum(hits) / len(hits):.0f}" if hits else "--"
        rows.append([name, str(len(answers)), *map(share, (planted, failing, same, both))])
    return tex(rows, "lrrrrr")


def facts(data):
    """Numbers for the text."""
    passed = [v for v in data.defects.values() if v in ("SAME", "GOOD")]
    contradicted = [k for k, v in data.compiled.items() if v == "fails"
                    and data.judged.get(k) in ("SAME", "GOOD")]
    built = [k for k, v in data.compiled.items() if v == "equivalent" and k in data.judged]
    return dict(defects=len(data.defects), missed=len(passed),
                judged=len(data.judged), verdicts=dict(Counter(data.judged.values())),
                failing=sum(v == "fails" for v in data.compiled.values()),
                failing_accepted=len(contradicted), equivalent=len(built),
                equivalent_rejected=sum(data.judged[k] == "WRONG" for k in built),
                tested=dict(Counter(data.tested.values())),
                tests_against_judge=dict(Counter(
                    (v, data.judged.get(k)) for k, v in data.tested.items())),
                checkable={k: sum(data.places[i]["kind"] == k for i in data.checkable)
                           for k in KINDS})


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--count", type=int, default=300, help="places per kind, as in fim.py")
    parser.add_argument("--results", type=Path, default=fim.CACHE / "results")
    options = parser.parse_args()
    options.folder.mkdir(parents=True, exist_ok=True)
    data = Data(options.results, options.count)
    plt.rcParams["pdf.fonttype"] = 42
    quality_figure(data, options.folder / "quality.pdf")
    delay_figure(data, options.folder / "delay.pdf")
    for name, table in (("quality", quality_table), ("compile", compile_table),
                        ("use", use_table), ("difference", difference_table), ("judges", judge_table),
                        ("position", position_table)):
        (options.folder / f"table-{name}.tex").write_text(table(data) + "\n")
    for name, value in facts(data).items():
        print(f"{name}: {value}")
    text = options.folder / "report.tex"
    if text.exists():
        subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode", "-halt-on-error",
                        text.name], cwd=options.folder, check=True, capture_output=True)


if __name__ == "__main__":
    main()
