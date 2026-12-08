# Inferring AI Coding-Agent Tasks from Encrypted Traffic

CMSC 614 research project (University of Maryland) by Harshil Agarwal and Ateef Mahmud.

We ask whether a passive network observer can tell which software-engineering task an AI coding agent is running (debugging, refactoring, writing tests, or adding authentication) from encrypted TLS metadata alone, and what it costs to hide that leak with padding and traffic shaping.

> **Status: draft with mock data.** Every number in the paper's results, tables, and figures is a synthetic placeholder. The experiment has not been run yet. The red banner in the PDF stays on until `\mockdatafalse` is set in `paper.tex`.

## Contents

| Path | What it is |
| --- | --- |
| `paper.tex` | The paper, using the official USENIX template |
| `usenix-2020-09.sty` | USENIX style file (must sit next to `paper.tex`) |
| `make_figures.py` | Generates the figures in `figures/` (currently from hard-coded mock numbers) |
| `figures/` | Confusion matrix, early-detection curve, defense tradeoff plot |
| `autonomous_experiment_prompt.md` | Instructions for a Claude Code session to run the full experiment unattended on a Claude subscription |

## Build the paper

```bash
python3 make_figures.py      # needs numpy and matplotlib
latexmk -pdf paper.tex
```

## Run the experiment

See `autonomous_experiment_prompt.md`. In short: a Linux machine with root, Docker, and `tcpdump`; Claude Code logged in with a Claude subscription; and `ANTHROPIC_API_KEY` left unset so runs draw on the subscription instead of paid API credits. Captures and extracted features are git-ignored and should not be committed.
