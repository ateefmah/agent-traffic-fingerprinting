"""Traffic-analysis defenses, simulated on recorded packet sequences.

Every defense takes a trace (t, s) and returns the defended trace plus the
time at which the last real byte is delivered, so both costs can be measured:

  bandwidth overhead = defended bytes / original bytes - 1
  latency overhead   = time last real byte delivered / original duration - 1

Data is carried in fixed-size cells (cell_bytes), as in the original designs.

FRONT     (Gong & Wang, USENIX Security 2020): zero-delay. Each side adds a
          random number of dummy cells at times drawn from a Rayleigh
          distribution, concentrating noise near the start of the trace.
RegulaTor (Holland & Hopper, PoPETs 2022): download cells are sent at a rate
          that starts at R after a traffic surge and decays by D per second,
          with dummy cells filling an empty queue; upload cells are paced by
          the download rate (one per U download cells) and never delayed by
          more than C seconds.
Tamaraw   (Cai et al., CCS 2014): both directions send at a constant rate
          (one cell every rho_out / rho_in seconds) with dummies when idle,
          and the number of cells is padded to a multiple of L.

These were designed for web browsing, where downloads dominate. Agent traffic
has large uploads (the whole conversation is resent every round), slow small
downloads (streamed tokens), and long idle pauses, so the parameter ranges in
config/experiment.yaml are re-tuned for it.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass
class Defended:
    t: np.ndarray
    s: np.ndarray
    bytes_orig: float
    bytes_def: float
    dur_orig: float
    dur_def: float


def to_cells(t, s, cell: int):
    """Split packets into cells: (times, directions), one entry per cell."""
    n = np.maximum(1, np.ceil(np.abs(s) / cell)).astype(int)
    return np.repeat(t, n), np.repeat(np.sign(s).astype(int), n)


def _finish(t_out, d_out, cell, t, s, last_real) -> Defended:
    t_out, d_out = np.asarray(t_out, dtype=float), np.asarray(d_out, dtype=int)
    order = np.argsort(t_out, kind="stable")
    t_out, d_out = t_out[order], d_out[order]
    t0 = t[0] if len(t) else 0.0
    return Defended(t_out - t0, (d_out * cell).astype(np.int32), float(np.abs(s).sum()),
                    float(len(d_out) * cell), float(t[-1] - t0) if len(t) else 0.0,
                    float(last_real - t0))


def front(t, s, p, cell, rng) -> Defended:
    ct, cd = to_cells(t, s, cell)
    times, dirs = [ct], [cd]
    for direction, n_max in ((1, p["n_client"]), (-1, p["n_server"])):
        n = int(rng.integers(1, int(n_max) + 1))
        w = rng.uniform(p["w_min"], p["w_max"])
        times.append(t[0] + rng.rayleigh(w, n))
        dirs.append(np.full(n, direction))
    return _finish(np.concatenate(times), np.concatenate(dirs), cell, t, s, last_real=ct.max())


def regulator(t, s, p, cell, rng) -> Defended:
    ct, cd = to_cells(t, s, cell)
    down_arr = ct[cd < 0]
    up_arr = ct[cd > 0]
    R, D, T, U, C, R_min = (float(p[k]) for k in ("R", "D", "T", "U", "C", "R_min"))
    out_t, out_d = [], []
    last_real = ct.max() if len(ct) else 0.0

    # ---- download: decaying-rate schedule with dummies ----
    q = deque()
    i, n = 0, len(down_arr)
    clock = down_arr[0] if n else t[0]
    surge = clock
    while i < n or q:
        while i < n and down_arr[i] <= clock:
            q.append(down_arr[i]); i += 1
        rate = R * D ** (clock - surge)
        if len(q) > T * rate or rate < R_min:
            if not q:                       # idle and decayed: wait for the next surge
                if i >= n:
                    break
                clock = down_arr[i]
                surge = clock
                continue
            surge, rate = clock, R          # backlog: restart the surge
        out_t.append(clock); out_d.append(-1)
        if q:
            q.popleft()
            last_real = max(last_real, clock)
        clock += 1.0 / rate
    sent_down = np.asarray([x for x, d in zip(out_t, out_d) if d < 0])

    # ---- upload: one cell per U download cells, real cells delayed at most C ----
    slots = sent_down[::max(1, int(round(U)))] if len(sent_down) else np.zeros(0)
    pending = deque(up_arr.tolist())
    real_up = []
    for slot in slots:
        while pending and pending[0] + C <= slot:   # waited too long: send now
            tt = pending.popleft() + C
            out_t.append(tt); out_d.append(1); real_up.append(tt)
        if pending and pending[0] <= slot:           # real cell rides this slot
            pending.popleft(); real_up.append(slot)
        out_t.append(slot); out_d.append(1)          # real or dummy, same on the wire
    while pending:
        tt = pending.popleft() + C
        out_t.append(tt); out_d.append(1); real_up.append(tt)
    if real_up:
        last_real = max(last_real, max(real_up))
    return _finish(out_t, out_d, cell, t, s, last_real)


def tamaraw(t, s, p, cell, rng) -> Defended:
    ct, cd = to_cells(t, s, cell)
    out_t, out_d = [], []
    last_real = 0.0
    start = ct.min()
    for direction, rho in ((1, float(p["rho_out"])), (-1, float(p["rho_in"]))):
        arr = np.sort(ct[cd == direction])
        # constant-rate FIFO: cell k leaves at max(arrival, previous departure + rho)
        dep = np.empty(len(arr))
        prev = start - rho
        for k, a in enumerate(arr):
            prev = max(a, prev + rho)
            # snap to the constant-rate grid
            prev = start + np.ceil((prev - start) / rho - 1e-9) * rho
            dep[k] = prev
        end_real = dep[-1] if len(dep) else start
        last_real = max(last_real, end_real)
        total = int(np.ceil((end_real - start) / rho)) + 1
        L = int(p["L"])
        total = int(np.ceil(total / L) * L)
        grid = start + np.arange(total) * rho
        out_t.append(grid); out_d.append(np.full(total, direction))
    # both directions keep sending until the later one finishes
    end = max(g[-1] for g in out_t)
    for k, (direction, rho) in enumerate(((1, float(p["rho_out"])), (-1, float(p["rho_in"])))):
        g = out_t[k]
        if g[-1] < end:
            extra = g[-1] + rho * np.arange(1, int((end - g[-1]) / rho) + 1)
            out_t[k] = np.concatenate([g, extra])
            out_d[k] = np.full(len(out_t[k]), direction)
    return _finish(np.concatenate(out_t), np.concatenate(out_d), cell, t, s, last_real)


DEFENSES = {"front": front, "regulator": regulator, "tamaraw": tamaraw}


def apply(name: str, traces, params: dict, cell: int, seed: int):
    """Defend every trace. Returns (defended_traces, bandwidth_overhead_%, latency_overhead_%)."""
    from ..traces.store import Trace
    fn = DEFENSES[name]
    out, b0, b1, d0, d1 = [], 0.0, 0.0, 0.0, 0.0
    for i, tr in enumerate(traces):
        rng = np.random.default_rng(seed * 100003 + i)
        d = fn(tr.t, tr.s, params, cell, rng)
        out.append(Trace(tr.run_id, tr.agent, tr.repo, tr.task, d.t, d.s, tr.meta))
        b0 += d.bytes_orig; b1 += d.bytes_def; d0 += d.dur_orig; d1 += max(d.dur_def, d.dur_orig)
    return out, 100.0 * (b1 / b0 - 1.0), 100.0 * (d1 / d0 - 1.0)
