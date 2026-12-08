"""On-disk format for packet sequences.

    data/traces/<dataset>/index.csv        one row per session
    data/traces/<dataset>/<run_id>.npz     t (seconds from first packet), s (signed bytes)
    data/traces/<dataset>/meta.json        {"source": "real" | "synthetic", ...}

Positive sizes are client -> server (upload), negative are server -> client.
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

INDEX_FIELDS = ["run_id", "agent", "repo", "task", "round", "success", "n_packets",
                "duration_s", "bytes_up", "bytes_down", "n_flows", "n_tool_calls"]


@dataclass
class Trace:
    run_id: str
    agent: str
    repo: str
    task: str
    t: np.ndarray
    s: np.ndarray
    meta: dict


def save(root: Path, rows: list[dict], arrays: dict[str, tuple[np.ndarray, np.ndarray]],
         source: str, extra_meta: dict | None = None) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for rid, (t, s) in arrays.items():
        np.savez_compressed(root / f"{rid}.npz", t=t.astype(np.float64), s=s.astype(np.int32))
    with open(root / "index.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=INDEX_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    (root / "meta.json").write_text(json.dumps({"source": source, **(extra_meta or {})}, indent=2))


def load(root: Path, agent: str | None = None) -> tuple[list[Trace], dict]:
    meta = json.loads((root / "meta.json").read_text())
    with open(root / "index.csv") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        if agent and r["agent"] != agent:
            continue
        z = np.load(root / f"{r['run_id']}.npz")
        out.append(Trace(r["run_id"], r["agent"], r["repo"], r["task"], z["t"], z["s"], r))
    return out, meta
