"""Accuracy, macro-F1, bootstrap intervals and confusion matrices."""
from __future__ import annotations

import numpy as np
from sklearn.metrics import confusion_matrix, f1_score


def accuracy(y, p) -> float:
    return float(np.mean(np.asarray(y) == np.asarray(p)))


def macro_f1(y, p, n_classes) -> float:
    return float(f1_score(y, p, labels=list(range(n_classes)), average="macro", zero_division=0))


def bootstrap_ci(y, p, n=1000, seed=0, alpha=0.05) -> tuple[float, float]:
    y, p = np.asarray(y), np.asarray(p)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(y), (n, len(y)))
    accs = (y[idx] == p[idx]).mean(1)
    return float(np.quantile(accs, alpha / 2)), float(np.quantile(accs, 1 - alpha / 2))


def paired_diff_ci(y, p_a, p_b, n=1000, seed=0, alpha=0.05) -> tuple[float, float, float]:
    """Accuracy(a) - accuracy(b) on the same sessions, with a bootstrap interval."""
    y, a, b = map(np.asarray, (y, p_a, p_b))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(y), (n, len(y)))
    d = (y[idx] == a[idx]).mean(1) - (y[idx] == b[idx]).mean(1)
    return float((y == a).mean() - (y == b).mean()), float(np.quantile(d, alpha / 2)), float(np.quantile(d, 1 - alpha / 2))


def summarize(y, p, n_classes, n_boot=1000, seed=0) -> dict:
    lo, hi = bootstrap_ci(y, p, n_boot, seed)
    return {"n": int(len(y)), "accuracy": accuracy(y, p), "ci_low": lo, "ci_high": hi,
            "macro_f1": macro_f1(y, p, n_classes),
            "confusion": confusion_matrix(y, p, labels=list(range(n_classes))).tolist()}
