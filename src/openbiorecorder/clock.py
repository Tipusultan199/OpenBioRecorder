"""One clock for every sensor.

Every device has its own clock, and samples reach the computer late and in
bursts. A recording therefore stores two times for each sample:

    t_device    the time stamp that came with the sample
    t_arrival   the time the sample reached this computer

``align`` turns them into one time per sample on the clock of the recording
computer (``time.perf_counter``, in seconds). Time stamps come in three kinds,
and each kind needs its own treatment:

stamps   The stamps are on a clock whose offset to this computer is measured all
         through the recording (Pupil Labs Neon, most LSL programs). A straight
         line through the measured offsets removes offset and drift. Stamps that
         cannot be true are moved: no sample arrives before it was measured, and
         no sample is seconds late all the time. This corrects devices that stamp
         a little into the future, and clocks that are wrong by hours.

follow   The device counts its samples on its own free-running clock and nobody
         measures the offset. The Enobio works like this: its stamps are
         perfectly regular, drift away from the computer clock by about 0.1 s
         in 40 minutes, and start again from a new value after a dropout. The
         arrival times reveal all of this.

grid     The stamps were made when the samples arrived, so they carry the jitter
         of the transmission. The samples are put back on an even grid.

``follow`` and ``grid`` use one fact: a sample can arrive late, but never early.
The early edge of the arrival times shows the true sample clock, however uneven
the transmission is. Stretches that a stalled link delivered seconds late are
recognised, because no clock changes its speed that much, and left out.

What stays unknown is the constant part of the delay (for example the time a
wireless amplifier always needs). The sync test measures it, and ``latency_ms``
subtracts it.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

OFFSET_STEP_S = 0.05        # a larger jump between two offset measurements means that a clock was reset
LINE_MIN_POINTS = 6         # with fewer offset measurements, or a shorter recording, one constant offset is used
LINE_MIN_SECONDS = 30.0
MAX_DRIFT = 2e-3            # clocks never drift apart by more than 2 ms per second
MAX_WANDER = 1e-3           # the early edge of the arrival times never moves faster than 1 ms per second
EDGE_BLOCK_S = 2.0          # the early edge is measured in blocks of this length ...
EDGE_NODE_S = 20.0          # ... and followed from node to node at this distance
EDGE_TOLERANCE_S = 0.002    # blocks this much above the envelope were delivered late
LOSS_MIN_S = 0.012          # the shortest loss that is looked for in the arrival times
LOSS_LOOK_S = (3.0, 120.0)  # the search for losses looks ahead at least and at most this far
USUAL_DRIFT = 2e-4          # a clock is usually right to 0.2 ms per second; pulls slopes that are hard to measure to 0
FREE_CLOCK_PPM = 8.0        # stamps that drift more than this against the arrival times come from a free clock ...
DRIFT_LOOK_S = 120.0        # ... which takes at least this long to see
DELAY_RANGE_S = (-0.05, 3.0)    # a believable delay between a time stamp and the arrival of the sample


def now() -> float:
    """The clock of the recording computer, in seconds."""
    return time.perf_counter()


def unix_minus_host(tries: int = 9) -> float:
    """Wall-clock time (Unix seconds) minus ``now()``; the median of a few quick readings."""
    return float(np.median([time.time() - time.perf_counter() for _ in range(tries)]))


# ------------------------------------------------------------------------------------------------ measured offsets
def robust_line(x, y, rounds: int = 8) -> tuple[float, float]:
    """Slope and value at x = 0 of a straight line that outliers cannot pull away (Huber weights)."""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    if len(x) == 1 or float(np.ptp(x)) == 0.0:
        return 0.0, float(np.median(y))
    weight = np.ones_like(x)
    slope = value = 0.0
    for _ in range(rounds):
        total = weight.sum()
        mx, my = float((weight * x).sum() / total), float((weight * y).sum() / total)
        sxx = float((weight * (x - mx) ** 2).sum())
        slope = float((weight * (x - mx) * (y - my)).sum() / sxx) if sxx > 0 else 0.0
        value = my - slope * mx
        rest = y - (value + slope * x)
        spread = 1.4826 * float(np.median(np.abs(rest - np.median(rest)))) + 1e-9
        weight = 1.0 / np.maximum(1.0, np.abs(rest) / (1.5 * spread))
    return slope, value


@dataclass
class OffsetLine:
    """device clock + offset = computer clock, for the arrival times from ``start`` up to ``stop``."""
    start: float
    stop: float
    middle: float
    value: float
    slope: float = 0.0

    def at(self, t):
        return self.value + self.slope * (np.asarray(t, float) - self.middle)


def fit_offsets(t_host, offset) -> list[OffsetLine]:
    """Lines through the measured clock offsets, one per stretch without a clock reset."""
    t = np.asarray(t_host, float)
    v = np.asarray(offset, float)
    good = np.isfinite(t) & np.isfinite(v)
    t, v = t[good], v[good]
    if len(t) == 0:
        return []
    order = np.argsort(t, kind="stable")
    t, v = t[order], v[order]
    steps = np.abs(np.diff(v))
    usual = 1.4826 * float(np.median(steps)) if len(steps) else 0.0
    limit = max(OFFSET_STEP_S, 12.0 * usual)
    cuts = []
    for c in np.flatnonzero(steps > limit) + 1:
        # a reset stays: compare the readings on both sides, so that one wild reading is not taken for a reset
        jump = abs(float(np.median(v[c:c + 3])) - float(np.median(v[max(0, c - 3):c])))
        if jump > (limit if len(v) - c >= 2 and c >= 2 else 1.0):
            cuts.append(int(c))
    edges = [0, *cuts, len(t)]
    lines = []
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            continue
        tt, vv = t[a:b], v[a:b]
        middle = float(np.median(tt))
        slope, value = 0.0, float(np.median(vv))
        if b - a >= LINE_MIN_POINTS and tt[-1] - tt[0] >= LINE_MIN_SECONDS:
            s, c = robust_line(tt - middle, vv)
            if abs(s) <= MAX_DRIFT:
                slope, value = s, c
        lines.append(OffsetLine(float(tt[0]), float(tt[-1]), middle, value, slope))
    for left, right in zip(lines[:-1], lines[1:]):
        left.stop = right.start = (left.stop + right.start) / 2.0
    lines[0].start, lines[-1].stop = -np.inf, np.inf
    return lines


def to_host(t_device, t_arrival, lines: list[OffsetLine]) -> np.ndarray:
    """Time stamps on the computer clock, with the offset line that was valid when each sample arrived."""
    t_device = np.asarray(t_device, float)
    t_arrival = np.asarray(t_arrival, float)
    if not lines:
        return t_device.copy()
    out = np.empty_like(t_device)
    for line in lines:
        here = (t_arrival >= line.start) & (t_arrival < line.stop)
        out[here] = t_device[here] + line.at(t_arrival[here])
    return out


# ------------------------------------------------------------------------------------------------- sample counters
def unwrap_counter(seq, t=None, period: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """A device's sample counter as one rising count, and the places where the counter restarted.

    A counter that runs over its largest value goes on without a step. After a restart nobody knows how many
    samples were lost, so the count simply goes on with the next number and the place is reported. With the arrival
    times ``t`` and the sample ``period``, a wrap with many lost samples is told apart from a restart.
    """
    s = np.asarray(seq, float)
    if len(s) < 2:
        return s - (s[0] if len(s) else 0.0), np.empty(0, int)
    step = np.diff(s)
    back = np.flatnonzero(step <= 0)
    restarts = back
    if len(back):
        top = float(s.max())
        size = 2.0 ** np.ceil(np.log2(top + 1.0)) if top > 0 else 1.0
        wrapped = step[back] + size
        is_wrap = (wrapped > 0) & (wrapped < size / 4) & (s[back] > 0.75 * size)
        if t is not None:
            waited = np.diff(np.asarray(t, float))[back]
            is_wrap &= (wrapped <= max(4.0, 0.02 * size)) | (np.abs(wrapped * period - waited) < 0.25)
        step[back] = np.where(is_wrap, wrapped, 1.0)
        restarts = back[~is_wrap]
    return np.concatenate(([0.0], np.cumsum(step))), restarts + 1


# ------------------------------------------------------------------------------------------------- the early edge
def _early_edge(x, late, size: int) -> tuple[np.ndarray, np.ndarray]:
    """The early edge of the lateness (its 10th percentile) in blocks of ``size`` samples."""
    count = max(1, len(x) // max(size, 1))
    cut = np.linspace(0, len(x), count + 1).astype(int)
    mid = np.array([x[i:j].mean() for i, j in zip(cut[:-1], cut[1:])])
    edge = np.array([np.percentile(late[i:j], 10) for i, j in zip(cut[:-1], cut[1:])])
    return mid, edge


def _on_time(mid, edge) -> np.ndarray:
    """True for the blocks that were delivered on time.

    The envelope is the highest curve below ``edge`` that never moves faster than a clock can. After a stall the
    waiting samples need seconds, sometimes half a minute, to arrive; their blocks lie far above the envelope.
    """
    low = edge.copy()
    slack = np.diff(mid) * MAX_WANDER
    for k in range(1, len(low)):
        low[k] = min(low[k], low[k - 1] + slack[k - 1])
    for k in range(len(low) - 2, -1, -1):
        low[k] = min(low[k], low[k + 1] + slack[k])
    above = edge - low
    return above <= max(EDGE_TOLERANCE_S, 3.0 * float(np.median(above)))


def _edge_slope(mid, edge) -> tuple[float, float]:
    """Slope of the early edge from the blocks that were delivered on time, and how certain it is (1 / variance)."""
    good = _on_time(mid, edge)
    if good.sum() < 5:
        return 0.0, 0.0
    m, e = mid[good] - mid[good].mean(), edge[good]
    slope, value = robust_line(m, e)
    noise = max(1e-4, 1.4826 * float(np.median(np.abs(e - value - slope * m))))
    return slope, float((m ** 2).sum()) / noise ** 2


def _follow_edge(x, mid, edge, slope: float) -> np.ndarray:
    """The early edge at every sample: node to node in a long stretch, else a line with the given slope."""
    good = _on_time(mid, edge)
    node = ((mid - mid[0]) // EDGE_NODE_S).astype(int)
    m, e = [], []
    for k in range(int(node[-1]) + 1):
        here = good & (node == k)
        if here.sum() >= 3:
            m.append(float(mid[here].mean()))
            e.append(float(np.median(edge[here])))
    if len(m) < 3:
        return float(np.median(edge[good] - slope * mid[good])) + slope * x
    fit = np.interp(x, m, e)
    left, right = x < m[0], x > m[-1]           # outside the first and the last node the curve goes on straight
    fit[left] = e[0] + (x[left] - m[0]) * (e[1] - e[0]) / (m[1] - m[0])
    fit[right] = e[-1] + (x[right] - m[-1]) * (e[-1] - e[-2]) / (m[-1] - m[-2])
    return fit


def _window_min(x: np.ndarray, w: int) -> np.ndarray:
    """Smallest value of x[i : i + w] for every i, in linear time."""
    n = len(x)
    blocks = np.full(((n + w - 1) // w + 1) * w, np.inf)
    blocks[:n] = x
    blocks = blocks.reshape(-1, w)
    to_end = np.minimum.accumulate(blocks[:, ::-1], axis=1)[:, ::-1].ravel()
    from_start = np.minimum.accumulate(blocks, axis=1).ravel()
    i = np.arange(n)
    return np.minimum(to_end[i], from_start[i + w - 1])


def _find_losses(y, x, period) -> np.ndarray:
    """Places where samples were lost, when nothing but the arrival times ``y`` can tell.

    ``x`` is the sample count times the period. Lost samples lift the early edge of the lateness for good. A stall
    only makes some samples late: the waiting samples follow in a burst, and the lateness comes back down.
    """
    n = len(y)
    w = max(20, int(round(LOSS_LOOK_S[0] / period)))
    late = y - x
    floor = [float(late[i:i + w].min()) for i in range(0, n - w + 1, w)]
    noise = 0.0
    if len(floor) >= 4:                         # remove the slope of a sample clock that is a little fast or slow
        change = np.diff(floor)
        slope = float(np.median(change)) / w
        late = late - slope * np.arange(n)
        noise = 1.4826 * float(np.median(np.abs(change - np.median(change))))
    limit = max(LOSS_MIN_S, 3.0 * period, 6.0 * noise)
    steps = np.diff(late)
    places = np.flatnonzero(steps > limit) + 1
    if not len(places):
        return places
    behind = _window_min(late[::-1], w)[::-1]   # smallest lateness in the last w samples
    losses, last = [], 0
    for p in places.tolist():
        past = behind[p - 1] if p - w >= last else float(late[last:p].min())
        burst = int(steps[p - 1] / period)      # the longest burst that this jump can cause
        # the later the samples are, the longer the link may need to deliver everything that was waiting
        peak = float(late[p:p + 3 * w].max()) - past
        ahead = int(min(max(LOSS_LOOK_S[0], 20.0 * peak), LOSS_LOOK_S[1]) / period)
        future = float(late[p:p + ahead].min())
        # close to the end of the recording a burst may be cut off, so only a long jump counts as a loss there
        enough = n - p >= max(w // 3, 2 * burst)
        if future - past > (limit if enough else max(limit, 1.0)):
            losses.append(p)
            last = p
    return np.asarray(losses, int)


# ---------------------------------------------------------------------------------------------------------- align
@dataclass
class Gap:
    """A stretch without samples."""
    start: float
    seconds: float
    samples: int


@dataclass
class Timing:
    """What ``align`` found out about a stream."""
    method: str = "stamps"          # stamps, follow or grid (see the top of this file); none: irregular stream
    rate: float = 0.0               # measured samples per second between the gaps
    jitter_ms: float = 0.0          # typical unevenness of the arrival (grid, follow) or of the stamps (stamps)
    delay_ms: float = 0.0           # typical time from the sample time to its arrival
    drift_ppm: float = 0.0          # how fast the device clock and the computer clock drift apart
    lost: int = 0                   # samples missing according to the counter, the stamps or the arrival times
    restarts: int = 0               # how often the device clock or counter started again
    moved_ms: float = 0.0           # stamps that could not be true were moved by this much (stamps)
    gaps: list[Gap] = field(default_factory=list)


def made_on_arrival(t, rate: float) -> bool:
    """True when time stamps carry transmission jitter, i.e. they were made when the samples arrived.

    A device that stamps its own samples gives steps of one period, or of whole periods where samples were lost.
    Stamps made on arrival also show steps in between, at least at every chunk border.
    """
    t = np.asarray(t, float)
    if rate <= 0 or len(t) < 8:
        return False
    period = 1.0 / rate
    step = np.diff(t) / period
    step = step[(step > -1000) & (step < 1000)]             # leave out clock restarts and long gaps
    odd = (np.abs(step - np.round(step)) > 0.2) | (step < 0.5)
    return float(odd.sum()) > max(2.0, 0.2 * len(step) * period)


def _stamp_restarts(t_device, t_arrival, period) -> np.ndarray:
    """Places where the clock behind the stamps was set: it goes backwards, or ahead faster than real time."""
    step = np.diff(t_device)
    waited = np.diff(t_arrival)
    return np.flatnonzero((step < -0.5 * period) | (step - np.maximum(waited, 0.0) > 5.0)) + 1


def _stamp_steps(t_device, period) -> np.ndarray:
    """Places where the stamps may have started from a new value: backwards, over a dropout, or by a part of a sample."""
    step = np.diff(t_device) / period
    part = np.abs(step - np.round(step)) > 0.2
    return np.flatnonzero((step < 0.5) | (step * period > 1.0) | ((step > 1.5) & part)) + 1


def _possible(t, t_arrival, cuts, least: float = 0.0) -> tuple[np.ndarray, float]:
    """Moves stamps that cannot be true, for every stretch between two ``cuts``.

    ``least`` is the shortest time that a sample needs from the sensor to this computer. Returns the times and how far
    the longest wrong stretch was moved, in seconds.
    """
    out, moved = t.copy(), [(0, 0.0)]
    edges = [0, *cuts.tolist(), len(t)]
    for a, b in zip(edges[:-1], edges[1:]):
        early = float(np.percentile(t_arrival[a:b] - t[a:b], 1))
        if not least <= early <= DELAY_RANGE_S[1]:
            out[a:b] += early - least
            moved.append((b - a, early - least))
    return out, max(moved)[1]


def _believable(delay) -> bool:
    """Stamps are on the computer clock when the samples arrive a little after their stamps."""
    typical = float(np.percentile(delay, 10))
    return DELAY_RANGE_S[0] <= typical <= DELAY_RANGE_S[1]


def _choose(t, t_arrival, rate, restarts) -> str:
    """The treatment for stamps of unknown kind."""
    if made_on_arrival(t, rate):
        return "grid"
    delay = t_arrival - t
    if len(restarts) or not _believable(delay):
        return "follow"
    if t[-1] - t[0] >= DRIFT_LOOK_S:                        # does the delay grow or shrink?
        mid, edge = _early_edge(t - t[0], delay, max(20, int(round(EDGE_BLOCK_S * rate))))
        good = _on_time(mid, edge)
        mid, edge = mid[good], edge[good]
        slope, value = robust_line(mid, edge)
        noise = 1.4826 * float(np.median(np.abs(edge - value - slope * mid)))
        change = abs(slope) * float(mid[-1] - mid[0])
        if abs(slope) * 1e6 > FREE_CLOCK_PPM and change > 0.003 + 2.0 * noise:
            return "follow"
    return "stamps"


def _place(x, y, cuts, size: int) -> tuple[np.ndarray, float, float]:
    """Sample times from the sample count ``x`` (seconds) and the times ``y`` that can only be late.

    Every stretch between two ``cuts`` is placed on its own. Returns the times, the drift (ppm) and the jitter (ms).
    """
    parts = []
    edges = [0, *cuts.tolist(), len(x)]
    for a, b in zip(edges[:-1], edges[1:]):
        xx = x[a:b] - x[a]
        late = (y[a:b] - y[a]) - xx
        parts.append((a, b, xx, late, *_early_edge(xx, late, size)))
    slopes = [_edge_slope(mid, edge) for *_, mid, edge in parts if len(mid) >= 5]
    slope = sum(k * sure for k, sure in slopes) / (sum(sure for _, sure in slopes) + USUAL_DRIFT ** -2)
    out = np.empty(len(x))
    rest = np.empty(len(x))
    for a, b, xx, late, mid, edge in parts:
        fit = _follow_edge(xx, mid, edge, slope)
        out[a:b] = y[a] + xx + fit
        rest[a:b] = late - fit
    out += min(0.0, float(np.percentile(rest, 1)))      # the earliest samples needed only the constant delay
    jitter = 1000.0 * 1.4826 * float(np.median(np.abs(rest - np.median(rest))))
    return np.maximum.accumulate(out), 1e6 * slope, jitter


def align(t_device, t_arrival, rate: float, offsets=None, timing: str = "auto", seq=None, latency_ms: float = 0.0,
          least_delay_ms: float = 0.0) -> tuple[np.ndarray, Timing]:
    """Sample times on the clock of the recording computer.

    rate      nominal samples per second; 0 for a stream without a fixed rate
    offsets   (t_host, offset) arrays of the measured clock offsets, or None if the stamps need no offset
    timing    "stamps", "follow", "grid", or "auto" to find out from the data
    seq       the device's own sample counter, if it sends one
    latency_ms      constant delay of the device; the times are moved back by it
    least_delay_ms  the shortest time from the sensor to this computer, if it is known; for the check of stamps
    """
    t_device = np.asarray(t_device, float)
    t_arrival = np.asarray(t_arrival, float)
    info = Timing()
    n = len(t_device)
    if n == 0:
        return t_device.copy(), info
    lines = fit_offsets(*offsets) if offsets is not None and len(offsets[0]) else []
    t = to_host(t_device, t_arrival, lines)
    fixed = latency_ms / 1000.0
    if rate <= 0 or n < 2:
        info.method = "none"
        info.delay_ms = 1000.0 * float(np.median(t_arrival - t))
        return t - fixed, info

    period = 1.0 / rate
    restarts = _stamp_restarts(t, t_arrival, period)
    if timing == "auto":
        timing = _choose(t, t_arrival, rate, restarts)
    info.method = timing
    info.restarts = len(restarts)

    if timing == "stamps":
        cuts = restarts[np.abs(np.diff(t)[restarts - 1]) > 1.0]     # smaller steps back: packets that overlap
        t, moved = _possible(t, t_arrival, cuts, least_delay_ms / 1000.0)
        info.restarts, info.moved_ms = len(cuts), 1000.0 * moved
        if lines:
            longest = max(lines, key=lambda k: min(k.stop, t_arrival[-1]) - max(k.start, t_arrival[0]))
            info.drift_ppm = 1e6 * longest.slope
        out = np.maximum.accumulate(t)
        steps = np.diff(t)
        true_period = float(np.median(steps))
        info.jitter_ms = 1000.0 * 1.4826 * float(np.median(np.abs(steps - true_period)))
        if not true_period > 0:
            true_period = period
    else:
        if timing == "follow":                  # the stamps count the samples, the arrival times show the clock
            x, y, cuts = t_device, t_arrival, _stamp_steps(t_device, period)
        else:
            y = t if _believable(t_arrival - t) and not len(restarts) else t_arrival
            if seq is not None:
                x, cuts = unwrap_counter(seq, y, period)
                x = x * period
                info.restarts = len(cuts)
            else:
                x = np.arange(n) * period
                cuts = _find_losses(y - y[0], x, period)
        out, info.drift_ppm, info.jitter_ms = _place(x, y, cuts, max(20, int(round(EDGE_BLOCK_S * rate))))
        true_period = period * (1.0 + info.drift_ppm * 1e-6)

    # gaps: the steps in the new times that are longer than one sample
    step = np.diff(out)
    lost = np.maximum(0, np.round(step / true_period).astype(int) - 1)
    long = step > max(2.5 * true_period, 0.02)
    info.gaps = [Gap(float(out[p]), float(step[p]), int(lost[p])) for p in np.flatnonzero(long)]
    info.lost = int(lost.sum())
    whole = (step > 0) & (step < 1.5 * true_period)
    active = float(step[whole].sum())
    info.rate = float(whole.sum() / active) if active > 0 else 0.0
    info.delay_ms = 1000.0 * float(np.median(t_arrival - out))
    return out - fixed, info
