"""Logistic-regression baseline and random forest, tuned on a validation set."""
from __future__ import annotations

import itertools

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import FunctionTransformer, StandardScaler


def _logreg(C, seed):
    return make_pipeline(FunctionTransformer(np.log1p), StandardScaler(),
                         LogisticRegression(C=C, max_iter=5000, random_state=seed))


def _rf(n, max_features, leaf, seed):
    return RandomForestClassifier(n_estimators=n, max_features=max_features, min_samples_leaf=leaf,
                                  n_jobs=-1, random_state=seed)


def fit_logreg(Xtr, ytr, Xva, yva, cfg, seed):
    best = None
    for C in cfg["C"]:
        m = _logreg(C, seed).fit(Xtr, ytr)
        acc = (m.predict(Xva) == yva).mean()
        if best is None or acc > best[0]:
            best = (acc, C)
    final = _logreg(best[1], seed).fit(np.vstack([Xtr, Xva]), np.concatenate([ytr, yva]))
    return final, {"C": best[1], "val_acc": float(best[0])}


def fit_rf(Xtr, ytr, Xva, yva, cfg, seed):
    best = None
    for mf, leaf in itertools.product(cfg["max_features"], cfg["min_samples_leaf"]):
        mf_v = mf if isinstance(mf, str) else float(mf)
        m = _rf(cfg["n_estimators"], mf_v, leaf, seed).fit(Xtr, ytr)
        acc = (m.predict(Xva) == yva).mean()
        if best is None or acc > best[0]:
            best = (acc, mf_v, leaf)
    final = _rf(cfg["n_estimators"], best[1], best[2], seed).fit(
        np.vstack([Xtr, Xva]), np.concatenate([ytr, yva]))
    return final, {"max_features": best[1], "min_samples_leaf": best[2], "val_acc": float(best[0])}
