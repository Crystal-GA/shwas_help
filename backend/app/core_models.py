"""Deployed neural architectures and issue-time-safe inference helpers."""

import copy, math
from collections import deque
import numpy as np
import torch
from torch import nn


class Scale:
    def fit(self, x):
        x = np.asarray(x, dtype=float)
        with np.errstate(invalid="ignore"):
            count = np.isfinite(x).sum(axis=0)
            self.mean = np.nansum(x, axis=0) / np.maximum(count, 1)
            self.std = np.sqrt(
                np.nansum((x - self.mean) ** 2, axis=0) / np.maximum(count, 1)
            )
        self.std = np.where(self.std > 1e-6, self.std, 1.0)
        return self

    def fill(self, x, mask=True):
        z = (np.asarray(x, dtype=float) - self.mean) / self.std
        good = np.isfinite(z)
        z = np.where(good, z, 0.0)
        return (
            np.concatenate([z, good.astype(float)], axis=-1).astype("float32")
            if mask
            else z.astype("float32")
        )

    def target(self, y):
        return ((y - self.mean) / self.std).astype("float32")

    def restore(self, y):
        return np.maximum(0, np.asarray(y) * self.std + self.mean)


class HistoryGRU(nn.Module):
    def __init__(self, sequence_features, context_features, outputs, hidden=24):
        super().__init__()
        self.gru = nn.GRU(
            sequence_features, hidden, batch_first=True, bidirectional=True
        )
        self.head = nn.Sequential(
            nn.Linear(hidden * 2 + context_features, 48),
            nn.SiLU(),
            nn.Dropout(0.1),
            nn.Linear(48, outputs),
        )
        nn.init.zeros_(self.head[-1].weight)
        nn.init.zeros_(self.head[-1].bias)

    def forward(self, sequence, context, anchor):
        _, state = self.gru(sequence)
        return anchor + self.head(torch.cat([state[-2], state[-1], context], dim=1))


class QueryGNN(nn.Module):
    """One-hop directed donor-to-query graph; query pollutant history is optional only for outages."""

    def __init__(self, node_features, query_features, outputs=2):
        super().__init__()
        self.message = nn.Sequential(
            nn.Linear(node_features, 32), nn.SiLU(), nn.Linear(32, 32), nn.SiLU()
        )
        self.head = nn.Sequential(
            nn.Linear(32 + query_features, 48),
            nn.SiLU(),
            nn.Dropout(0.1),
            nn.Linear(48, outputs),
        )
        nn.init.zeros_(self.head[-1].weight)
        nn.init.zeros_(self.head[-1].bias)

    def forward(self, nodes, query, weights, anchor):
        aggregate = (self.message(nodes) * weights[:, :, None]).sum(dim=1)
        return anchor + self.head(torch.cat([aggregate, query], dim=1))


def predict_batches(model, inputs, batch=512):
    model.eval()
    out = []
    with torch.no_grad():
        for i in range(0, len(inputs[0]), batch):
            out.append(
                model(
                    *[
                        torch.as_tensor(x[i : i + batch], dtype=torch.float32)
                        for x in inputs
                    ]
                ).numpy()
            )
    return np.concatenate(out) if out else np.empty((0, 2))


def finite_quantile(scores, alpha):
    values = np.sort(np.asarray(scores, dtype=float))
    values = values[np.isfinite(values)]
    k = int(math.ceil((len(values) + 1) * (1 - alpha)))
    return float(values[k - 1]) if 1 <= k <= len(values) else None


def wind_weights(distances, dx, dy, u, v, active):
    w = np.where(active, 1 / np.maximum(np.asarray(distances), 0.1) ** 2, 0.0)
    if np.isfinite(u) and np.isfinite(v) and math.hypot(u, v) >= 0.5:
        alignment = (u * np.asarray(dx) + v * np.asarray(dy)) / np.maximum(
            np.asarray(distances) * math.hypot(u, v), 1e-6
        )
        w *= np.exp(np.clip(alignment * math.hypot(u, v) / 5, -2, 2))
    return (w / max(float(w.sum()), 1e-12)).astype("float32")


def integrated_gradients(model, inputs, output=0, steps=32):
    """Hold graph weights/anchors fixed; attribute the exact network's value/context channels."""
    model.eval()
    original = [torch.as_tensor(x[:1], dtype=torch.float32) for x in inputs]
    reference = [
        torch.zeros_like(x) if i < 2 else x.clone() for i, x in enumerate(original)
    ]
    # Preserve availability masks (the second half of encoded feature channels).
    for i in range(2):
        mid = original[i].shape[-1] // 2
        reference[i][..., mid:] = original[i][..., mid:]
    sums = [torch.zeros_like(x) for x in original[:2]]
    for fraction in np.linspace(0, 1, steps):
        point = [
            (a + float(fraction) * (b - a)).detach().requires_grad_(i < 2)
            for i, (a, b) in enumerate(zip(reference, original))
        ]
        value = model(*point)[0, output]
        grad = torch.autograd.grad(value, point[:2], allow_unused=True)
        for i, g in enumerate(grad):
            if g is not None:
                sums[i] += g.detach()
    contributions = [
        ((original[i] - reference[i]) * sums[i] / steps).detach().numpy().tolist()
        for i in range(2)
    ]
    with torch.no_grad():
        baseline = float(model(*reference)[0, output])
        prediction = float(model(*original)[0, output])
    return {
        "method": "integrated_gradients_fixed_masks_graph_and_anchor",
        "baseline_normalized": baseline,
        "prediction_normalized": prediction,
        "contributions_normalized": contributions,
        "completeness_residual": prediction
        - baseline
        - sum(np.asarray(a).sum() for a in contributions),
        "not_causal": True,
    }
