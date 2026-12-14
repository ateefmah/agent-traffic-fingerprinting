"""Load the experiment configuration and resolve paths."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TASKS = ["debugging", "refactoring", "writing_tests", "adding_auth"]
TASK_LABELS = {
    "debugging": "Debugging",
    "refactoring": "Refactoring",
    "writing_tests": "Writing tests",
    "adding_auth": "Adding auth",
}


@dataclass
class Config:
    raw: dict
    repos: list[dict]
    root: Path = ROOT

    def __getitem__(self, key):
        return self.raw[key]

    def path(self, key: str) -> Path:
        p = Path(self.raw["paths"][key])
        return p if p.is_absolute() else self.root / p

    @property
    def tasks(self) -> list[str]:
        return list(self.raw["tasks"])

    @property
    def enabled_agents(self) -> dict[str, dict]:
        return {k: v for k, v in self.raw["agents"].items() if v.get("enabled")}

    def repo(self, name: str) -> dict:
        for r in self.repos:
            if r["name"] == name:
                return r
        raise KeyError(name)

    def prompt(self, task: str, repo: dict) -> str:
        template = (self.root / "prompts" / f"{task}.txt").read_text().strip()
        return template.format(
            module=repo["module"], test_file=repo["test_file"], auth_module=repo["auth_module"]
        )


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(config_path: str | Path | None = None, repos_path: str | Path | None = None,
         overrides: list[str | Path] = ()) -> Config:
    """Load config/experiment.yaml, then apply override files in order."""
    config_path = Path(config_path or ROOT / "config" / "experiment.yaml")
    repos_path = Path(repos_path or ROOT / "config" / "repos.yaml")
    raw = yaml.safe_load(config_path.read_text())
    for o in overrides:
        raw = _merge(raw, yaml.safe_load(Path(o).read_text()) or {})
    repos = yaml.safe_load(repos_path.read_text())["repos"]
    root = ROOT
    return Config(raw=raw, repos=repos, root=root)


def protocol_files() -> list[Path]:
    """Files whose contents define the preregistered protocol."""
    files = [ROOT / "config" / "experiment.yaml", ROOT / "config" / "repos.yaml"]
    # collection overrides (e.g. a gateway config) are protocol too; demo.yaml
    # and *.example.yaml templates are not
    files += sorted(p for p in (ROOT / "config").glob("*.yaml")
                    if p.name not in ("experiment.yaml", "repos.yaml", "demo.yaml")
                    and not p.name.endswith(".example.yaml"))
    files += sorted((ROOT / "prompts").glob("*.txt"))
    return files


def protocol_hashes() -> dict[str, str]:
    return {
        str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in protocol_files()
    }


FREEZE_FILE = ROOT / "config" / "FROZEN.json"


def freeze() -> dict:
    hashes = protocol_hashes()
    FREEZE_FILE.write_text(json.dumps(hashes, indent=2) + "\n")
    return hashes


def check_frozen() -> list[str]:
    """Return the protocol files that changed since `atf freeze` (empty if unchanged)."""
    if not FREEZE_FILE.exists():
        return ["<not frozen: run `atf freeze` before collecting data>"]
    frozen = json.loads(FREEZE_FILE.read_text())
    current = protocol_hashes()
    return sorted(k for k in set(frozen) | set(current) if frozen.get(k) != current.get(k))
