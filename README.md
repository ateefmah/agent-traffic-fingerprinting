# Inferring AI Coding-Agent Tasks from Encrypted Traffic

CMSC 614 research project (University of Maryland), Harshil Agarwal and Ateef Mahmud.

Can a passive network observer tell which software-engineering task an AI coding agent is doing (debugging, refactoring, writing tests, or adding authentication) from encrypted TLS metadata alone? And what does it cost to hide?

This repository is the whole study: it builds the tasks, runs the agent and captures its traffic, trains the attacks, simulates the defenses, and generates every number, table, and figure in the paper from the results.

> **Status:** real data collected. 400 Claude Code sessions (Claude Opus 5.5, medium effort; 10 repos × 4 tasks × 10 runs) were captured on 2026-12-13 through an organizational LLM gateway on macOS. See the last section of [docs/RUNBOOK.md](docs/RUNBOOK.md) and [DECISIONS.md](DECISIONS.md) for every deviation from the original plan. Results are in `results/real/claude_code/`, and the extracted traces they come from are in `data/traces/real/`. `make demo` still runs the pipeline on **synthetic** traces; the paper it produces carries a red "SYNTHETIC TEST DATA" banner.

## How it works

```
config/ + prompts/      the frozen protocol: 10 pinned repos, 4 tasks, settings
  │  atf prepare        clone repos, plant bugs, obfuscate modules, remove test files; verify each copy
  ▼
data/tasks/             40 verified starting copies (10 repos x 4 tasks)
  │  atf collect        per run: fresh container + network, tcpdump on its bridge,
  │                     Claude Code headless, checker judges success; waits out usage limits
  ▼
data/captures/          one pcap + agent log + diff + verdict per run
  │  atf extract        keep flows whose TLS SNI is api.anthropic.com -> (time, signed size)
  ▼
data/traces/real/       packet sequences
  │  atf analyze        LR baseline, random forest, DF-style CNN, TAM-CNN; repo-grouped CV,
  │                     falsification test, prefix and random-split experiments
  │  atf defend         FRONT, RegulaTor, Tamaraw simulated; attackers retrained on defended traffic
  ▼
results/real/           predictions + analysis.json + defenses.json
  │  atf report         macros, tables, figures
  ▼
paper/paper.pdf         `atf paper`
```

## Quick start

```bash
make install     # Python 3.10+; installs numpy, scikit-learn, torch, dpkt, matplotlib
make test        # unit tests
make demo        # whole pipeline on synthetic traces -> paper/paper.pdf (with banner)
```

`make demo` needs a TeX distribution with `latexmk` for the last step.

## Running the real experiment

Needs a Linux machine with root, Docker, and `tcpdump`, plus a Claude subscription. It uses the subscription's usage allowance rather than paid API credits, and pauses automatically whenever a usage limit is hit. Full steps, expected timeline, and troubleshooting: **[docs/RUNBOOK.md](docs/RUNBOOK.md)**. To have Claude Code run it unattended, use **[docs/autonomous_experiment_prompt.md](docs/autonomous_experiment_prompt.md)**.

```bash
make prepare && make freeze && git add config/FROZEN.json && git commit -m "Freeze protocol"
make image && make pilot          # check the pilot report before going on
make plan && make collect         # long-running; `make status` to check
make all                          # extract, analyze, defend, report, paper
```

## Layout

| Path | What it is |
| --- | --- |
| `config/experiment.yaml` | All settings: agents, collection, features, models, defenses |
| `config/repos.yaml` | The 10 repositories, pinned commits, target modules |
| `prompts/` | The four task prompts (frozen) |
| `atf/prepare/` | Bug planting (`mutate.py`), obfuscation (`messify.py`), copy builder, success checker |
| `atf/harness/` | Container + capture runner, run plan, resumable driver |
| `atf/traces/` | pcap parsing, TLS SNI, trace storage |
| `atf/features/`, `atf/models/`, `atf/eval/` | Features, classifiers, cross-validation, analysis |
| `atf/defenses/` | FRONT, RegulaTor and Tamaraw simulators |
| `atf/synthetic/` | Synthetic session generator (pipeline testing only) |
| `atf/report/` | Generates `paper/generated/*` and `paper/figures/*` |
| `paper/` | `paper.tex` (USENIX template); reads only generated files for results |
| `docker/` | Agent images |
| `tests/` | Unit tests |

## Integrity rules built into the code

- Protocol files are hashed by `atf freeze`; `atf plan` refuses to run if they changed.
- Test repositories are never used for training, tuning, or early stopping (`tests/test_analysis.py` checks the folds).
- The paper reads numbers only from generated files, and synthetic data turns on a banner automatically.
- The harness refuses to start if `ANTHROPIC_API_KEY` is set, so runs never bill API credits.
- Stored captures are cut to packet headers after extraction.
