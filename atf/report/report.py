"""Generate everything the paper reads from results: macros, tables, figures.

    paper/generated/results.tex   \\newcommand for every number in the text
    paper/generated/tab_*.tex      tables
    paper/figures/*.pdf            figures

If the traces came from the synthetic generator, \\SyntheticDatatrue is set
and the paper prints a red banner, so synthetic numbers can never be mistaken
for measurements.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from ..config import TASK_LABELS, Config

MODEL_NAMES = {"logreg": "Baseline (LR)", "rf": "Random forest", "cnn": "CNN", "tam": "TAM-CNN"}
MODEL_PROSE = {"logreg": "logistic regression baseline", "rf": "random forest",
               "cnn": "convolutional network", "tam": "traffic-matrix network"}
DEF_PROSE = {"front": "FRONT-style padding", "regulator": "RegulaTor-style shaping",
             "tamaraw": "Tamaraw-style constant rate"}
FEATURE_PROSE = {
    "bytes_up": "total bytes uploaded", "bytes_down": "total bytes downloaded", "duration": "session length",
    "n_packets": "packet count", "n_up": "upload packet count", "n_down": "download packet count",
    "rounds_n": "number of rounds", "upload_growth": "growth in upload size per round",
    "down_last_third": "bytes downloaded in the final third", "up_first_round": "size of the first upload",
    "pause_total_frac": "fraction of time spent paused", "burst_down_pkts_mean": "mean download burst length",
}


def feature_prose(name: str) -> str:
    if name in FEATURE_PROSE:
        return FEATURE_PROSE[name]
    m = re.match(r"(pause|round_up|round_down|burst_up_bytes|burst_down_bytes)_(n|mean|std|max|p50|p90)", name)
    if m:
        what = {"pause": "pause between rounds", "round_up": "upload per round",
                "round_down": "download per round", "burst_up_bytes": "upload burst size",
                "burst_down_bytes": "download burst size"}[m.group(1)]
        stat = {"n": "count of", "mean": "mean", "std": "spread of", "max": "largest",
                "p50": "median", "p90": "90th-percentile"}[m.group(2)]
        return f"{stat} {what}"
    return name.replace("_", " ")


def camel(*parts) -> str:
    words = []
    for p in parts:
        words += re.split(r"[^A-Za-z0-9]+", str(p))
    num = {"0": "Zero", "1": "One", "2": "Two", "3": "Three", "4": "Four", "5": "Five",
           "6": "Six", "7": "Seven", "8": "Eight", "9": "Nine"}
    out = "".join(w[:1].upper() + w[1:] for w in words if w)
    return "".join(num.get(c, c) for c in out)


def pct(x, nd=1) -> str:
    return f"{100 * x:.{nd}f}"


class Macros:
    def __init__(self):
        self.lines = []

    def add(self, name, value):
        name = camel(name) if not re.fullmatch(r"[A-Za-z]+", name) else name
        self.lines.append(f"\\newcommand{{\\{name}}}{{{value}}}")

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def _confusion_pairs(conf: np.ndarray, tasks):
    pairs = []
    for i in range(len(tasks)):
        for j in range(len(tasks)):
            if i != j:
                pairs.append((conf[i, j] / conf[i].sum(), tasks[i], tasks[j]))
    return sorted(pairs, reverse=True)


def build(cfg: Config, dataset: str, agent: str, log=print) -> None:
    res_dir = cfg.path("results") / dataset / agent
    A = json.loads((res_dir / "analysis.json").read_text())
    Dfile = res_dir / "defenses.json"
    Dres = json.loads(Dfile.read_text()) if Dfile.exists() else None
    gen, figs = cfg.path("paper_generated"), cfg.path("paper_figures")
    gen.mkdir(parents=True, exist_ok=True)
    figs.mkdir(parents=True, exist_ok=True)
    tasks = A["tasks"]
    M = Macros()

    synthetic = A["source"] != "real" or (Dres and Dres["source"] != "real")
    M.lines.append("\\newif\\ifSyntheticData")
    M.lines.append("\\SyntheticData" + ("true" if synthetic else "false"))
    M.add("DataSource", "synthetic" if synthetic else "measured")
    a_cfg = cfg["agents"][agent]
    M.add("AgentModel", f"\\texttt{{{a_cfg.get('model_label') or a_cfg['model']}}}")
    M.add("NumSessions", f"{A['n_sessions']:,}".replace(",", "{,}"))
    M.add("NumRepos", A["n_repos"])
    M.add("NumTasks", len(tasks))
    per_pair = A["n_sessions"] / (A["n_repos"] * len(tasks))
    M.add("RunsPerPair", f"{per_pair:.0f}" if per_pair == int(per_pair) else f"{per_pair:.1f}")
    M.add("NumFolds", len(A["folds"]))
    M.add("RoundGap", f"{A['round_gap_s']:g}")

    for m, s in A["models"].items():
        M.add(camel("Acc", m), pct(s["accuracy"]))
        M.add(camel("CI", "Low", m), pct(s["ci_low"]))
        M.add(camel("CI", "High", m), pct(s["ci_high"]))
        M.add(camel("FOne", m), f"{s['macro_f1']:.2f}")
    fz = A["falsification"]
    M.add("BestModel", MODEL_PROSE[fz["best_model"]])
    M.add("BestAcc", pct(fz["best_accuracy"]))
    M.add("BestCILow", pct(A["models"][fz["best_model"]]["ci_low"]))
    M.add("BestCIHigh", pct(A["models"][fz["best_model"]]["ci_high"]))
    M.add("DiffVsBaseline", pct(fz["diff_vs_baseline"]))
    M.add("DiffCILow", pct(fz["diff_ci_low"]))
    M.add("DiffCIHigh", pct(fz["diff_ci_high"]))
    M.lines.append("\\newif\\ifHypothesisSupported")
    M.lines.append("\\HypothesisSupported" + ("true" if fz["hypothesis_supported"] else "false"))

    best = fz["best_model"]
    conf = np.array(A["models"][best]["confusion"], dtype=float)
    for i, t in enumerate(tasks):
        M.add(camel("Recall", t), pct(conf[i, i] / conf[i].sum()))
    pairs = _confusion_pairs(conf, tasks)
    for k, name in ((0, "One"), (1, "Two")):
        v, a, b = pairs[k]
        M.add(f"Conf{name}True", TASK_LABELS[a].lower())
        M.add(f"Conf{name}Pred", TASK_LABELS[b].lower())
        M.add(f"Conf{name}Pct", pct(v))
    easiest = tasks[int(np.argmax(np.diag(conf) / conf.sum(1)))]
    hardest = tasks[int(np.argmin(np.diag(conf) / conf.sum(1)))]
    M.add("EasiestTask", TASK_LABELS[easiest].lower())
    M.add("HardestTask", TASK_LABELS[hardest].lower())

    imp = A["importance"]
    for k, (name, v) in enumerate(imp["top"][:5]):
        word = ["One", "Two", "Three", "Four", "Five"][k]
        M.add(f"TopFeature{word}", feature_prose(name))
        M.add(f"TopFeature{word}Imp", f"{v:.2f}")
    for g in ("totals", "bursts", "rounds"):
        M.add(camel("Imp", g), f"{imp['groups'].get(g, 0.0):.2f}")
    # Claims the prose makes only when the data supports them
    timing = imp["groups"].get("rounds", 0) + imp["groups"].get("bursts", 0)
    M.lines.append("\\newif\\ifTimingDominates")
    M.lines.append("\\TimingDominates" + ("true" if timing > imp["groups"].get("totals", 0) and
                                         fz["diff_ci_low"] > 0 else "false"))

    if "prefix" in A:
        for frac, r in A["prefix"].items():
            for m in ("rf", "cnn"):
                M.add(camel("Prefix", m, f"{float(frac) * 100:.0f}"), pct(r[m]["accuracy"]))
    if "random_split" in A:
        for m in ("rf", "cnn"):
            M.add(camel("RandomSplit", m), pct(A["random_split"][m]["accuracy"]))
            M.add(camel("RandomSplitGap", m),
                  pct(A["random_split"][m]["accuracy"] - A["models"][m]["accuracy"]))

    st = A["session_stats"]
    up_more = all(st[t]["up_mb_p50"] > st[t]["down_mb_p50"] for t in tasks)
    M.lines.append("\\newif\\ifUploadsExceed")
    M.lines.append("\\UploadsExceed" + ("true" if up_more else "false"))
    for t in tasks:
        sr = st[t]["success_rate"]
        M.add(camel("Success", t), "n/a" if sr is None else pct(sr, 0))
    srs = [st[t]["success_rate"] for t in tasks if st[t]["success_rate"] is not None]
    M.add("SuccessMin", pct(min(srs), 0) if srs else "n/a")
    M.add("SuccessMax", pct(max(srs), 0) if srs else "n/a")

    _table_repos(gen, cfg)
    _table_stats(gen, st, tasks)
    _table_attack(gen, A)
    _fig_confusion(figs, conf, tasks)
    if "prefix" in A:
        _fig_prefix(figs, A)

    if Dres:
        sets = Dres["settings"]
        M.add("CellBytes", Dres["cell_bytes"])
        for s in sets:
            key = camel("Def", s["defense"], s["setting"])
            M.add(key + "Bw", f"{s['bandwidth_overhead_pct']:.0f}")
            M.add(key + "Lat", f"{s['latency_overhead_pct']:.0f}")
            M.add(key + "Acc", pct(s["best_adaptive_accuracy"]))
            M.add(key + "Naive", pct(s["non_adaptive_cnn"]["accuracy"]))
        lowest = min(sets, key=lambda s: s["best_adaptive_accuracy"])
        M.add("LowestDefense", f"{DEF_PROSE[lowest['defense']]} ({lowest['setting']})")
        M.add("LowestDefenseAcc", pct(lowest["best_adaptive_accuracy"]))
        M.add("LowestDefenseBw", f"{lowest['bandwidth_overhead_pct']:.0f}")
        M.add("LowestDefenseLat", f"{lowest['latency_overhead_pct']:.0f}")
        cheap = [s for s in sets if s["bandwidth_overhead_pct"] <= 50 and s["latency_overhead_pct"] <= 25]
        M.lines.append("\\newif\\ifCheapDefense")
        if cheap:
            c = min(cheap, key=lambda s: s["best_adaptive_accuracy"])
            M.lines.append("\\CheapDefensetrue")
            M.add("CheapDefense", f"{DEF_PROSE[c['defense']]} ({c['setting']})")
            M.add("CheapDefenseAcc", pct(c["best_adaptive_accuracy"]))
            M.add("CheapDefenseBw", f"{c['bandwidth_overhead_pct']:.0f}")
            M.add("CheapDefenseLat", f"{c['latency_overhead_pct']:.0f}")
        else:
            M.lines.append("\\CheapDefensefalse")
        gap = max(sets, key=lambda s: s["best_adaptive_accuracy"] - s["non_adaptive_cnn"]["accuracy"])
        M.add("NaiveGapDefense", f"{DEF_PROSE[gap['defense']]} ({gap['setting']})")
        M.add("NaiveGapNaive", pct(gap["non_adaptive_cnn"]["accuracy"]))
        M.add("NaiveGapAdaptive", pct(gap["best_adaptive_accuracy"]))
        _table_defense(gen, sets, A["models"][best]["accuracy"])
        _fig_defense(figs, sets, A["models"][best]["accuracy"])
    else:
        M.add("CellBytes", cfg["defenses"]["cell_bytes"])

    (gen / "results.tex").write_text(
        "% Generated by `atf report` from " + str(res_dir.relative_to(cfg.root)) + ". Do not edit.\n" + M.text())
    log(f"wrote {gen / 'results.tex'} and figures in {figs}")


# ---------------------------------------------------------------- tables
def _tt(x: str) -> str:
    return "\\texttt{" + x.replace("_", "\\_") + "}"


def _table_repos(gen: Path, cfg):
    rows = [f"    {r['name']} & {_tt(r['commit'][:7])} & {_tt(r['module'])} & {r['license']} \\\\"
            for r in cfg.repos]
    (gen / "tab_repos.tex").write_text("\n".join([
        "\\begin{tabular}{@{}llll@{}}", "    \\toprule",
        "    \\textbf{Repository} & \\textbf{Commit} & \\textbf{Target module} & \\textbf{License} \\\\",
        "    \\midrule", *rows, "    \\bottomrule", "\\end{tabular}", ""]))


def _table_stats(gen: Path, st, tasks):
    rows = [f"    {TASK_LABELS[t]} & {s['duration_p50']:.0f} ({s['duration_p10']:.0f}--{s['duration_p90']:.0f}) & "
            f"{s['rounds_p50']:.0f} & {s['up_mb_p50']:.2f} & {s['down_mb_p50']:.2f} & "
            f"{'n/a' if s['success_rate'] is None else pct(s['success_rate'], 0) + chr(92) + '%'} \\\\"
            for t, s in ((t, st[t]) for t in tasks)]
    (gen / "tab_stats.tex").write_text("\n".join([
        "\\begin{tabular}{@{}lrrrrr@{}}", "    \\toprule",
        "    \\textbf{Task} & \\textbf{Dur.\\ (s)} & \\textbf{Rounds} & \\textbf{Up (MB)} & "
        "\\textbf{Down (MB)} & \\textbf{Succ.} \\\\", "    \\midrule", *rows,
        "    \\bottomrule", "\\end{tabular}", ""]))


def _table_attack(gen: Path, A):
    best = A["falsification"]["best_model"]
    rows = []
    for m in ("logreg", "rf", "cnn", "tam"):
        s = A["models"][m]
        acc = f"{pct(s['accuracy'])} [{pct(s['ci_low'])}, {pct(s['ci_high'])}]"
        f1 = f"{s['macro_f1']:.2f}"
        if m == best:
            acc, f1 = f"\\textbf{{{pct(s['accuracy'])}}} [{pct(s['ci_low'])}, {pct(s['ci_high'])}]", f"\\textbf{{{f1}}}"
        rows.append(f"    {MODEL_NAMES[m]} & {acc} & {f1} \\\\")
    (gen / "tab_attack.tex").write_text("\n".join([
        "\\begin{tabular}{@{}lrr@{}}", "    \\toprule",
        "    \\textbf{Classifier} & \\textbf{Accuracy (\\%)} & \\textbf{Macro-F1} \\\\", "    \\midrule",
        *rows, "    \\bottomrule", "\\end{tabular}", ""]))


def _table_defense(gen: Path, sets, undefended):
    rows = [f"    {DEF_PROSE[s['defense']].split('-style')[0]} ({s['setting']}) & "
            f"{s['bandwidth_overhead_pct']:.0f} & {s['latency_overhead_pct']:.0f} & "
            f"{pct(s['non_adaptive_cnn']['accuracy'])} & {pct(s['best_adaptive_accuracy'])} \\\\" for s in sets]
    (gen / "tab_defense.tex").write_text("\n".join([
        "\\begin{tabular}{@{}lrrrr@{}}", "    \\toprule",
        "    \\textbf{Defense} & \\textbf{BW (\\%)} & \\textbf{Lat. (\\%)} & \\textbf{Naive} & "
        "\\textbf{Adaptive} \\\\", "    \\midrule",
        f"    None & 0 & 0 & {pct(undefended)} & {pct(undefended)} \\\\", *rows,
        "    \\bottomrule", "\\end{tabular}", ""]))


# ---------------------------------------------------------------- figures
def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "serif", "font.serif": ["Times", "DejaVu Serif"],
                         "font.size": 8, "axes.spines.top": False, "axes.spines.right": False,
                         "pdf.fonttype": 42, "ps.fonttype": 42})
    return plt


SHORT = {"debugging": "Debug", "refactoring": "Refactor", "writing_tests": "Tests", "adding_auth": "Auth"}


def _fig_confusion(figs: Path, conf, tasks):
    plt = _plt()
    p = conf / conf.sum(1, keepdims=True) * 100
    fig, ax = plt.subplots(figsize=(3.2, 2.7))
    im = ax.imshow(p, cmap="Blues", vmin=0, vmax=100)
    for i in range(len(tasks)):
        for j in range(len(tasks)):
            ax.text(j, i, f"{p[i, j]:.1f}", ha="center", va="center",
                    color="white" if p[i, j] > 50 else "black")
    labels = [SHORT.get(t, t) for t in tasks]
    ax.set_xticks(range(len(tasks)), labels, fontsize=7, rotation=20)
    ax.set_yticks(range(len(tasks)), labels, fontsize=7)
    ax.set_xlabel("Predicted task"); ax.set_ylabel("True task")
    for s in ax.spines.values():
        s.set_visible(False)
    fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04, label="% of true class")
    fig.tight_layout(); fig.savefig(figs / "confusion.pdf"); plt.close(fig)


def _fig_prefix(figs: Path, A):
    plt = _plt()
    fr = sorted(A["prefix"], key=float)
    x = [float(f) * 100 for f in fr]
    fig, ax = plt.subplots(figsize=(3.3, 2.3))
    for m, style in (("cnn", "-o"), ("rf", "--s")):
        ax.plot(x, [A["prefix"][f][m]["accuracy"] * 100 for f in fr], style, color="#1f4e9c" if m == "cnn" else "#c2571a",
                ms=3.5, lw=1.3, label=MODEL_NAMES[m])
    ax.axhline(25, color="gray", lw=0.8, ls=":")
    ax.text(x[0], 27, "random guess", ha="left", color="gray", fontsize=7)
    ax.set_xticks(x); ax.set_xlabel("% of session observed"); ax.set_ylabel("Accuracy (%)"); ax.set_ylim(0, 100)
    ax.legend(frameon=True, facecolor="white", edgecolor="none", fontsize=6.5, loc="lower right")
    fig.tight_layout(); fig.savefig(figs / "early.pdf"); plt.close(fig)


def _fig_defense(figs: Path, sets, undefended):
    plt = _plt()
    colors = {"front": "#1f4e9c", "regulator": "#c2571a", "tamaraw": "#3a7d44"}
    marks = {"front": "o", "regulator": "s", "tamaraw": "D"}
    fig, axes = plt.subplots(1, 2, figsize=(6.8, 2.3), sharey=True)
    for ax, key, lab in ((axes[0], "bandwidth_overhead_pct", "Bandwidth overhead (%)"),
                         (axes[1], "latency_overhead_pct", "Latency overhead (%)")):
        for d in ("front", "regulator", "tamaraw"):
            pts = sorted(((0.0, undefended * 100),) + tuple((s[key], s["best_adaptive_accuracy"] * 100)
                                                           for s in sets if s["defense"] == d))
            if len(pts) > 1:
                ax.plot(*zip(*pts), "-" + marks[d], color=colors[d], ms=3.5, lw=1.3, label=DEF_PROSE[d])
        ax.axhline(25, color="gray", lw=0.8, ls=":")
        ax.set_xlabel(lab); ax.set_ylim(0, 100)
        if max(s[key] for s in sets) > 300:
            ax.set_xscale("symlog", linthresh=10)
        ax.set_xlim(left=0)
    axes[0].set_ylabel("Adaptive attack accuracy (%)")
    axes[0].legend(frameon=True, facecolor="white", edgecolor="none", fontsize=6.5, loc="lower left")
    fig.tight_layout(); fig.savefig(figs / "defense.pdf"); plt.close(fig)
