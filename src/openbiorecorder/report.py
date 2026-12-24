"""The report of a recording: one HTML file that shows at a glance whether the data are fine."""
from __future__ import annotations

import json
import os
from html import escape
from pathlib import Path

import numpy as np

from . import __version__
from .session import Session, Stream

BINS = 900
LEVELS = {"good": ("&#10003;", "Good"), "warning": ("!", "Check"), "problem": ("&#10005;", "Problem")}
METHODS = {"stamps": "time stamps of the device", "follow": "device clock, drift removed", "grid": "even grid from the arrival",
           "none": "time stamps of the device"}
SHOW = {"GAZE": ("x", "y", "pupil_diameter_left", "pupil_diameter_right", "eyelid_aperture_left"),
        "IMU": ("gyro_x", "gyro_y", "gyro_z", "acc_x", "acc_y", "acc_z")}


def seconds(s: float) -> str:
    """A length of time for people."""
    s = int(round(s))
    return f"{s // 3600} h {s % 3600 // 60:02d} min" if s >= 3600 else f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


def remarks(session: Session) -> list[dict]:
    """What is worth knowing about a recording: a list of {level, text}."""
    out = []
    say = lambda level, text: out.append({"level": level, "text": text})
    if not session.finished:
        say("warning", "The recording was not closed normally, because the program or the computer stopped. "
                       "Everything up to the last seconds is here.")
    if not session.streams:
        say("problem", "No sensor was recorded.")
    for name, s in session.streams.items():
        if s.spec.modality == "EYE_EVENTS":
            continue
        label = {"IMU": "Head motion", "GAZE": "Gaze"}.get(s.spec.modality, s.spec.modality)
        label += f" ({name})" if "_" in name else ""
        t = s.times
        if len(t) < 2:
            say("problem", f"{label}: no data.")
            continue
        if t[0] > 2.0:
            say("warning", f"{label} begins {t[0]:.0f} s after the start.")
        if t[-1] < session.duration - 2.0:
            say("warning", f"{label} ends {session.duration - t[-1]:.0f} s before the stop.")
        k = s.timing
        gaze = s.spec.modality == "GAZE"
        lost = sum(g.samples for g in k.gaps) if gaze else k.lost
        share = 100.0 * lost / (len(t) + k.lost)
        if gaze and k.lost - lost > 0.02 * len(t):          # single samples that the phone had no time for
            say("good", f"{label}: the eye tracker sent {(1 - (k.lost - lost) / (len(t) + k.lost)) * s.spec.rate:.0f} of "
                        f"{s.spec.rate:g} samples per second.")
        if abs(k.moved_ms) > 3:
            say("good", f"{label}: the time stamps of the device were {_nice(abs(k.moved_ms))} ms "
                        f"{'behind' if k.moved_ms > 0 else 'ahead'}. This is corrected.")
        if share > 0.5:
            longest = max((g.seconds for g in k.gaps), default=0.0)
            say("warning" if share < 10 else "problem",
                f"{label}: {share:.1f} % of the samples did not arrive ({len(k.gaps)} gaps, the longest {longest:.2f} s).")
        if s.spec.rate and k.rate and abs(k.rate / s.spec.rate - 1) > (0.02 if s.spec.modality in ("EEG", "EMG") else 0.1):
            say("warning", f"{label}: {k.rate:.1f} samples per second instead of {s.spec.rate:g}.")
        if s.spec.modality in ("EEG", "EMG"):
            flat = [c for c, v in zip(s.spec.channels, s.values.T) if np.nanstd(v) < 1e-9]
            if flat:
                say("problem", f"{label}: no signal in {', '.join(flat)}.")
    trials = session.trials
    if len(trials) and not trials["ok"].all():
        say("good", f"{int(trials['ok'].sum())} of {len(trials)} trials are usable; the others were marked as bad.")
    if not any(r["level"] != "good" for r in out):
        out.insert(0, {"level": "good", "text": "All sensors recorded from start to stop."})
    return out


def bins(stream: Stream, duration: float, channels: list[int], count: int = BINS) -> tuple[np.ndarray, np.ndarray]:
    """Smallest and largest value of every channel in ``count`` equal pieces of the recording; empty pieces are nan."""
    low = np.full((count, len(channels)), np.nan)
    high = low.copy()
    t, v = stream.times, stream.values[:, channels]
    if not len(t) or duration <= 0:
        return low, high
    cell = np.clip((t / duration * count).astype(int), 0, count - 1)
    first = np.flatnonzero(np.diff(cell, prepend=-1))
    low[cell[first]] = np.fmin.reduceat(v, first, axis=0)
    high[cell[first]] = np.fmax.reduceat(v, first, axis=0)
    if stream.spec.rate and count / duration > stream.spec.rate / 2:        # short recording: join the dots
        for k in range(v.shape[1]):
            grid = (np.arange(count) + 0.5) * duration / count
            near = np.clip(np.searchsorted(t, grid), 1, len(t) - 1)
            hole = t[near] - t[near - 1] > 2.5 / stream.spec.rate
            fill = np.where(hole | (grid < t[0]) | (grid > t[-1]), np.nan, np.interp(grid, t, v[:, k]))
            low[:, k] = np.fmin(low[:, k], fill)
            high[:, k] = np.fmax(high[:, k], fill)
    return low, high


def _nice(x: float) -> str:
    return f"{x:.3g}" if abs(x) < 1000 else f"{x:.0f}"


def _chart(session: Session, stream: Stream, number: int) -> str:
    """The whole recording of one sensor: a row per channel."""
    spec, width, left, right = stream.spec, 1080, 150, 1062
    show = [spec.channels.index(c) for c in SHOW.get(spec.modality, ()) if c in spec.channels] or \
        list(range(min(len(spec.channels), 32)))
    low, high = bins(stream, session.duration, show)
    row = 40 if len(show) <= 8 else 26
    height = row * len(show) + 26
    x = lambda t: left + (right - left) * t / max(session.duration, 1e-9)
    colour = {"EEG": "eeg", "EMG": "emg"}.get(spec.modality, "eye")
    parts, data = [], []
    steps = [s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600) if session.duration / s <= 9]
    step = steps[0] if steps else 7200
    for t in np.arange(0, session.duration + 1e-6, step):
        text = f"{int(t // 60)}:{int(t % 60):02d}" if session.duration >= 60 else f"{t:g} s"
        parts.append(f'<line class="grid" x1="{x(t):.1f}" x2="{x(t):.1f}" y1="0" y2="{height - 22}"/>'
                     f'<text class="tick" x="{x(t):.1f}" y="{height - 6}" text-anchor="middle">{text}</text>')
    for g in stream.timing.gaps:
        if g.seconds > 0.1:
            parts.append(f'<rect class="gap" x="{x(max(g.start, 0)):.1f}" y="0" height="{height - 22}" '
                         f'width="{max(1.5, x(min(g.start + g.seconds, session.duration)) - x(max(g.start, 0))):.1f}"/>')
    for r, k in enumerate(show):
        a, b = low[:, r], high[:, r]
        fine = np.isfinite(a)
        unit = stream.units[k]
        middle = row * (r + 0.5)
        name = escape(spec.channels[k])
        if fine.any():
            if spec.modality == "GAZE":
                bottom, top = float(np.percentile(a[fine], 1)), float(np.percentile(b[fine], 99))
                centre, size = (bottom + top) / 2, max((top - bottom) / 2, 1e-9)
            else:
                centre = float(np.median((a[fine] + b[fine]) / 2))
                size = max(float(np.percentile(np.maximum(b[fine] - centre, centre - a[fine]), 98)), 1e-9) * 1.1
            y = lambda v: np.clip(middle - (v - centre) / size * row * 0.46, row * r + 1, row * (r + 1) - 1)
            edges = np.flatnonzero(np.diff(np.concatenate([[0], fine.astype(int), [0]])))
            for i, j in zip(edges[::2], edges[1::2]):
                px = left + (right - left) * (np.arange(i, j) + 0.5) / BINS
                top, base = y(b[i:j]) - 0.5, y(a[i:j]) + 0.5
                points = [f"{p:.1f},{q:.1f}" for p, q in zip(px, top)] + \
                         [f"{p:.1f},{q:.1f}" for p, q in zip(px[::-1], base[::-1])]
                parts.append(f'<polygon class="{colour}" points="{" ".join(points)}"/>')
            scale = f"{_nice(centre - size)} to {_nice(centre + size)} {escape(unit)}" if spec.modality == "GAZE" \
                else f"&#177;{_nice(size)} {escape(unit)}"
        else:
            scale = "no data"
        parts.append(f'<text class="name" x="0" y="{middle:.1f}">{name}</text>'
                     f'<text class="tick" x="0" y="{middle + 12:.1f}">{scale}</text>')
        data.append({"n": spec.channels[k], "u": unit,
                     "a": [None if not np.isfinite(v) else float(f"{v:.4g}") for v in a],
                     "b": [None if not np.isfinite(v) else float(f"{v:.4g}") for v in b]})
    for trial in session.trials.itertuples():
        parts.append(f'<line class="cue" x1="{x(trial.start_s):.1f}" x2="{x(trial.start_s):.1f}" y1="0" '
                     f'y2="{height - 22}"/>')
    more = f" Showing {len(show)} of {len(spec.channels)} channels." if len(show) < len(spec.channels) else ""
    return (f'<figure><figcaption>{escape(spec.name)}<span>{len(spec.channels)} channels, '
            f'{stream.timing.rate or 0:.1f} samples per second.{more}</span></figcaption>'
            f'<div class="plot"><svg viewBox="0 0 {width} {height}" role="img" aria-label="Overview of {escape(spec.name)}" '
            f'data-left="{left}" data-right="{right}" data-row="{row}" data-n="{number}">{"".join(parts)}'
            f'<line class="cross" y1="0" y2="{height - 22}" visibility="hidden"/></svg><div class="tip" hidden></div></div>'
            f'<script type="application/json" id="d{number}">'
            f'{json.dumps({"s": session.duration, "rows": data}, separators=(",", ":")).replace("<", chr(92) + "u003c")}'
            f'</script></figure>')


STYLE = """
:root{--page:#f9f9f9;--surface:#fff;--ink:#191919;--soft:#666;--grid:#e7e7e7;--axis:#c2c2c2;--eeg:#257de0;--emg:#f47230;
--eye:#00b894;--good:#0aac23;--warning:#fbb315;--problem:#dc3c3d}
@media (prefers-color-scheme:dark){:root{--page:#0b0b0b;--surface:#191919;--ink:#efefef;--soft:#9c9c9c;--grid:#303030;
--axis:#474747;--eeg:#338ced;--emg:#e76624;--eye:#00a888}}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font:15px/1.5 system-ui,-apple-system,
"Segoe UI",sans-serif}main{max-width:1140px;margin:0 auto;padding:32px 24px 60px}h1{font-size:26px;margin:0 0 4px}
h2{font-size:18px;margin:34px 0 10px}.sub{color:var(--soft);margin:0 0 20px}figure,.card{margin:0 0 16px;background:
var(--surface);border:1px solid var(--grid);border-radius:10px;padding:14px 16px}figcaption{font-weight:600;margin-bottom:8px}
figcaption span{font-weight:400;color:var(--soft);margin-left:10px}ul.remarks{list-style:none;margin:0;padding:0}
.remarks li{display:flex;gap:10px;padding:5px 0}.badge{flex:none;display:inline-flex;align-items:center;gap:6px;
font-size:13px;min-width:86px;font-weight:600}.badge i{width:18px;height:18px;border-radius:50%;display:inline-flex;
align-items:center;justify-content:center;color:#fff;font:700 11px/1 system-ui}.badge i.good{background:var(--good)}
.badge i.warning{background:var(--warning);color:#191919}.badge i.problem{background:var(--problem)}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:7px 12px 7px 0;
border-bottom:1px solid var(--grid);vertical-align:top}th{font-size:13px;color:var(--soft);font-weight:600}
td.n,th.n{text-align:right}td.n{white-space:nowrap}.scroll{overflow-x:auto}svg{display:block;width:100%;height:auto}
.grid{stroke:var(--grid)}.tick{fill:var(--soft);font-size:11px}.name{fill:var(--ink);font-size:12.5px}.gap{fill:var(--axis);
opacity:.55}.cue{stroke:var(--ink);opacity:.28}.cross{stroke:var(--soft)}polygon.eeg{fill:var(--eeg)}polygon.emg{
fill:var(--emg)}polygon.eye{fill:var(--eye)}.plot{position:relative}.tip{position:absolute;pointer-events:none;background:
var(--surface);border:1px solid var(--axis);border-radius:6px;padding:5px 9px;font-size:12.5px;white-space:nowrap;
box-shadow:0 2px 10px rgba(0,0,0,.12)}.key{color:var(--soft);font-size:13px}.key i{display:inline-block;width:14px;
height:10px;background:var(--axis);opacity:.7;margin:0 5px 0 14px}.key b{display:inline-block;width:1px;height:12px;
background:var(--ink);opacity:.5;margin:0 6px 0 14px;vertical-align:-2px}details{margin:0 0 12px}summary{cursor:pointer;
font-weight:600}@media print{.tip{display:none}figure{break-inside:avoid}}
"""
SCRIPT = """
document.querySelectorAll('svg[data-n]').forEach(s=>{const d=JSON.parse(document.getElementById('d'+s.dataset.n).textContent),
L=+s.dataset.left,E=+s.dataset.right,R=+s.dataset.row,W=s.viewBox.baseVal.width,c=s.querySelector('.cross'),tip=s.parentNode.querySelector('.tip');
const hide=()=>{tip.hidden=true;c.setAttribute('visibility','hidden')};
s.addEventListener('pointerleave',hide);s.addEventListener('pointermove',e=>{const b=s.getBoundingClientRect(),
x=(e.clientX-b.left)*W/b.width,y=(e.clientY-b.top)*W/b.width,f=(x-L)/(E-L),r=d.rows[Math.floor(y/R)];
if(f<0||f>=1||!r)return hide();const k=Math.floor(f*r.a.length),t=f*d.s,m=Math.floor(t/60);
c.setAttribute('x1',x);c.setAttribute('x2',x);c.setAttribute('visibility','visible');
tip.textContent=(m?m+' min ':'')+(t-60*m).toFixed(1)+' s, '+r.n+': '+(r.a[k]==null?'no data':r.a[k]+' to '+r.b[k]+' '+r.u);
tip.hidden=false;const p=e.clientX-b.left;tip.style.top=(e.clientY-b.top+14)+'px';
tip.style.left=Math.min(p+12,b.width-tip.offsetWidth)+'px'})});
"""


def _table(head: list[tuple[str, bool]], rows: list[list[str]]) -> str:
    cell = lambda tag, text, number: f'<{tag}{" class=n" if number else ""}>{text}</{tag}>'
    return ('<div class="scroll"><table><thead><tr>' + "".join(cell("th", h, n) for h, n in head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(cell("td", c, n) for c, (_, n) in zip(row, head)) + "</tr>" for row in rows)
            + "</tbody></table></div>")


def html(session: Session) -> str:
    """The report as one HTML document without any outside files."""
    info, listed = session.info, remarks(session)
    items = "".join(f'<li><span class="badge"><i class="{r["level"]}">{LEVELS[r["level"]][0]}</i>{LEVELS[r["level"]][1]}'
                    f'</span><span>{escape(r["text"])}</span></li>' for r in listed)
    rows = []
    for name, s in session.streams.items():
        k = s.timing
        regular = s.spec.rate > 0
        rows.append([escape(name), escape(s.spec.name), str(len(s.spec.channels)), f"{s.spec.rate:g}" if regular else "events",
                     f"{k.rate:.2f}" if regular else "", f"{len(s.times):,}",
                     f"{k.lost:,}{' skipped' if s.spec.modality == 'GAZE' and k.lost else ''}" if regular else "",
                     f"{max((g.seconds for g in k.gaps), default=0):.2f} s" if regular else "",
                     f"{k.jitter_ms:.1f} ms" if regular else "", f"{k.drift_ppm:.0f} ppm" if regular else "",
                     f"{s.spec.latency_ms:g} ms", METHODS.get(k.method, k.method)])
    sensors = _table([("File", 0), ("Stream", 0), ("Channels", 1), ("Rate", 1), ("Measured", 1), ("Samples", 1), ("Lost", 1),
                      ("Longest gap", 1), ("Jitter", 1), ("Drift", 1), ("Delay set", 1), ("Times from", 0)], rows)
    charts = "".join(_chart(session, s, n) for n, s in enumerate(session.streams.values())
                     if s.spec.modality != "EYE_EVENTS" and len(s.times) > 1)
    trials, extra = session.trials, ""
    if len(trials):
        body = [[str(r.trial), escape(str(r.task)), f"{r.start_s:.3f}", f"{r.end_s:.3f}" if r.end_s == r.end_s else "",
                 f"{1000 * (r.shown_s - r.planned_s):.1f} ms" if r.shown_s == r.shown_s else "not measured",
                 "yes" if r.ok else "no"] for r in trials.itertuples()]
        extra += (f"<details><summary>Trials ({len(trials)})</summary>"
                  + _table([("Trial", 1), ("Task", 0), ("Cue (s)", 1), ("End (s)", 1), ("Shown after the plan", 1),
                            ("Usable", 0)], body) + "</details>")
    if len(session.events):
        body = [[f"{float(e.time_s):.3f}", escape(str(e.kind)), escape(str(e.label)), escape(str(e.task)),
                 escape(str(e.detail))] for e in session.events.itertuples()]
        extra += (f"<details><summary>All events ({len(body)})</summary>"
                  + _table([("Time (s)", 1), ("Kind", 0), ("Label", 0), ("Task", 0), ("Detail", 0)], body) + "</details>")
    note = f'<p class="sub">Note: {escape(str(info["note"]))}</p>' if info.get("note") else ""
    key = '<p class="key">Rows show the smallest and largest value over time.<i></i>no data' + \
          ("<b></b>cue of a trial" if len(trials) else "") + "</p>"
    who = escape(info.get("participant") or "No participant name")
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Report: {who}, {escape(session.folder.name)}'
            f'</title><meta name="viewport" content="width=device-width,initial-scale=1"><style>{STYLE}</style></head><body>'
            f'<main><h1>{who}</h1><p class="sub">{escape(info.get("study", ""))}, recorded '
            f'{escape(str(info.get("started", ""))[:19].replace("T", " "))}, {seconds(session.duration)}</p>{note}'
            f'<div class="card"><ul class="remarks">{items}</ul></div><h2>Sensors</h2><div class="card">{sensors}</div>'
            f'<h2>The whole recording</h2>{key}{charts}<h2>Trials and events</h2>'
            f'{extra or "<p>This recording has no events.</p>"}<p class="key">Made by OpenBioRecorder {__version__}.</p>'
            f'</main><script>{SCRIPT}</script></body></html>')


def write_report(session: Session) -> Path:
    """Writes report.html into the folder of the recording."""
    path = session.folder / "report.html"
    part = path.with_suffix(".part")
    part.write_text(html(session), encoding="utf-8")
    os.replace(part, path)
    return path
