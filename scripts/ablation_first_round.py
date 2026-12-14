"""Post-hoc check (not part of the frozen protocol): how much of the random
forest's accuracy comes from the first request, whose size mostly reflects the
length of the fixed task prompt?

Runs the main repository-grouped evaluation for the random forest twice more:
  no_first_round  drops up_first_round
  skip_first      drops the first round from every trace before computing features
and writes results/<dataset>/<agent>/ablation_first_round.json.

    python scripts/ablation_first_round.py --config config/gateway.local.yaml
"""
from __future__ import annotations

import argparse
import json

import numpy as np

from atf import config
from atf.eval import cv, metrics
from atf.eval.analyze import labels
from atf.features import features as F
from atf.models.classical import fit_rf
from atf.traces import store


def rf_eval(X, names, y, folds, cfg, seed):
    pred = np.full(len(y), -1)
    for fd in folds:
        m, _ = fit_rf(X[fd.train], y[fd.train], X[fd.val], y[fd.val], cfg["models"]["random_forest"], seed)
        pred[fd.test] = m.predict(X[fd.test])
    return pred


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", action="append", default=[])
    ap.add_argument("--dataset", default="real")
    ap.add_argument("--agent", default="claude_code")
    a = ap.parse_args()
    cfg = config.load(overrides=a.config)
    traces, meta = store.load(cfg.path("traces") / a.dataset, agent=a.agent)
    A = json.loads((cfg.path("results") / a.dataset / a.agent / "analysis.json").read_text())
    y = labels(traces, cfg.tasks)
    seed, nc, nb = cfg["seed"], len(cfg.tasks), int(cfg["evaluation"]["bootstrap"])
    folds = cv.repo_folds([t.repo for t in traces], int(cfg["evaluation"]["folds"]), seed)
    gap, bgap = A["round_gap_s"], cfg["features"]["burst_gap_s"]

    out = {"source": meta["source"], "round_gap_s": gap, "post_hoc": True}
    X, names = F.feature_matrix(traces, bgap, gap)
    keep = [i for i, n in enumerate(names) if n != "up_first_round"]
    out["no_first_round"] = metrics.summarize(y, rf_eval(X[:, keep], None, y, folds, cfg, seed), nc, nb, seed)

    trimmed = []
    for t in traces:
        rs = F.rounds(t.t, t.s, gap)
        i = rs[1][0] if len(rs) > 1 else 0
        trimmed.append(store.Trace(t.run_id, t.agent, t.repo, t.task, t.t[i:] - t.t[i], t.s[i:], t.meta))
    X2, _ = F.feature_matrix(trimmed, bgap, gap)
    out["skip_first"] = metrics.summarize(y, rf_eval(X2, None, y, folds, cfg, seed), nc, nb, seed)

    first_up = {}
    for t in traces:
        i, j = F.rounds(t.t, t.s, gap)[0]
        seg = t.s[i:j]
        first_up.setdefault(t.task, []).append(int(seg[seg > 0].sum()))
    out["first_round_upload_bytes"] = {k: {"p10": float(np.percentile(v, 10)), "p50": float(np.median(v)),
                                           "p90": float(np.percentile(v, 90))} for k, v in first_up.items()}
    path = cfg.path("results") / a.dataset / a.agent / "ablation_first_round.json"
    path.write_text(json.dumps(out, indent=2))
    for k in ("no_first_round", "skip_first"):
        s = out[k]
        print(f"{k:15s} acc={s['accuracy']:.3f} [{s['ci_low']:.3f}, {s['ci_high']:.3f}] f1={s['macro_f1']:.2f}")
    print("->", path)


if __name__ == "__main__":
    main()
