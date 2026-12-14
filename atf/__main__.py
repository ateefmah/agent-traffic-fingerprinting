"""Command line: `python -m atf <command>`. See README.md for the full workflow."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys

from . import config as config_mod

DOCKERFILES = {"claude_code": "docker/claude-code.Dockerfile", "cursor": "docker/cursor.Dockerfile"}


def _cfg(a):
    return config_mod.load(overrides=a.config or [])


def _agents(cfg, a):
    return [a.agent] if a.agent else sorted(cfg.enabled_agents)


def cmd_freeze(a):
    hashes = config_mod.freeze()
    print(json.dumps(hashes, indent=2))
    print(f"Protocol frozen -> {config_mod.FREEZE_FILE}. Commit it before collecting data.")


def cmd_check_protocol(a):
    changed = config_mod.check_frozen()
    if changed:
        print("Protocol files changed since freeze:\n  " + "\n  ".join(changed))
        return 1
    print("Protocol unchanged since freeze.")


def cmd_prepare(a):
    from .prepare import tasks
    m = tasks.prepare(_cfg(a), only=a.only)
    bad = [(r, t) for r, e in m.items() for t, res in e["tasks"].items() if not res.get("ok")]
    print(f"{sum(len(e['tasks']) for e in m.values()) - len(bad)} starting copies ready; {len(bad)} failed")
    for r, t in bad:
        print(f"  FAILED {r}/{t}: {m[r]['tasks'][t].get('reason')}")
    return 1 if bad else 0


def cmd_build_image(a):
    cfg = _cfg(a)
    builds = []
    for agent in _agents(cfg, a):
        cmd = ["docker", "build", "-f", DOCKERFILES[agent], "-t", cfg["agents"][agent]["image"]]
        if a.version and agent == "claude_code":
            cmd += ["--build-arg", f"CLAUDE_CODE_VERSION={a.version}"]
        builds.append(cmd)
    if cfg["collection"].get("capture", "host") == "sidecar":
        builds.append(["docker", "build", "-f", "docker/capture.Dockerfile", "-t",
                       cfg["collection"]["capture_image"]])
    for cmd in builds:
        print(" ".join(cmd + ["."]))
        r = subprocess.run(cmd + ["."], cwd=cfg.root)
        if r.returncode:
            return r.returncode


def cmd_plan(a):
    from .harness import plan
    cfg = _cfg(a)
    changed = config_mod.check_frozen()
    if changed and not a.allow_unfrozen:
        print("Refusing to plan: protocol not frozen or changed:\n  " + "\n  ".join(changed))
        return 1
    p = plan.build(cfg, a.rounds)
    plan.write(p, cfg.path("data") / "run_plan.csv")
    print(f"{len(p)} runs in {max(r['round'] for r in p) + 1} rounds -> data/run_plan.csv")


def cmd_pilot(a):
    from .harness import driver, plan
    from .traces import extract
    cfg = _cfg(a)
    pairs = sorted(r["name"] for r in cfg.repos)[: int(cfg["collection"]["pilot_repos"])]
    rows = [r for r in plan.build(cfg, 1) if r["repo"] in pairs]
    for i, r in enumerate(rows):
        r["order"], r["run_id"] = i, r["run_id"].replace("-r00", "-pilot")
    plan.write(rows, driver.Paths(cfg, pilot=True).plan)
    code = driver.collect(cfg, pilot=True)
    if code:
        return code
    root = extract.extract(cfg, pilot=True)
    rep = json.loads((root / "sni_report.json").read_text())
    print("\nServers contacted (bytes) per pilot run:")
    for rid, info in rep.items():
        print(f"  {rid}: " + ", ".join(f"{k}={v}" for k, v in sorted(info["bytes_by_server"].items(),
                                                                          key=lambda kv: -kv[1])))
    print("\nCheck that the model server carries most bytes and matches agents.*.server_names.\n"
          "Then record the usage (claude /usage) consumed by these runs to size the full plan.")


def cmd_collect(a):
    from .harness import driver
    return driver.collect(_cfg(a))


def cmd_status(a):
    cfg = _cfg(a)
    p = cfg.path("data") / "status.txt"
    print(p.read_text() if p.exists() else "no status yet")
    if (cfg.path("data") / "PAUSED").exists():
        print("PAUSED: " + (cfg.path("data") / "PAUSED").read_text())


def cmd_extract(a):
    from .traces import extract
    extract.extract(_cfg(a), pilot=a.pilot, dataset=a.dataset)


def cmd_synth(a):
    from .synthetic import simulate
    simulate.generate(_cfg(a), runs_per_pair=a.runs, dataset=a.dataset)


def cmd_analyze(a):
    from .eval import analyze
    cfg = _cfg(a)
    for agent in _agents(cfg, a):
        analyze.analyze(cfg, a.dataset, agent, quick=a.quick)


def cmd_defend(a):
    from .eval import analyze
    cfg = _cfg(a)
    for agent in _agents(cfg, a):
        analyze.defend(cfg, a.dataset, agent, only=a.only)


def cmd_report(a):
    from .report import report
    cfg = _cfg(a)
    report.build(cfg, a.dataset, a.agent or "claude_code")


def cmd_paper(a):
    cfg = _cfg(a)
    if not shutil.which("latexmk"):
        print("latexmk not found; install a TeX distribution")
        return 1
    return subprocess.run(["latexmk", "-pdf", "-interaction=nonstopmode", "-halt-on-error", "paper.tex"],
                          cwd=cfg.root / "paper").returncode


def main(argv=None):
    ap = argparse.ArgumentParser(prog="atf", description=__doc__)
    ap.add_argument("--config", action="append", help="override YAML merged over config/experiment.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        p = sub.add_parser(name, help=help_)
        p.set_defaults(fn=fn)
        return p

    add("freeze", cmd_freeze, "hash config + prompts into config/FROZEN.json")
    add("check-protocol", cmd_check_protocol, "fail if protocol files changed since freeze")
    p = add("prepare", cmd_prepare, "clone repos and build verified starting copies")
    p.add_argument("--only", nargs="*")
    p = add("build-image", cmd_build_image, "build the agent Docker image(s)")
    p.add_argument("--agent"); p.add_argument("--version", help="Claude Code version to pin")
    p = add("plan", cmd_plan, "write the randomized run plan")
    p.add_argument("--rounds", type=int); p.add_argument("--allow-unfrozen", action="store_true")
    add("pilot", cmd_pilot, "run one round on a few repos and report servers contacted")
    add("collect", cmd_collect, "run/resume the full plan (long-running)")
    add("status", cmd_status, "print collection status")
    p = add("extract", cmd_extract, "pcaps -> packet sequences")
    p.add_argument("--pilot", action="store_true"); p.add_argument("--dataset", default="real")
    p = add("synth", cmd_synth, "generate synthetic traces (pipeline testing only)")
    p.add_argument("--runs", type=int); p.add_argument("--dataset", default="synthetic")
    for name, fn, h in (("analyze", cmd_analyze, "attack evaluation"), ("defend", cmd_defend, "defense evaluation")):
        p = add(name, fn, h)
        p.add_argument("--dataset", default="real"); p.add_argument("--agent")
        if name == "analyze":
            p.add_argument("--quick", action="store_true", help="skip prefix and random-split experiments")
        else:
            p.add_argument("--only", nargs="*", choices=["front", "regulator", "tamaraw"])
    p = add("report", cmd_report, "write paper macros, tables and figures from results")
    p.add_argument("--dataset", default="real"); p.add_argument("--agent")
    add("paper", cmd_paper, "compile paper/paper.pdf")

    a = ap.parse_args(argv)
    sys.exit(a.fn(a) or 0)


if __name__ == "__main__":
    main()
