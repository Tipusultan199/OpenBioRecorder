# Changelog

## 0.1.0 (2026-12-24)

First public version, for Windows 10 and 11 (macOS and Linux: experimental).

- Records EEG, EMG and eye tracking with one, two or three sensors.
- Devices: every LSL stream with special support for NIC2 and OpenSignals, Pupil Labs Neon, simulated sensors; experimental: BrainFlow boards and biosignalsplux without OpenSignals.
- App in the browser: live signals with signal checks, study settings, recording, trials with a participant screen, markers, report, exports.
- Command line for the same tasks.
- One time axis for all sensors, with drift, jitter, gap and delay correction.
- Exports: CSV, merged table, one table per trial, XDF, MATLAB, column layout of iMotions.
