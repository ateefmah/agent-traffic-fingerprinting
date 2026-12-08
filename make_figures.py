"""Generate MOCK figures for the CMSC 614 paper. All numbers are synthetic placeholders."""
import numpy as np, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams.update({"font.family": "serif", "font.serif": ["Times", "DejaVu Serif"],
                     "font.size": 8, "axes.spines.top": False, "axes.spines.right": False,
                     "pdf.fonttype": 42, "ps.fonttype": 42})
OUT = "figures/"
tasks = ["Debug", "Refactor", "Tests", "Auth"]

# Fig 1: confusion matrix, Claude Code, CNN, pooled over 5 repo-grouped folds (250 sessions/class)
cm = np.array([[211, 27, 8, 4],
               [31, 202, 11, 6],
               [6, 9, 224, 11],
               [2, 5, 19, 224]])
assert (cm.sum(1) == 250).all() and cm.trace() == 861
fig, ax = plt.subplots(figsize=(3.2, 2.7))
pct = cm / cm.sum(1, keepdims=True) * 100
im = ax.imshow(pct, cmap="Blues", vmin=0, vmax=100)
for i in range(4):
    for j in range(4):
        ax.text(j, i, f"{pct[i,j]:.1f}", ha="center", va="center",
                color="white" if pct[i, j] > 50 else "black")
ax.set_xticks(range(4), tasks, fontsize=7, rotation=20); ax.set_yticks(range(4), tasks, fontsize=7)
ax.set_xlabel("Predicted task"); ax.set_ylabel("True task")
for s in ax.spines.values(): s.set_visible(False)
fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04, label="% of true class")
fig.tight_layout(); fig.savefig(OUT + "confusion.pdf"); plt.close(fig)

# Fig 2: accuracy vs. fraction of session observed
frac = [10, 25, 50, 100]
series = {"CNN (Claude Code)": [47.3, 63.8, 78.9, 86.1], "RF (Claude Code)": [41.0, 55.2, 69.7, 78.4],
          "CNN (Cursor)": [42.6, 57.1, 71.4, 79.3], "RF (Cursor)": [37.9, 50.3, 63.2, 71.0]}
styles = [("#1f4e9c", "-", "o"), ("#1f4e9c", "--", "s"), ("#c2571a", "-", "o"), ("#c2571a", "--", "s")]
fig, ax = plt.subplots(figsize=(3.3, 2.3))
for (name, ys), (c, ls, m) in zip(series.items(), styles):
    ax.plot(frac, ys, color=c, ls=ls, marker=m, ms=3.5, lw=1.3, label=name)
ax.axhline(25, color="gray", lw=0.8, ls=":"); ax.text(10, 27, "random guess", ha="left", color="gray", fontsize=7)
ax.set_xticks(frac); ax.set_xlabel("% of session observed"); ax.set_ylabel("Accuracy (%)"); ax.set_ylim(0, 100)
ax.legend(frameon=True, facecolor="white", edgecolor="none", framealpha=1, fontsize=6.5, loc="lower right")
fig.tight_layout(); fig.savefig(OUT + "early.pdf"); plt.close(fig)

# Fig 3: defense tradeoff, Claude Code, best adaptive attacker (max of retrained CNN and RF-matrix attack)
front = dict(bw=[0, 18, 35, 62, 95], lat=[0, 0, 0, 0, 0], acc=[86.1, 80.4, 74.9, 66.2, 58.7])
reg = dict(bw=[0, 6, 11, 19, 28], lat=[0, 9, 17, 31, 52], acc=[86.1, 69.5, 57.3, 46.8, 39.1])
tam = dict(bw=[148], lat=[96], acc=[29.4])
fig, axes = plt.subplots(1, 2, figsize=(6.8, 2.3), sharey=True)
for ax, key, lab in [(axes[0], "bw", "Bandwidth overhead (%)"), (axes[1], "lat", "Latency overhead (%)")]:
    ax.plot(front[key], front["acc"], "-o", color="#1f4e9c", ms=3.5, lw=1.3, label="FRONT-style padding")
    ax.plot(reg[key], reg["acc"], "-s", color="#c2571a", ms=3.5, lw=1.3, label="RegulaTor-style shaping")
    ax.plot(tam[key], tam["acc"], "D", color="#3a7d44", ms=5, label="Tamaraw-style constant rate")
    ax.axhline(25, color="gray", lw=0.8, ls=":")
    ax.set_xlabel(lab); ax.set_ylim(0, 100)
axes[0].set_ylabel("Adaptive attack accuracy (%)")
axes[0].legend(frameon=False, fontsize=6.5, loc="upper right")
fig.tight_layout(); fig.savefig(OUT + "defense.pdf"); plt.close(fig)
print("ok")
