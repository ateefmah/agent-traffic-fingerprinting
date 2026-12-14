import threading
import time

from atf import config
from atf.harness import driver, plan as plan_mod


def _setup(tmp_path, monkeypatch, concurrency, fake):
    cfg = config.load()
    cfg.raw["paths"] = {**cfg.raw["paths"], "data": str(tmp_path), "captures": str(tmp_path / "cap")}
    cfg.raw["collection"] = {**cfg.raw["collection"], "concurrency": concurrency}
    rows = [{"order": i, "run_id": f"r{i}", "round": i // 4, "agent": "claude_code",
             "repo": "x", "task": cfg.tasks[i % 4]} for i in range(8)]
    plan_mod.write(rows, tmp_path / "run_plan.csv")
    monkeypatch.setattr(driver, "preflight", lambda cfg, agent: [])
    monkeypatch.setattr(driver, "run_session", fake)
    return cfg


def test_concurrent_collect_runs_each_once(tmp_path, monkeypatch):
    lock, active, peak = threading.Lock(), [0], [0]

    def fake(cfg, run, out_root, log=print):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1
        return {**run, "status": "ok", "success": True}

    cfg = _setup(tmp_path, monkeypatch, 3, fake)
    assert driver.collect(cfg, log=lambda *a: None) == 0
    rows = driver.read_attempts(tmp_path / "runs.csv")
    assert sorted(r["run_id"] for r in rows) == [f"r{i}" for i in range(8)]
    assert peak[0] == 3


def test_usage_limit_waits_then_retries(tmp_path, monkeypatch):
    seen = []

    def fake(cfg, run, out_root, log=print):
        seen.append(run["run_id"])
        if run["run_id"] == "r1" and seen.count("r1") == 1:
            return {**run, "status": "usage_limited", "retry_after_s": 120}
        return {**run, "status": "ok", "success": True}

    cfg = _setup(tmp_path, monkeypatch, 2, fake)
    sleeps = []
    assert driver.collect(cfg, log=lambda *a: None, sleep=sleeps.append) == 0
    assert sleeps == [120]
    assert seen.count("r1") == 2
    done = driver.final_status(driver.read_attempts(tmp_path / "runs.csv"), 2)
    assert len(done) == 8 and set(done.values()) == {"ok"}


def test_stop_file_finishes_in_flight_runs(tmp_path, monkeypatch):
    def fake(cfg, run, out_root, log=print):
        (tmp_path / "STOP").touch()
        return {**run, "status": "ok", "success": True}

    cfg = _setup(tmp_path, monkeypatch, 2, fake)
    assert driver.collect(cfg, log=lambda *a: None) == 0
    assert len(driver.read_attempts(tmp_path / "runs.csv")) == 2
