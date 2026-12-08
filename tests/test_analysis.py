import numpy as np
import pytest

from atf.defenses import defenses as D
from atf.eval import cv, metrics
from atf.features import features as F
from atf.harness import agent_output as AO
from atf.traces.store import Trace


def toy_trace(seed=0):
    rng = np.random.default_rng(seed)
    t, times, sizes = 0.0, [], []
    for r in range(5):
        for _ in range(30):
            t += 0.001; times.append(t); sizes.append(1448)
        t += 1.0
        for _ in range(40):
            t += 0.03; times.append(t); sizes.append(-int(rng.integers(90, 260)))
        t += 3.0
    return np.array(times), np.array(sizes, dtype=np.int32)


def test_rounds_and_features():
    t, s = toy_trace()
    assert len(F.rounds(t, s, 2.0)) == 5
    f = F.handcrafted(t, s, 0.05, 2.0)
    assert f["rounds_n"] == 5 and f["bytes_up"] == 5 * 30 * 1448
    assert abs(f["pause_mean"] - 3.03) < 0.05


def test_sequence_and_tam_shapes():
    t, s = toy_trace()
    assert F.sequence(t, s, 100).shape == (2, 100)
    m = F.tam(t, s, 0.25, 200)
    assert m.shape == (2, 200) and m.sum() > 0


def test_prefix():
    t, s = toy_trace()
    pt, ps = F.prefix(t, s, 0.5)
    assert pt[-1] <= t[0] + 0.5 * (t[-1] - t[0]) + 1e-9 and len(pt) < len(t)


@pytest.mark.parametrize("name,params", [
    ("front", {"n_client": 50, "n_server": 100, "w_min": 1, "w_max": 5}),
    ("regulator", {"R": 40, "D": 0.8, "T": 4, "U": 4, "C": 1.0, "R_min": 6}),
    ("tamaraw", {"rho_out": 0.002, "rho_in": 0.04, "L": 100}),
])
def test_defenses_carry_all_data(name, params):
    t, s = toy_trace()
    d = D.DEFENSES[name](t, s, params, 256, np.random.default_rng(0))
    cells_needed = np.maximum(1, np.ceil(np.abs(s) / 256)).sum()
    assert len(d.s) >= cells_needed                   # nothing dropped
    assert d.bytes_def >= d.bytes_orig                 # no free compression
    assert np.all(np.diff(d.t) >= 0)
    assert d.dur_def >= d.dur_orig - 1e-6
    if name == "front":
        assert d.dur_def == pytest.approx(d.dur_orig)  # zero delay


def test_repo_folds_never_leak():
    repos = [f"r{i}" for i in range(10) for _ in range(8)]
    folds = cv.repo_folds(repos, 5, seed=1)
    tested = []
    for fd in folds:
        tr = {repos[i] for i in fd.train}
        va = {repos[i] for i in fd.val}
        te = {repos[i] for i in fd.test}
        assert not (tr & te) and not (va & te) and not (tr & va)
        tested += sorted(te)
    assert sorted(tested) == sorted(set(repos))


def test_bootstrap_ci_contains_estimate():
    y = np.array([0, 1, 2, 3] * 25)
    p = y.copy(); p[:30] = (p[:30] + 1) % 4
    lo, hi = metrics.bootstrap_ci(y, p, 500, 0)
    assert lo <= metrics.accuracy(y, p) <= hi


def test_cv_runs_end_to_end():
    from atf import config
    cfg = config.load()
    cfg.raw["models"]["cnn"].update(max_epochs=2, patience=1)
    cfg.raw["models"]["tam"].update(max_epochs=2, patience=1)
    cfg.raw["models"]["random_forest"]["n_estimators"] = 20
    cfg.raw["features"].update(seq_len=200, tam_slots=100)
    traces, y = [], []
    for r in range(5):
        for k in range(8):
            t, s = toy_trace(r * 10 + k)
            task = k % 4
            s = s * (1 + task)  # make tasks separable
            traces.append(Trace(f"{r}-{k}", "a", f"repo{r}", str(task), t, s, {}))
            y.append(task)
    y = np.array(y)
    reps = cv.Reps(traces, cfg)
    folds = cv.repo_folds([tr.repo for tr in traces], 5, 0)
    out = cv.run(reps, reps, y, folds, cfg, cv.MODELS, 0, 4)
    for m in cv.MODELS:
        assert (out[m]["pred"] >= 0).all()
    assert metrics.accuracy(y, out["rf"]["pred"]) > 0.5


def test_agent_output_parsing():
    stream = "\n".join([
        '{"type":"system","subtype":"init","model":"claude-sonnet-5-5","claude_code_version":"2.1.0"}',
        '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Bash"},{"type":"text"}]}}',
        '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Edit"}]}}',
        '{"type":"result","subtype":"success","is_error":false,"num_turns":3,'
        '"usage":{"input_tokens":10,"output_tokens":20}}',
    ])
    s = AO.parse_stream(stream)
    assert s["n_tool_calls"] == 2 and s["num_turns"] == 3 and s["is_error"] is False
    assert not AO.usage_limited(s, "")


def test_usage_limit_detection():
    s = AO.parse_stream('{"type":"result","subtype":"error","is_error":true,'
                        '"result":"Claude AI usage limit reached|1900000000"}')
    assert AO.usage_limited(s, "")
    assert AO.reset_wait_seconds(s, "", 1800, now=1900000000 - 600) == 660
    s2 = AO.parse_stream('{"type":"result","is_error":true,"result":"API Error: Overloaded"}')
    assert AO.usage_limited(s2, "") and AO.reset_wait_seconds(s2, "", 1800) == 300
