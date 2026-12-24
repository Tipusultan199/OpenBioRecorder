"""The running signals for the screen: the last seconds, filtered for the eye and cut down to the width of a plot."""
from __future__ import annotations

import numpy as np

from .. import clock, units
from ..report import SHOW

FILTERS = {"EEG": (1.0, 40.0), "EMG": (20.0, 0.0)}      # pass bands on the screen in Hz; 0: no upper limit
MARGIN_S = 1.5                                          # extra data so that the filter has settled at the left edge


def band_pass(v: np.ndarray, rate: float, low: float, high: float) -> np.ndarray:
    """Keeps the frequencies between two limits, without a delay."""
    n = len(v)
    line = np.linspace(0, 1, n)[:, None]                # take out the line from the first to the last value: no jump
    ends = max(1, min(n // 10, int(rate * 0.1)))        # where the ends meet
    a, b = v[:ends].mean(axis=0), v[-ends:].mean(axis=0)
    spectrum = np.fft.rfft(v - (a + (b - a) * line), axis=0)
    f = np.fft.rfftfreq(n, 1.0 / rate)
    keep = np.clip((f - 0.5 * low) / (0.5 * low), 0, 1)
    if high:
        keep = keep * np.clip((1.25 * high - f) / (0.25 * high), 0, 1)
    return np.fft.irfft(spectrum * keep[:, None], n, axis=0)


def signals(rig, seconds: float = 10.0, bins: int = 500, filtered: bool = True) -> dict:
    """The last ``seconds`` of every stream as smallest and largest value per piece."""
    now = clock.now()
    out = []
    for feed in list(rig.feeds.values()):
        spec = feed.spec
        if spec.modality == "EYE_EVENTS" or not feed.count:
            continue
        show = [spec.channels.index(c) for c in SHOW.get(spec.modality, ()) if c in spec.channels] or \
            list(range(min(len(spec.channels), 64)))
        t, v = feed.ring.last(seconds + MARGIN_S, now)
        if len(t) < 4:
            continue
        settings = rig.study.sensor(feed.slot)
        v, unit, _ = units.convert(spec, np.asarray(v, float), settings.convert)
        v = np.nan_to_num(v[:, show])
        if filtered and spec.modality in FILTERS and spec.rate >= 100 and len(v) > 30:
            low, high = FILTERS[spec.modality]
            v = band_pass(v, spec.rate, low, high if high < spec.rate / 2.5 else 0.0)
        elif spec.modality in ("EEG", "EMG", "IMU", "OTHER"):
            v = v - np.median(v, axis=0)
        position = (t - (now - seconds)) / seconds
        inside = (position >= 0) & (position < 1)
        t, v, position = t[inside], v[inside], position[inside]
        if len(t) < 2:
            continue
        count = int(min(bins, max(20, len(t) // 2)))    # two samples or more in every piece
        cell = np.minimum((position * count).astype(int), count - 1)
        cell = np.maximum.accumulate(cell)
        first = np.flatnonzero(np.diff(cell, prepend=-1))
        low_v, high_v = np.minimum.reduceat(v, first, axis=0), np.maximum.reduceat(v, first, axis=0)
        if spec.modality == "GAZE":
            bottom, top = np.percentile(v, 1, axis=0), np.percentile(v, 99, axis=0)
            middle, size = (bottom + top) / 2, np.maximum((top - bottom) / 2 * 1.15, 1e-6)
        else:                                           # one scale for all channels of a sensor, so they compare
            middle = np.zeros(v.shape[1])
            reach = np.percentile(np.abs(v), 99.5, axis=0)
            if spec.modality == "IMU":                  # rotation and acceleration have their own scales
                names = [spec.channels[k] for k in show]
                groups = np.array([n.split("_")[0] for n in names])
                size = np.array([max(reach[groups == g].max(), 1e-6) for g in groups]) * 1.15
            elif spec.modality == "EMG":                # the strongest muscle sets the scale
                size = np.full(v.shape[1], max(min(float(reach.max()), 6 * float(np.median(reach))) * 1.1, 1e-6))
            else:                                       # one noisy electrode does not flatten the others
                size = np.full(v.shape[1], max(float(np.median(reach)) * 1.8, 1e-6))
        scale = lambda x: np.round(np.clip((x - middle) / size, -1.2, 1.2) * 1000).astype(int)
        out.append({
            "id": feed.spec.id, "slot": feed.slot, "modality": spec.modality, "name": spec.name, "bins": count,
            "cells": cell[first].tolist(), "low": scale(low_v).T.tolist(), "high": scale(high_v).T.tolist(),
            "channels": [{"name": spec.channels[k], "unit": unit[k], "middle": float(m), "size": float(s),
                          "last": float(v[-1, i]), "rms": float(np.sqrt(np.mean((v[:, i] - v[:, i].mean()) ** 2)))}
                         for i, (k, m, s) in enumerate(zip(show, middle, size))],
            "hidden": len(spec.channels) - len(show),
        })
    order = {"EEG": 0, "EMG": 1, "GAZE": 2, "IMU": 3}
    out.sort(key=lambda s: order.get(s["modality"], 9))
    marks = [{"x": (t - (now - seconds)) / seconds, "label": label} for t, kind, label, _ in list(rig.recent)
             if t > now - seconds and kind in ("marker", "lsl", "trial") and not label.startswith(("cue_shown", "schedule"))]
    return {"seconds": seconds, "streams": out, "marks": marks}
