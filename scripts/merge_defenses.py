"""Merge defenses.json files from per-family `atf defend --only <family>` runs.

Running the three families as separate processes gives the same results as
one `atf defend` run (same settings, seeds, folds); this joins them in the
order `atf defend` uses.

    python scripts/merge_defenses.py OUT.json IN1.json IN2.json ...
"""
import json
import sys

ORDER = ["front", "regulator", "tamaraw"]

out_path, *inputs = sys.argv[1:]
parts = [json.load(open(p)) for p in inputs]
assert len({p["source"] for p in parts}) == 1 and len({p["cell_bytes"] for p in parts}) == 1
settings = [s for p in parts for s in p["settings"]]
settings.sort(key=lambda s: ORDER.index(s["defense"]))  # stable: keeps setting order within a family
merged = {"source": parts[0]["source"], "cell_bytes": parts[0]["cell_bytes"], "settings": settings}
json.dump(merged, open(out_path, "w"), indent=2)
print(f"{len(settings)} settings -> {out_path}")
