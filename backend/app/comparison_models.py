"""Masked donor-graph inputs for the deployed spatial GNN."""

import hashlib, math
from datetime import timedelta
import numpy as np
import torch
from torch import nn
from app.expanded import *
from app.core_models import QueryGNN, wind_weights


def neighbor_ids(data, s, t, maximum=8, removed=()):
    if s not in data.coords:
        return []
    active = [
        o
        for o in data.donors
        if o != s
        and o not in removed
        and any(np.isfinite(data.latest(o, p, t)[0]) for p in POLS)
    ]
    return sorted(active, key=lambda o: (km(data.coords[s], data.coords[o]), o))[
        :maximum
    ]


def removal(data, t, fraction):
    seed = int(hashlib.sha256(f"42:{t}:{fraction}".encode()).hexdigest()[:8], 16)
    ids = np.random.default_rng(seed).permutation(data.donors)
    return set(ids[: math.ceil(fraction * len(ids))]) if fraction else set()


def spatial_item(data, s, t, duration=0, fraction=0):
    ids = neighbor_ids(data, s, t, removed=removal(data, t, fraction))
    if len(ids) < 3:
        return None
    lat, lon = data.coords[s]
    nodes = []
    dd = []
    dx = []
    dy = []
    anchor = []
    y = []
    query = [lat, lon, *calendar(t), float(duration)]
    for p in POLS:
        v, a = (
            data.latest(s, p, t - duration * HOUR, 72) if duration else (np.nan, np.nan)
        )
        query.extend([v, a + duration if np.isfinite(a) else np.nan])
    wv = data.weather_vector(s, t, t)
    query += wv
    for o in ids:
        olat, olon = data.coords[o]
        x = (lon - olon) * 111 * math.cos(math.radians(lat))
        yy = (lat - olat) * 111
        d = km(data.coords[s], data.coords[o])
        dx.append(x)
        dy.append(yy)
        dd.append(d)
        values = []
        ages = []
        for p in POLS:
            v, a = data.latest(o, p, t)
            values.append(v)
            ages.append(a)
        nodes.append(
            [x, yy, d]
            + values
            + ages
            + [data.value(o, p, t - h * HOUR) for p in POLS for h in (1, 3)]
        )
    while len(nodes) < 8:
        nodes.append([np.nan] * 31)
        dd.append(0)
        dx.append(0)
        dy.append(0)
    nodes = np.asarray(nodes, np.float32)
    active = np.arange(8) < len(ids)
    distance = wind_weights(dd, dx, dy, np.nan, np.nan, active)
    wind = wind_weights(dd, dx, dy, wv[2], wv[3], active)
    for j, p in enumerate(POLS):
        valid = np.isfinite(nodes[:, 3 + j]) & active
        w = distance * valid
        anchor.append(
            float(np.nansum(nodes[:, 3 + j] * w) / w.sum()) if w.sum() else np.nan
        )
        y.append(data.value(s, p, t))
    return dict(
        nodes=nodes,
        query=query,
        distance=distance,
        wind=wind,
        anchor=anchor,
        y=y,
        ids=ids,
        s=s,
        t=t,
        duration=duration,
        fraction=fraction,
    )


def spatial_inputs(ds, state, mode):
    return [
        state["nodes"].fill(ds["nodes"]),
        state["query"].fill(ds["query"]),
        ds["wind" if mode == "wind" else "distance"],
        np.nan_to_num(state["y"].target(ds["anchor"]), nan=0.0).astype(np.float32),
    ]
