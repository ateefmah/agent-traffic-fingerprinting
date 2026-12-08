"""Build the randomized run plan.

Runs are grouped into rounds. Each round contains exactly one run of every
(agent, repo, task) combination in a shuffled order, so stopping after any
whole round leaves a balanced dataset.
"""
from __future__ import annotations

import csv
import random
from pathlib import Path

from ..config import Config
from ..prepare.tasks import ready_pairs

FIELDS = ["order", "run_id", "round", "agent", "repo", "task"]


def build(cfg: Config, rounds: int | None = None) -> list[dict]:
    rounds = rounds or int(cfg["collection"]["runs_per_pair"])
    pairs = sorted(ready_pairs(cfg))
    # keep only repos with all four tasks, so classes stay balanced per repo
    by_repo: dict[str, set] = {}
    for r, t in pairs:
        by_repo.setdefault(r, set()).add(t)
    repos = sorted(r for r, ts in by_repo.items() if ts >= set(cfg.tasks))
    combos = [(a, r, t) for a in sorted(cfg.enabled_agents) for r in repos for t in cfg.tasks]
    rng = random.Random(cfg["seed"])
    plan, order = [], 0
    for k in range(rounds):
        batch = combos[:]
        rng.shuffle(batch)
        for a, r, t in batch:
            plan.append({"order": order, "run_id": f"{a}-{r}-{t}-r{k:02d}", "round": k,
                         "agent": a, "repo": r, "task": t})
            order += 1
    return plan


def write(plan: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(plan)


def read(path: Path) -> list[dict]:
    with open(path) as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["order"], r["round"] = int(r["order"]), int(r["round"])
    return rows
