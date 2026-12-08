"""Turn captured pcaps into packet sequences for analysis.

For each finished run (final status "ok"), keep only the flows whose TLS
server name matches the agent's model server, merge them in time order, and
save the result. Also writes an SNI report listing every server each run
talked to, so the pilot can confirm which names carry model traffic.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import numpy as np

from ..config import Config
from ..harness.driver import Paths, final_status, read_attempts
from . import pcap as pcap_mod
from . import store


def model_trace(flows, server_names) -> tuple[np.ndarray, np.ndarray, int]:
    chosen = [f for f in flows if pcap_mod.matches(f.sni, server_names)]
    if not chosen:
        return np.zeros(0), np.zeros(0, dtype=np.int32), 0
    t = np.concatenate([np.asarray(f.times, dtype=np.float64) for f in chosen])
    s = np.concatenate([np.asarray(f.sizes, dtype=np.int32) for f in chosen])
    order = np.argsort(t, kind="stable")
    t, s = t[order], s[order]
    return t - t[0], s, len(chosen)


def extract(cfg: Config, pilot: bool = False, dataset: str = "real", log=print) -> Path:
    paths = Paths(cfg, pilot)
    attempts = read_attempts(paths.runs)
    done = final_status(attempts, int(cfg["collection"]["max_retries"]))
    last_ok = {a["run_id"]: a for a in attempts if a["status"] == "ok"}
    out_root = cfg.path("traces") / (dataset if not pilot else "pilot")
    rows, arrays, sni_report = [], {}, {}
    for rid, status in sorted(done.items()):
        if status != "ok":
            continue
        a = last_ok[rid]
        run_dir = paths.captures / rid
        pcap_path = run_dir / "capture.pcap"
        if not pcap_path.exists():
            log(f"{rid}: no capture, skipped")
            continue
        flows, other = pcap_mod.read_flows(str(pcap_path))
        # Server names are saved on first extraction, because truncating the
        # pcap to headers removes the ClientHello they came from.
        sni_file = run_dir / "flows_sni.json"
        if sni_file.exists():
            saved = json.loads(sni_file.read_text())
            for f in flows:
                f.sni = f.sni or saved.get(repr((f.client, f.server)))
        else:
            sni_file.write_text(json.dumps({repr((f.client, f.server)): f.sni for f in flows}))
        names = cfg["agents"][a["agent"]]["server_names"]
        t, s, n_flows = model_trace(flows, names)
        sni_report[rid] = {
            "servers": dict(Counter(f.sni or "<no SNI>" for f in flows)),
            "bytes_by_server": {k: int(v) for k, v in _bytes_by_sni(flows).items()},
            **other,
        }
        if len(t) == 0:
            log(f"{rid}: no packets to {names}; see sni_report.json")
            continue
        arrays[rid] = (t, s)
        rows.append({"run_id": rid, "agent": a["agent"], "repo": a["repo"], "task": a["task"],
                     "round": a["round"], "success": a["success"], "n_packets": len(t),
                     "duration_s": round(float(t[-1]), 3),
                     "bytes_up": int(s[s > 0].sum()), "bytes_down": int(-s[s < 0].sum()),
                     "n_flows": n_flows, "n_tool_calls": a.get("n_tool_calls")})
        trunc = int(cfg["collection"]["truncate_bytes"])
        if trunc and not (run_dir / "capture.truncated.pcap").exists():
            pcap_mod.truncate(str(pcap_path), str(run_dir / "capture.truncated.pcap"), trunc)
            pcap_path.unlink()  # keep headers only, as the ethics plan promises
            (run_dir / "capture.truncated.pcap").rename(pcap_path)
    store.save(out_root, rows, arrays, source="real")
    (out_root / "sni_report.json").write_text(json.dumps(sni_report, indent=2))
    log(f"{len(rows)} traces -> {out_root}")
    return out_root


def _bytes_by_sni(flows) -> Counter:
    c = Counter()
    for f in flows:
        c[f.sni or "<no SNI>"] += f.bytes_up + f.bytes_down
    return c
