"""Run the attack analysis and the defense evaluation; write results/<dataset>/<agent>/.

Outputs (all small, all regenerated from traces):
  predictions_main.csv   one row per session: true task, fold, each model's prediction
  analysis.json          accuracy/CI/F1/confusion per model, falsification verdict,
                         prefix results, random-split comparison, feature importance,
                         per-task session statistics
  defenses.json          overheads and attack accuracy per defense setting
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path

import numpy as np

from ..config import Config
from ..defenses import defenses as D
from ..features import features as F
from ..traces import store
from . import cv, metrics

CHANCE = 0.25


def labels(traces, tasks) -> np.ndarray:
    return np.array([tasks.index(tr.task) for tr in traces])


def _summaries(res, y, n_classes, n_boot, seed) -> dict:
    return {m: metrics.summarize(y, r["pred"], n_classes, n_boot, seed) for m, r in res.items()}


def session_stats(traces, tasks, round_gap) -> dict:
    out = {}
    for task in tasks:
        sub = [tr for tr in traces if tr.task == task]
        dur = np.array([tr.t[-1] - tr.t[0] for tr in sub])
        rounds = np.array([len(F.rounds(tr.t, tr.s, round_gap)) for tr in sub])
        up = np.array([tr.s[tr.s > 0].sum() for tr in sub]) / 1e6
        down = np.array([-tr.s[tr.s < 0].sum() for tr in sub]) / 1e6
        succ = [tr.meta.get("success") for tr in sub]
        known = [s for s in succ if s in ("True", "False")]
        out[task] = {"n": len(sub),
                     "duration_p50": float(np.median(dur)), "duration_p10": float(np.percentile(dur, 10)),
                     "duration_p90": float(np.percentile(dur, 90)), "rounds_p50": float(np.median(rounds)),
                     "up_mb_p50": float(np.median(up)), "down_mb_p50": float(np.median(down)),
                     "success_rate": (sum(s == "True" for s in known) / len(known)) if known else None}
    return out


def importance(imps: list[dict]) -> dict:
    names = list(imps[0])
    mean = {n: float(np.mean([d[n] for d in imps])) for n in names}
    groups = {}
    for n, v in mean.items():
        groups[F.feature_group(n)] = groups.get(F.feature_group(n), 0.0) + v
    top = sorted(mean.items(), key=lambda kv: -kv[1])[:10]
    return {"top": top, "groups": groups}


def analyze(cfg: Config, dataset: str, agent: str, quick: bool = False, log=print) -> dict:
    t_start = time.time()
    traces, meta = store.load(cfg.path("traces") / dataset, agent=agent)
    tasks = cfg.tasks
    y = labels(traces, tasks)
    repos = [tr.repo for tr in traces]
    ev = cfg["evaluation"]
    seed, n_boot, nc = cfg["seed"], int(ev["bootstrap"]), len(tasks)
    folds = cv.repo_folds(repos, int(ev["folds"]), seed)
    out_dir = cfg.path("results") / dataset / agent
    out_dir.mkdir(parents=True, exist_ok=True)
    log(f"{agent}: {len(traces)} sessions, {len(set(repos))} repos, source={meta['source']}")

    reps = cv.Reps(traces, cfg)
    log("main evaluation (repository-grouped folds)")
    res = cv.run(reps, reps, y, folds, cfg, cv.MODELS, seed, nc, log)
    summ = _summaries(res, y, nc, n_boot, seed)
    with open(out_dir / "predictions_main.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["run_id", "repo", "task", "fold", *cv.MODELS])
        for i, tr in enumerate(traces):
            w.writerow([tr.run_id, tr.repo, tr.task, int(res["cnn"]["fold"][i]),
                        *[tasks[int(res[m]["pred"][i])] for m in cv.MODELS]])

    # falsification (Section 3.8): the best model must beat chance and the baseline
    best = max(["rf", "cnn", "tam"], key=lambda m: summ[m]["accuracy"])
    diff, dlo, dhi = metrics.paired_diff_ci(y, res[best]["pred"], res["logreg"]["pred"], n_boot, seed)
    verdict = {"best_model": best, "best_accuracy": summ[best]["accuracy"],
               "best_ci_low": summ[best]["ci_low"], "beats_chance": summ[best]["ci_low"] > CHANCE,
               "diff_vs_baseline": diff, "diff_ci_low": dlo, "diff_ci_high": dhi,
               "beats_baseline": dlo > 0}
    verdict["hypothesis_supported"] = verdict["beats_chance"] and verdict["beats_baseline"]
    log(f"best={best} acc={summ[best]['accuracy']:.3f}; supported={verdict['hypothesis_supported']}")

    gaps = [i["round_gap"] for i in res["rf"]["info"]]
    round_gap = max(set(gaps), key=gaps.count)
    analysis = {"source": meta["source"], "agent": agent, "n_sessions": len(traces),
                "n_repos": len(set(repos)), "tasks": tasks, "models": summ, "falsification": verdict,
                "folds": [{"k": f.k, "test_repos": f.test_repos, "val_repo": f.val_repo} for f in folds],
                "model_info": {m: res[m]["info"] for m in cv.MODELS},
                "importance": importance(res["rf"]["importances"]),
                "round_gap_s": round_gap, "session_stats": session_stats(traces, tasks, round_gap)}

    if not quick:
        log("prefix experiment")
        analysis["prefix"] = {}
        for frac in ev["prefix_fractions"]:
            pt = [store.Trace(tr.run_id, tr.agent, tr.repo, tr.task, *F.prefix(tr.t, tr.s, frac), tr.meta)
                  for tr in traces]
            pr = cv.Reps(pt, cfg)
            r = cv.run(pr, pr, y, folds, cfg, ["rf", "cnn"], seed, nc, log)
            analysis["prefix"][str(frac)] = {m: metrics.summarize(y, r[m]["pred"], nc, n_boot, seed)
                                             for m in r if m in ("rf", "cnn")}
        analysis["prefix"]["1.0"] = {m: summ[m] for m in ("rf", "cnn")}

        log("random (session-level) split, for comparison")
        rf_folds = cv.random_folds(y, int(ev["random_split_folds"]), seed)
        r = cv.run(reps, reps, y, rf_folds, cfg, ["rf", "cnn"], seed, nc, log)
        analysis["random_split"] = {m: metrics.summarize(y, r[m]["pred"], nc, n_boot, seed)
                                    for m in ("rf", "cnn")}

    analysis["runtime_s"] = round(time.time() - t_start, 1)
    (out_dir / "analysis.json").write_text(json.dumps(analysis, indent=2))
    log(f"wrote {out_dir / 'analysis.json'}")
    return analysis


def defend(cfg: Config, dataset: str, agent: str, log=print, only: list[str] | None = None) -> dict:
    traces, meta = store.load(cfg.path("traces") / dataset, agent=agent)
    tasks = cfg.tasks
    y = labels(traces, tasks)
    seed, nc, n_boot = cfg["seed"], len(tasks), int(cfg["evaluation"]["bootstrap"])
    folds = cv.repo_folds([tr.repo for tr in traces], int(cfg["evaluation"]["folds"]), seed)
    out_dir = cfg.path("results") / dataset / agent
    orig = cv.Reps(traces, cfg)
    cell = int(cfg["defenses"]["cell_bytes"])
    results = {"source": meta["source"], "cell_bytes": cell, "settings": []}
    for name in ("front", "regulator", "tamaraw"):
        if only and name not in only:
            continue
        for k, params in enumerate(cfg["defenses"][name]):
            log(f"{name}/{params['name']}")
            dtr, bw, lat = D.apply(name, traces, params, cell, seed + k)
            dreps = cv.Reps(dtr, cfg)
            adaptive = cv.run(dreps, dreps, y, folds, cfg, ["rf", "cnn", "tam"], seed, nc, log)
            naive = cv.run(orig, dreps, y, folds, cfg, ["cnn"], seed, nc, log)
            acc = {m: metrics.summarize(y, adaptive[m]["pred"], nc, n_boot, seed) for m in ("rf", "cnn", "tam")}
            best = max(acc, key=lambda m: acc[m]["accuracy"])
            results["settings"].append({
                "defense": name, "setting": params["name"], "params": params,
                "bandwidth_overhead_pct": bw, "latency_overhead_pct": lat,
                "adaptive": acc, "best_adaptive_model": best,
                "best_adaptive_accuracy": acc[best]["accuracy"],
                "non_adaptive_cnn": metrics.summarize(y, naive["cnn"]["pred"], nc, n_boot, seed)})
            log(f"   bw={bw:.0f}% lat={lat:.0f}% best adaptive={best} {acc[best]['accuracy']:.3f}")
            del dtr, dreps
    (out_dir / "defenses.json").write_text(json.dumps(results, indent=2))
    return results
