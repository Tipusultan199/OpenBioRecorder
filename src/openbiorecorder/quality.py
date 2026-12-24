"""Checks of the running signals, in words that tell what to do."""
from __future__ import annotations

import numpy as np

from . import clock, units

WINDOW_S = 5.0


def _names(channels: list[str], bad) -> str:
    names = [c for c, b in zip(channels, bad) if b]
    if len(names) == len(channels) and len(names) > 1:
        return "all channels"
    return ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")


def band_rms(values: np.ndarray, rate: float, low: float, high: float) -> np.ndarray:
    """Size of the signal between two frequencies, per channel."""
    n = len(values)
    window = np.hanning(n)[:, None]
    spectrum = np.abs(np.fft.rfft((values - values.mean(axis=0)) * window, axis=0)) ** 2
    f = np.fft.rfftfreq(n, 1.0 / rate)
    inside = (f >= low) & (f <= high)
    return np.sqrt(2.0 * spectrum[inside].sum(axis=0) / (n * (window ** 2).sum()))


def check(feed) -> list[dict]:
    """Remarks about a stream: a list of {level, text}; level is good, warning or problem. Cached for a second."""
    now = clock.now()
    if now - getattr(feed, "_checked", -10.0) < 1.0:
        return feed._checks
    try:
        feed._checks = _check(feed, now)
    except Exception as problem:                        # a check must never disturb a recording
        feed._checks = [{"level": "warning", "text": f"The signal check failed: {problem}"}]
    feed._checked = now
    return feed._checks


def _check(feed, now: float) -> list[dict]:
    spec, out = feed.spec, []

    def say(level: str, text: str) -> None:
        out.append({"level": level, "text": text})

    if spec.modality == "EYE_EVENTS":
        return out
    silent = now - feed.last_arrival
    if silent > 1.5:
        return [{"level": "problem", "text": f"No data for {silent:.0f} s."}]
    rate = feed.rate_now(10.0)
    enough = 0.6 if spec.modality == "GAZE" else 0.9        # a phone skips some gaze samples when it is busy or warm
    if spec.rate > 0 and rate > 0 and feed.count > 12 * spec.rate and rate < enough * spec.rate:
        say("warning", f"Only {rate:.0f} of {spec.rate:.0f} samples per second arrive. "
                       + ("The WiFi or the phone is too slow." if spec.modality in ("GAZE", "IMU") else
                          "Move the computer closer to the device or use a quieter radio channel."))
    t, v = feed.ring.last(WINDOW_S)
    if len(v) < 20:
        return out
    v = np.asarray(v, float)

    if spec.modality in ("EEG", "EMG"):
        convert = feed.rig.study.sensor(feed.slot).convert if feed.slot in ("eeg", "emg") else "auto"
        v, unit, _ = units.convert(spec, v, convert)
        flat = v.std(axis=0) < 1e-9
        if flat.any():
            say("problem", f"No signal in {_names(spec.channels, flat)}. Check the electrode and the cable.")
        moving = v[:, ~flat]
        if moving.shape[1] >= 3 and np.corrcoef(moving, rowvar=False).min() > 0.999:
            say("problem", "All channels show the same signal. Check the reference and the ground electrode.")
        factor = {"µV": 1.0, "mV": 1e3, "V": 1e6}.get(unit[0] if unit else "", 0.0)     # to microvolts
        if factor and spec.rate >= 130 and len(v) >= 2 * spec.rate:
            hum = factor * np.maximum(band_rms(v, spec.rate, 48.5, 51.5), band_rms(v, spec.rate, 58.5, 61.5))
            signal = factor * band_rms(v, spec.rate, 1.0, 40.0)
            loud = (hum > (40.0 if spec.modality == "EEG" else 60.0)) & ~flat
            if loud.any():
                say("warning", f"Strong mains hum in {_names(spec.channels, loud)}. Improve the electrode contact and "
                               "keep power cables away.")
            if spec.modality == "EEG":
                big = (signal > 150.0) & ~flat
                if big.any():
                    say("warning", f"Very large signal in {_names(spec.channels, big)}: movement or a loose electrode.")
        if spec.modality == "EMG" and unit and unit[0] == "mV" and units.are_counts(feed.ring.last(WINDOW_S)[1]):
            clipped = (np.abs(v) > 1.49).mean(axis=0) > 0.01
            if clipped.any():
                say("warning", f"{_names(spec.channels, clipped)} reaches the limit of the amplifier.")
        if not any(unit):
            say("note", "The device does not name a unit.")

    elif spec.modality == "GAZE":
        lower = [c.lower() for c in spec.channels]
        if "worn" in lower and np.nanmean(v[:, lower.index("worn")] > 0) < 0.5:
            say("warning", "The glasses are not worn.")
        elif np.all(np.nanstd(v[:, :2], axis=0) < 1e-9):
            say("problem", "The gaze does not move. Check the eye tracker.")

    elif spec.modality == "IMU":
        if np.all(np.nanstd(v, axis=0) < 1e-9):
            say("problem", "The motion sensor sends no motion.")

    if not any(o["level"] in ("warning", "problem") for o in out):
        out.insert(0, {"level": "good", "text": "Signal OK"})
    return out
