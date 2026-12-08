"""Features computed from a packet sequence (t, s).

Groups, matching Section 3.3 of the paper:
  totals   bytes up/down, duration, packet counts
  bursts   runs of same-direction packets less than burst_gap apart
  rounds   segments separated by idle gaps >= round_gap: one model call each
  raw      fixed-length sequence for the CNN; traffic aggregation matrix (TAM)
"""
from __future__ import annotations

import numpy as np

TOTALS = ["bytes_up", "bytes_down", "duration", "n_packets", "n_up", "n_down"]
BASELINE = ["bytes_up", "bytes_down", "duration"]


def totals(t, s) -> dict:
    up, down = s[s > 0], s[s < 0]
    return {"bytes_up": float(up.sum()), "bytes_down": float(-down.sum()),
            "duration": float(t[-1] - t[0]) if len(t) else 0.0,
            "n_packets": float(len(s)), "n_up": float(len(up)), "n_down": float(len(down))}


def bursts(t, s, gap: float) -> list[tuple[int, float, int, float, float]]:
    """(direction, bytes, packets, start, end) for each burst."""
    out = []
    if len(s) == 0:
        return out
    d = np.sign(s)
    start = 0
    for i in range(1, len(s) + 1):
        if i == len(s) or d[i] != d[start] or t[i] - t[i - 1] > gap:
            seg = s[start:i]
            out.append((int(d[start]), float(np.abs(seg).sum()), i - start, float(t[start]), float(t[i - 1])))
            start = i
    return out


def _stats(prefix: str, x) -> dict:
    x = np.asarray(x, dtype=float)
    if len(x) == 0:
        x = np.zeros(1)
    return {f"{prefix}_n": float(len(x)), f"{prefix}_mean": float(x.mean()), f"{prefix}_std": float(x.std()),
            f"{prefix}_max": float(x.max()), f"{prefix}_p50": float(np.median(x)),
            f"{prefix}_p90": float(np.percentile(x, 90))}


def burst_features(t, s, gap: float) -> dict:
    b = bursts(t, s, gap)
    up = [x[1] for x in b if x[0] > 0]
    down = [x[1] for x in b if x[0] < 0]
    f = {}
    f.update(_stats("burst_up_bytes", up))
    f.update(_stats("burst_down_bytes", down))
    f["burst_down_pkts_mean"] = float(np.mean([x[2] for x in b if x[0] < 0])) if down else 0.0
    return f


def rounds(t, s, gap: float) -> list[tuple[int, int]]:
    """Index ranges [i, j) of rounds: segments split at idle gaps >= gap."""
    if len(t) == 0:
        return []
    cuts = np.where(np.diff(t) >= gap)[0] + 1
    edges = [0, *cuts.tolist(), len(t)]
    return [(edges[k], edges[k + 1]) for k in range(len(edges) - 1)]


def round_features(t, s, gap: float) -> dict:
    rs = rounds(t, s, gap)
    up = np.array([s[i:j][s[i:j] > 0].sum() for i, j in rs], dtype=float)
    down = np.array([-s[i:j][s[i:j] < 0].sum() for i, j in rs], dtype=float)
    pauses = np.array([t[rs[k + 1][0]] - t[rs[k][1] - 1] for k in range(len(rs) - 1)], dtype=float)
    dur = float(t[-1] - t[0]) if len(t) > 1 else 1e-9
    f = {"rounds_n": float(len(rs))}
    f.update(_stats("pause", pauses))
    f["pause_total_frac"] = float(pauses.sum() / dur) if dur > 0 else 0.0
    f.update(_stats("round_up", up))
    f.update(_stats("round_down", down))
    # how fast the uploaded context grows from one round to the next
    if len(up) >= 2:
        k = np.arange(len(up))
        f["upload_growth"] = float(np.polyfit(k, up, 1)[0])
    else:
        f["upload_growth"] = 0.0
    third = t[0] + 2 * dur / 3
    f["down_last_third"] = float(-s[(t >= third) & (s < 0)].sum())
    f["up_first_round"] = float(up[0]) if len(up) else 0.0
    return f


def handcrafted(t, s, burst_gap: float, round_gap: float) -> dict:
    f = totals(t, s)
    f.update(burst_features(t, s, burst_gap))
    f.update(round_features(t, s, round_gap))
    return f


def feature_matrix(traces, burst_gap: float, round_gap: float) -> tuple[np.ndarray, list[str]]:
    rows = [handcrafted(tr.t, tr.s, burst_gap, round_gap) for tr in traces]
    names = list(rows[0].keys())
    X = np.array([[r[n] for n in names] for r in rows], dtype=np.float64)
    return X, names


def feature_group(name: str) -> str:
    if name in TOTALS:
        return "totals"
    if name.startswith("burst"):
        return "bursts"
    return "rounds"


def sequence(t, s, length: int) -> np.ndarray:
    """2 x length array: signed size / 1500 and log inter-arrival time; zero-padded."""
    x = np.zeros((2, length), dtype=np.float32)
    n = min(len(s), length)
    if n:
        x[0, :n] = s[:n] / 1500.0
        iat = np.diff(t[:n], prepend=t[0])
        x[1, :n] = np.log1p(iat * 1000.0)   # milliseconds, log-scaled
    return x


def tam(t, s, slot: float, n_slots: int) -> np.ndarray:
    """Traffic aggregation matrix: packets per time slot, per direction (2 x n_slots)."""
    m = np.zeros((2, n_slots), dtype=np.float32)
    if len(t):
        idx = np.minimum((t - t[0]) // slot, n_slots - 1).astype(int)
        np.add.at(m[0], idx[s > 0], 1)
        np.add.at(m[1], idx[s < 0], 1)
    return np.log1p(m)


def prefix(t, s, frac: float):
    """The first `frac` of a session, by time."""
    if len(t) == 0:
        return t, s
    cut = t[0] + frac * (t[-1] - t[0])
    keep = t <= cut
    keep[0] = True
    return t[keep], s[keep]
