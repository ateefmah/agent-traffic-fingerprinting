"""Repository-grouped cross-validation.

With R repositories and F folds, the repositories are shuffled once (seeded)
and split into F groups. In fold k, group k is the test set, one repository
from group k+1 is the validation set, and everything else is training data.
Every repository is tested exactly once, and no test repository is ever used
for training, tuning, or early stopping.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..features import features as F
from ..models.classical import fit_logreg, fit_rf
from ..models.nets import NetClassifier

MODELS = ["logreg", "rf", "cnn", "tam"]


@dataclass
class Fold:
    k: int
    train: np.ndarray
    val: np.ndarray
    test: np.ndarray
    test_repos: list
    val_repo: str


def repo_folds(repos: list[str], n_folds: int, seed: int) -> list[Fold]:
    repos = np.asarray(repos)
    uniq = sorted(set(repos))
    rng = np.random.default_rng(seed)
    rng.shuffle(uniq)
    groups = [list(g) for g in np.array_split(uniq, n_folds)]
    folds = []
    for k in range(n_folds):
        test_repos = groups[k]
        val_repo = groups[(k + 1) % n_folds][0]
        test = np.where(np.isin(repos, test_repos))[0]
        val = np.where(repos == val_repo)[0]
        train = np.where(~np.isin(repos, test_repos + [val_repo]))[0]
        folds.append(Fold(k, train, val, test, list(test_repos), str(val_repo)))
    return folds


def random_folds(y: np.ndarray, n_folds: int, seed: int) -> list[Fold]:
    """Session-level stratified split (repositories leak across folds). For comparison only."""
    from sklearn.model_selection import StratifiedKFold
    skf = StratifiedKFold(n_splits=n_folds, shuffle=True, random_state=seed)
    out = []
    for k, (tr, te) in enumerate(skf.split(np.zeros(len(y)), y)):
        rng = np.random.default_rng(seed + k)
        tr = rng.permutation(tr)
        n_val = max(len(tr) // 8, 4)
        out.append(Fold(k, np.sort(tr[n_val:]), np.sort(tr[:n_val]), te, [], ""))
    return out


class Reps:
    """Representations of a list of traces, computed once and cached."""

    def __init__(self, traces, cfg):
        self.traces, self.cfg = traces, cfg
        self._hand, self._seq, self._tam = {}, None, None
        self.names = None

    def hand(self, round_gap: float) -> np.ndarray:
        if round_gap not in self._hand:
            X, self.names = F.feature_matrix(self.traces, self.cfg["features"]["burst_gap_s"], round_gap)
            self._hand[round_gap] = X
        return self._hand[round_gap]

    def baseline(self) -> np.ndarray:
        X = self.hand(self.cfg["features"]["round_gap_candidates_s"][0])
        return X[:, [self.names.index(n) for n in F.BASELINE]]

    def seq(self) -> np.ndarray:
        if self._seq is None:
            L = int(self.cfg["features"]["seq_len"])
            self._seq = np.stack([F.sequence(tr.t, tr.s, L) for tr in self.traces])
        return self._seq

    def tam(self) -> np.ndarray:
        if self._tam is None:
            f = self.cfg["features"]
            self._tam = np.stack([F.tam(tr.t, tr.s, f["tam_slot_s"], int(f["tam_slots"])) for tr in self.traces])
        return self._tam


def run(train_reps: Reps, test_reps: Reps, y: np.ndarray, folds: list[Fold], cfg, models=MODELS,
        seed: int = 0, n_classes: int = 4, log=lambda *a: None) -> dict:
    """Train on train_reps, predict on test_reps (the same sessions, possibly
    transformed differently, e.g. a defense applied only at test time).
    Returns {model: {"pred": array, "fold": array, "info": [...], ...}}."""
    n = len(y)
    out = {m: {"pred": np.full(n, -1), "fold": np.full(n, -1), "info": []} for m in models}
    out_imp = []
    mcfg = cfg["models"]
    for fd in folds:
        tr, va, te = fd.train, fd.val, fd.test
        if "logreg" in models:
            Xtr, Xte = train_reps.baseline(), test_reps.baseline()
            m, info = fit_logreg(Xtr[tr], y[tr], Xtr[va], y[va], mcfg["logreg"], seed)
            out["logreg"]["pred"][te] = m.predict(Xte[te])
            out["logreg"]["info"].append(info)
        if "rf" in models:
            # choose the round-gap threshold on validation data
            best = None
            for g in cfg["features"]["round_gap_candidates_s"]:
                Xg = train_reps.hand(g)
                m, info = fit_rf(Xg[tr], y[tr], Xg[va], y[va], {**mcfg["random_forest"],
                                 "max_features": ["sqrt"], "min_samples_leaf": [1]}, seed)
                if best is None or info["val_acc"] > best[0]:
                    best = (info["val_acc"], g)
            g = best[1]
            Xtr, Xte = train_reps.hand(g), test_reps.hand(g)
            m, info = fit_rf(Xtr[tr], y[tr], Xtr[va], y[va], mcfg["random_forest"], seed)
            info["round_gap"] = g
            out["rf"]["pred"][te] = m.predict(Xte[te])
            out["rf"]["info"].append(info)
            out_imp.append(dict(zip(train_reps.names, m.feature_importances_.tolist())))
        for name, rep in (("cnn", "seq"), ("tam", "tam")):
            if name not in models:
                continue
            Xtr, Xte = getattr(train_reps, rep)(), getattr(test_reps, rep)()
            c = mcfg[name]
            net = NetClassifier(n_classes, c["lr"], c["batch_size"], c["max_epochs"], c["patience"],
                                seed=seed + fd.k).fit(Xtr[tr], y[tr], Xtr[va], y[va])
            out[name]["pred"][te] = net.predict(Xte[te])
            out[name]["info"].append(net.info)
        for m in models:
            out[m]["fold"][te] = fd.k
        log(f"    fold {fd.k}: " + " ".join(
            f"{m}={np.mean(out[m]['pred'][te] == y[te]):.2f}" for m in models))
    if out_imp:
        out["rf"]["importances"] = out_imp
    return out
