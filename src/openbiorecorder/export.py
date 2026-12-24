"""Exports of a recording.

csv         one table per sensor, folder aligned/: time_s and the channels in physical units
merged      one table for everything: all sensors on one time grid, with trial and marker columns
trials      the merged table cut into one file per trial
imotions    tables with the column layout of an iMotions export, for analysis code that reads those files
xdf         one XDF file for EEGLAB, MNE, FieldTrip and pyxdf
mat         one MATLAB file

In every table ``time_s`` is the time since the start of the recording, on one clock for all sensors. Where a sensor
lost samples the cells of the merged table stay empty; no values are made up.
"""
from __future__ import annotations

import csv
import os
from pathlib import Path

import numpy as np
import pandas as pd

from . import __version__
from .session import Session, Stream
from .system import install_command, safe_name

EXPORTS = ("csv", "merged", "trials", "imotions", "xdf", "mat")
G = 9.80665
NAMES = "{number:03d}_{task}_{repeat:02d}"


def export(session: Session, kinds, **options) -> list[Path]:
    """Makes one or more exports and returns the files."""
    made: list[Path] = []
    for kind in [kinds] if isinstance(kinds, str) else kinds:
        if kind not in EXPORTS:
            raise ValueError(f"There is no export {kind!r}. Choose from: {', '.join(EXPORTS)}.")
        call = {"csv": to_csv, "merged": to_merged, "trials": to_trials, "imotions": to_imotions, "xdf": to_xdf,
                "mat": to_mat}[kind]
        wanted = call.__code__.co_varnames[1:call.__code__.co_argcount]
        made += call(session, **{k: v for k, v in options.items() if k in wanted})
    return made


def _write(table: pd.DataFrame, path: Path, digits: str = "%.8g") -> Path:
    """Writes a table; an older export with the same name is replaced only when the new one is complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    table = table.copy(deep=False)
    if "time_s" in table:
        table["time_s"] = np.char.mod("%.6f", table["time_s"].to_numpy(float))
    table.to_csv(part, index=False, float_format=digits, lineterminator="\n", encoding="utf-8")
    os.replace(part, path)
    return path


# ------------------------------------------------------------------------------------------------- one table a sensor
def to_csv(session: Session) -> list[Path]:
    folder = session.folder / "aligned"
    made, columns = [], []
    for name, stream in session.streams.items():
        made.append(_write(stream.table(), folder / f"{name}.csv", "%.12g" if stream.spec.digits > 9 else "%.8g"))
        columns.append([f"{name}.csv", "time_s", "s", "", "time since the start of the recording"])
        columns += [[f"{name}.csv", c, u, f"{stream.timing.rate:.4f}" if stream.spec.rate else "", stream.conversion]
                    for c, u in zip(stream.spec.channels, stream.units)]
    if len(session.trials):
        made.append(_write(session.trials, folder / "trials.csv", "%.6f"))
    made.append(_write(pd.DataFrame(columns, columns=["file", "column", "unit", "samples_per_second", "remark"]),
                       folder / "columns.csv"))
    return made


# ------------------------------------------------------------------------------------------- one table for everything
def on_grid(stream: Stream, grid: np.ndarray) -> np.ndarray:
    """A stream at the times of ``grid``. Times without a sample close by give empty cells."""
    t, v = stream.times, stream.values
    out = np.full((len(grid), len(stream.spec.channels)), np.nan)
    if len(t) < 2 or len(grid) < 2:
        return out
    period = float(np.median(np.diff(t)))
    step = float(grid[1] - grid[0])
    if period < step / 1.5:                             # the stream is faster than the grid: mean of every cell
        cell = np.floor((t - grid[0]) / step + 0.5).astype(int)
        inside = (cell >= 0) & (cell < len(grid))
        count = np.bincount(cell[inside], minlength=len(grid)).astype(float)
        count[count == 0] = np.nan
        for k in range(v.shape[1]):
            out[:, k] = np.bincount(cell[inside], v[inside, k], len(grid)) / count
        return out
    for k in range(v.shape[1]):
        out[:, k] = np.interp(grid, t, v[:, k], left=np.nan, right=np.nan)
    right = np.clip(np.searchsorted(t, grid), 1, len(t) - 1)
    hole = t[right] - t[right - 1] > 2.5 * period
    edge = np.minimum(np.abs(grid - t[right - 1]), np.abs(t[right] - grid)) < 1e-9
    out[hole & ~edge] = np.nan
    return out


def merged_table(session: Session, rate: float = 0.0) -> pd.DataFrame:
    """All sensors on one time grid. Without ``rate`` the fastest sensor sets the grid, so that nothing is lost."""
    streams = {n: s for n, s in session.streams.items() if s.spec.modality != "EYE_EVENTS" and len(s.times) > 1}
    if not streams:
        return pd.DataFrame({"time_s": []})
    rate = rate or max(s.spec.rate or s.timing.rate or 1.0 / max(1e-6, float(np.median(np.diff(s.times))))
                       for s in streams.values())
    grid = np.arange(0.0, session.duration, 1.0 / rate)
    columns: dict = {"time_s": grid}
    for name, stream in streams.items():
        cells = on_grid(stream, grid)
        for k, channel in enumerate(stream.spec.channels):
            columns[f"{name}_{channel}"] = cells[:, k]
    if "eye_events" in session.streams:
        columns["blink"] = blink_flag(session, grid).astype(int)
    trials = session.trials
    if len(trials):
        number, task = np.zeros(len(grid), int), np.full(len(grid), "", object)
        for row in trials.itertuples():
            inside = (grid >= row.start_s) & (grid < (row.end_s if row.end_s == row.end_s else session.duration))
            number[inside], task[inside] = row.trial, row.task
        columns["trial"] = pd.array(np.where(number > 0, number, 0), dtype="Int64")
        columns["trial"][number == 0] = pd.NA
        columns["task"] = task
    marks = session.events[session.events["kind"].isin(["marker", "lsl"])] if len(session.events) else session.events
    if len(marks):
        text = np.full(len(grid), "", object)
        for t, label in zip(marks["time_s"].astype(float), marks["label"].astype(str)):
            k = int(round(t * rate))
            if 0 <= k < len(grid):
                text[k] = f"{text[k]}; {label}" if text[k] else label
        columns["marker"] = text
    return pd.DataFrame(columns)


def to_merged(session: Session, rate: float = 0.0) -> list[Path]:
    return [_write(merged_table(session, rate), session.folder / "merged.csv")]


def _names_of(trials: pd.DataFrame, names: str) -> list[str]:
    """File names of the trials. ``names`` may use number, task, task_number and repeat."""
    tasks = list(dict.fromkeys(trials["task"]))
    seen: dict[str, int] = {}
    out = []
    for row in trials.itertuples():
        seen[row.task] = seen.get(row.task, 0) + 1
        try:
            name = names.format(number=row.trial, task=row.task, task_number=tasks.index(row.task) + 1,
                                repeat=seen[row.task])
        except (KeyError, ValueError, IndexError):
            raise ValueError("Names can use {number}, {task}, {task_number} and {repeat}, "
                             f"for example {NAMES}") from None
        out.append(safe_name(name, f"{row.trial:03d}"))
    return out


def to_trials(session: Session, rate: float = 0.0, before: float = 1.0, after: float = 1.0,
              names: str = NAMES) -> list[Path]:
    """One file per trial, from ``before`` seconds before the cue to ``after`` seconds after the end."""
    trials = session.trials[session.trials["ok"]].reset_index(drop=True)
    table = merged_table(session, rate)
    made = []
    for row, name in zip(trials.itertuples(), _names_of(trials, names)):
        inside = (table["time_s"] >= row.start_s - before) & (table["time_s"] < row.end_s + after)
        part = table[inside].copy()
        part.insert(1, "time_from_cue_s", np.round(part["time_s"] - row.start_s, 6))
        made.append(_write(part, session.folder / "trials" / f"{name}.csv"))
    return made


def blink_flag(session: Session, t: np.ndarray) -> np.ndarray:
    """1 while the eyes are closed, from the blink events of the eye tracker."""
    flag = np.zeros(len(t))
    events = session.streams.get("eye_events")
    if events is None or not {"event", "start_s", "end_s"} <= set(events.spec.channels):
        return flag
    table = events.table()
    for a, b in table.loc[table["event"] == 4, ["start_s", "end_s"]].to_numpy(float):
        flag[(t >= a) & (t <= b)] = 1
    return flag


# --------------------------------------------------------------------------------------------- the iMotions layout
ET_COLUMNS = ("ET_TimeSignal ET_PupilLeft ET_PupilRight ET_DistanceLeft ET_DistanceRight ET_GazeLeftx ET_GazeLefty "
              "ET_GazeRightx ET_GazeRighty ET_ValidityLeftEye ET_ValidityRightEye ET_CameraLeftX ET_CameraLeftY "
              "ET_CameraRightX ET_CameraRightY ET_GyroX ET_GyroY ET_GyroZ ET_AccX ET_AccY ET_AccZ ET_HeadRotationPitch "
              "ET_HeadRotationYaw ET_HeadRotationRoll ET_Blink ET_Gaze3dEyeballXLeft ET_Gaze3dEyeballYLeft "
              "ET_Gaze3dEyeballZLeft ET_Gaze3dEyeballXRight ET_Gaze3dEyeballYRight ET_Gaze3dEyeballZRight "
              "ET_Gaze3dOpticalAxisXLeft ET_Gaze3dOpticalAxisYLeft ET_Gaze3dOpticalAxisZLeft ET_Gaze3dOpticalAxisXRight "
              "ET_Gaze3dOpticalAxisYRight ET_Gaze3dOpticalAxisZRight ET_Gaze3dEyelidAngleTopLeft "
              "ET_Gaze3dEyelidAngleBottomLeft ET_Gaze3dEyelidAngleTopRight ET_Gaze3dEyelidAngleBottomRight "
              "ET_Gaze3dEyelidApertureLeft ET_Gaze3dEyelidApertureRight ET_Fixation ET_Worn").split()
FROM_GAZE = {"ET_PupilLeft": "pupil_diameter_left", "ET_PupilRight": "pupil_diameter_right",
             "ET_GazeLeftx": "x", "ET_GazeLefty": "y", "ET_GazeRightx": "x", "ET_GazeRighty": "y",
             "ET_Gaze3dEyelidAngleTopLeft": "eyelid_angle_top_left",
             "ET_Gaze3dEyelidAngleBottomLeft": "eyelid_angle_bottom_left",
             "ET_Gaze3dEyelidAngleTopRight": "eyelid_angle_top_right",
             "ET_Gaze3dEyelidAngleBottomRight": "eyelid_angle_bottom_right",
             "ET_Gaze3dEyelidApertureLeft": "eyelid_aperture_left",
             "ET_Gaze3dEyelidApertureRight": "eyelid_aperture_right"}
for _side in ("left", "right"):
    for _axis in "xyz":
        FROM_GAZE[f"ET_Gaze3dEyeball{_axis.upper()}{_side.title()}"] = f"eyeball_center_{_side}_{_axis}"
        FROM_GAZE[f"ET_Gaze3dOpticalAxis{_axis.upper()}{_side.title()}"] = f"optical_axis_{_side}_{_axis}"


def head_angles(w, x, y, z) -> np.ndarray:
    """Pitch, yaw and roll in degrees as iMotions shows them for the Neon glasses."""
    size = np.sqrt(w * w + x * x + y * y + z * z)
    size = np.where(size > 0, size, np.nan)
    w, x, y, z = w / size, x / size, y / size, z / size
    about_x = np.degrees(np.arctan2(2 * (y * z + w * x), 1 - 2 * (x * x + y * y)))
    about_y = np.degrees(np.arcsin(np.clip(2 * (w * y - x * z), -1, 1)))
    about_z = np.degrees(np.arctan2(2 * (x * y + w * z), 1 - 2 * (y * y + z * z)))
    return np.column_stack([about_x + 90.0, about_z, about_y + 7.0])


def _eye_rows(session: Session) -> pd.DataFrame | None:
    """The eye tracking columns of iMotions, one row per gaze sample; head motion is read at the gaze times."""
    gaze = session.streams.get("gaze")
    if gaze is None or len(gaze.times) == 0:
        return None
    t, table = gaze.times, gaze.table()
    lower = {c.lower(): c for c in table.columns}
    out = pd.DataFrame(np.nan, index=range(len(t)), columns=list(ET_COLUMNS))
    out["ET_TimeSignal"] = t * 1000.0
    for name in ("ET_DistanceLeft", "ET_DistanceRight", "ET_CameraLeftX", "ET_CameraLeftY", "ET_CameraRightX",
                 "ET_CameraRightY"):
        out[name] = -1.0                                # iMotions writes -1 for what the glasses do not measure
    for name, source in FROM_GAZE.items():
        if source in lower:
            out[name] = table[lower[source]].to_numpy()
    valid = np.isfinite(out["ET_GazeLeftx"].to_numpy(float)).astype(float)
    out["ET_ValidityLeftEye"] = out["ET_ValidityRightEye"] = valid
    out["ET_Worn"] = np.where(table[lower["worn"]].to_numpy(float) > 0, 255.0, 0.0) if "worn" in lower else 255.0
    out["ET_Blink"], out["ET_Fixation"] = blink_flag(session, t), 0.0
    imu = session.streams.get("imu")
    if imu is not None and len(imu.times) > 1:
        head = {c: on_grid(imu, t)[:, k] for k, c in enumerate(imu.spec.channels)}
        for axis in "xyz":
            if f"gyro_{axis}" in head:
                out[f"ET_Gyro{axis.upper()}"] = head[f"gyro_{axis}"]
            if f"acc_{axis}" in head:
                out[f"ET_Acc{axis.upper()}"] = head[f"acc_{axis}"] * G
        if "quaternion_w" in head:
            out[["ET_HeadRotationPitch", "ET_HeadRotationYaw", "ET_HeadRotationRoll"]] = head_angles(
                *(head[f"quaternion_{a}"] for a in "wxyz"))
    out.insert(0, "Timestamp", t * 1000.0)
    return out


def to_imotions(session: Session, names: str = NAMES) -> list[Path]:
    """Files with the columns of an iMotions export: one per trial, or one for the recording without trials."""
    parts = []                                          # (table with unique column names, columns in the file)
    emg, eeg = session.streams.get("emg"), session.streams.get("eeg")
    if emg is not None and len(emg.times):
        t, rows = emg.times, emg.rows
        numbers = rows["counter"].to_numpy() if "counter" in rows else np.arange(len(t))
        table = {"Timestamp": t * 1000.0, "EventSource.emg": 1, "SampleNumber": numbers.astype(np.int64)}
        for k, channel in enumerate(emg.spec.channels):
            table[f"Ch{k + 1} EMG raw"] = rows[channel].to_numpy()
            table[f"Ch{k + 1} EMG"] = emg.values[:, k]
        parts.append(pd.DataFrame(table))
    eye = _eye_rows(session)
    if eye is not None:
        eye.insert(1, "EventSource.eye", 1)
        parts.append(eye)
    if eeg is not None and len(eeg.times):
        table = {"Timestamp": eeg.times * 1000.0, "EventSource.eeg": 1, "LSL Timestamp": eeg.times + session.start_host}
        for k in range(len(eeg.spec.channels)):
            table[f"Ch{k + 1}"] = eeg.values[:, k]
        parts.append(pd.DataFrame(table))
    if not parts:
        return []
    slide = ["EventSource", "SlideEvent", "StimType", "Duration", "CollectionPhase", "SourceStimuliName"]
    columns = ["Timestamp", *slide] + [c for part in parts for c in part.columns if c != "Timestamp"]
    every = pd.concat(parts, ignore_index=True).sort_values("Timestamp", kind="stable")

    trials = session.trials[session.trials["ok"]].reset_index(drop=True)
    if len(trials):
        pieces = [(name, row.task, row.start_s, row.end_s) for row, name in zip(trials.itertuples(),
                                                                               _names_of(trials, names))]
    else:
        pieces = [("recording", session.info.get("study", "recording"), 0.0, session.duration)]
    folder = session.folder / "imotions_layout"
    folder.mkdir(exist_ok=True)
    made = []
    for name, task, a, b in pieces:
        part = every[(every["Timestamp"] >= a * 1000.0) & (every["Timestamp"] < b * 1000.0)].copy()
        part["Timestamp"] -= a * 1000.0
        if "ET_TimeSignal" in part:
            part["ET_TimeSignal"] -= a * 1000.0
        length = (b - a) * 1000.0
        edges = [{"Timestamp": when, "EventSource": 1, "SlideEvent": what, "StimType": "TestImage",
                  "Duration": round(length) if what == "StartSlide" else np.nan, "CollectionPhase": "StimuliDisplay"}
                 for when, what in ((0.0, "StartSlide"), (length, "EndSlide"))]
        part = pd.concat([pd.DataFrame(edges[:1]), part, pd.DataFrame(edges[1:])], ignore_index=True)
        part = part.reindex(columns=columns)
        part["SourceStimuliName"] = task
        for c in part.columns:                          # whole numbers without a decimal point
            if c.startswith("EventSource") or c in ("SampleNumber", "Duration"):
                part[c] = part[c].astype("Int64")
        part.insert(0, "Row", np.arange(1, len(part) + 1))
        path = folder / f"{name}.csv"
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            write = csv.writer(f)
            info = [["#INFO"], ["#Study name", session.info.get("study", "")],
                    ["#Respondent Name", session.info.get("participant", "")],
                    ["#Recording time", session.info.get("started", "")],
                    ["#Exported by", f"OpenBioRecorder {__version__}, in the column layout of iMotions"]]
            info += [["#Sensor info", s.spec.name, f"Channels: {' '.join(s.spec.channels)}"]
                     for s in session.streams.values()]
            for line in [*info, ["#"], ["#DATA"]]:
                write.writerow(line + [""] * (len(part.columns) - len(line)))
            write.writerow([c.split(".")[0] if c.startswith("EventSource") else c for c in part.columns])
            part.to_csv(f, index=False, header=False, float_format="%.10g", lineterminator="\r\n")
        made.append(path)
    return made


# ------------------------------------------------------------------------------------------------- XDF and MATLAB
def with_lost_rows(stream: Stream) -> tuple[np.ndarray, np.ndarray]:
    """Times and values with a row of nan for every sample that was lost.

    Programs that open XDF files count the samples to smooth the times. Without these rows, everything after a loss
    would move.
    """
    t, v = stream.times, stream.values
    if not stream.spec.rate or len(t) < 2:
        return t, v
    lost = np.maximum(0, np.round(np.diff(t) * (stream.timing.rate or stream.spec.rate)).astype(int) - 1)
    place = np.concatenate([[0], np.cumsum(lost + 1)])      # the row of every sample in the longer table
    every = np.arange(place[-1] + 1)
    out = np.full((len(every), v.shape[1]), np.nan)
    out[place] = v
    return np.interp(every, place, t), out


def to_xdf(session: Session) -> list[Path]:
    from .xdf import XdfWriter
    path = session.folder / f"{safe_name(session.name.replace(' ', '_'), 'recording')}.xdf"
    kinds = {"GAZE": "Gaze", "EYE_EVENTS": "EyeEvents", "OTHER": "Misc"}
    with XdfWriter(path) as f:
        for stream in session.streams.values():
            f.add(stream.spec.name, kinds.get(stream.spec.modality, stream.spec.modality), *with_lost_rows(stream),
                  stream.spec.channels, stream.units, stream.spec.rate)
        e = session.events
        if len(e):
            texts = [f"{label}: {task}" if task else label for label, task in zip(e["label"].astype(str),
                                                                                e["task"].astype(str))]
            order = np.argsort(e["time_s"].to_numpy(float), kind="stable")
            f.add("Markers", "Markers", e["time_s"].to_numpy(float)[order], [texts[k] for k in order], ["marker"], [""])
    return [path]


def to_mat(session: Session) -> list[Path]:
    try:
        from scipy.io import savemat
    except ImportError:
        raise RuntimeError(f"The MATLAB export needs the package scipy. Install it with: {install_command('scipy')}") from None
    data: dict = {"info": {k: str(session.info.get(k) or "") for k in ("study", "participant", "note", "started")}}
    data["info"]["duration_s"] = session.duration
    for name, s in session.streams.items():
        data[name] = {"time_s": s.times[:, None], "data": s.values, "channels": np.array(s.spec.channels, object),
                      "units": np.array(s.units, object), "rate": s.spec.rate}
    for name, table in (("events", session.events), ("trials", session.trials)):
        if len(table):
            data[name] = {c: np.array(table[c].tolist(), None if pd.api.types.is_numeric_dtype(table[c]) else object)[:, None]
                          for c in table.columns}
    path = session.folder / f"{safe_name(session.name.replace(' ', '_'), 'recording')}.mat"
    savemat(path, data, do_compression=True, oned_as="column")
    return [path]
