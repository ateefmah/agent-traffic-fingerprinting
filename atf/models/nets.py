"""Convolutional classifiers.

DFNet follows Deep Fingerprinting (Sirinam et al., CCS 2018): four blocks of
two 1-D convolutions with batch norm, max pooling and dropout, then two dense
layers. Here each packet has two channels (signed size, log inter-arrival
time). The same network on a traffic aggregation matrix (packet counts per
time slot and direction) gives the robust TAM attack in the style of Shen et
al. (USENIX Security 2023).
"""
from __future__ import annotations

import copy

import numpy as np
import torch
from torch import nn


class DFNet(nn.Module):
    def __init__(self, in_ch: int, length: int, n_classes: int, filters=(32, 64, 128, 256)):
        super().__init__()
        layers, ch = [], in_ch
        for i, f in enumerate(filters):
            act = nn.ELU() if i == 0 else nn.ReLU()
            layers += [nn.Conv1d(ch, f, 8, padding=4), nn.BatchNorm1d(f), act,
                       nn.Conv1d(f, f, 8, padding=4), nn.BatchNorm1d(f), act,
                       nn.MaxPool1d(8, stride=4, padding=2), nn.Dropout(0.1)]
            ch = f
        self.features = nn.Sequential(*layers)
        with torch.no_grad():
            n_flat = self.features(torch.zeros(1, in_ch, length)).numel()
        self.head = nn.Sequential(
            nn.Flatten(), nn.Linear(n_flat, 512), nn.BatchNorm1d(512), nn.ReLU(), nn.Dropout(0.7),
            nn.Linear(512, 512), nn.BatchNorm1d(512), nn.ReLU(), nn.Dropout(0.5),
            nn.Linear(512, n_classes))

    def forward(self, x):
        return self.head(self.features(x))


class NetClassifier:
    """sklearn-like wrapper: fit with early stopping on a validation set."""

    def __init__(self, n_classes: int, lr=1e-3, batch_size=32, max_epochs=60, patience=8, seed=0):
        self.n_classes, self.lr, self.bs = n_classes, lr, batch_size
        self.max_epochs, self.patience, self.seed = max_epochs, patience, seed
        self.model = None
        self.info = {}

    def fit(self, Xtr, ytr, Xva, yva):
        torch.manual_seed(self.seed)
        rng = np.random.default_rng(self.seed)
        self.model = DFNet(Xtr.shape[1], Xtr.shape[2], self.n_classes)
        opt = torch.optim.Adam(self.model.parameters(), lr=self.lr)
        loss_fn = nn.CrossEntropyLoss()
        Xt, yt = torch.from_numpy(Xtr), torch.from_numpy(ytr.astype(np.int64))
        best, best_state, bad = (-1.0, np.inf), None, 0
        for epoch in range(self.max_epochs):
            self.model.train()
            order = rng.permutation(len(Xt))
            for i in range(0, len(order), self.bs):
                idx = order[i:i + self.bs]
                if len(idx) < 2:
                    continue  # batch norm needs >1 sample
                opt.zero_grad()
                loss = loss_fn(self.model(Xt[idx]), yt[idx])
                loss.backward()
                opt.step()
            va_logits = self._logits(Xva)
            va_acc = float((va_logits.argmax(1) == yva).mean())
            va_loss = float(loss_fn(torch.from_numpy(va_logits), torch.from_numpy(yva.astype(np.int64))))
            if (va_acc, -va_loss) > (best[0], -best[1]):
                best, best_state, bad = (va_acc, va_loss), copy.deepcopy(self.model.state_dict()), 0
                self.info = {"best_epoch": epoch, "val_acc": va_acc}
            else:
                bad += 1
                if bad >= self.patience:
                    break
        self.model.load_state_dict(best_state)
        return self

    def _logits(self, X, bs=64):
        self.model.eval()
        out = []
        with torch.no_grad():
            for i in range(0, len(X), bs):
                out.append(self.model(torch.from_numpy(X[i:i + bs])).numpy())
        return np.concatenate(out)

    def predict(self, X):
        return self._logits(X).argmax(1)
