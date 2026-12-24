"""The timing code against simulated devices whose true sample times are known."""
import unittest

import numpy as np

from openbiorecorder import clock


def device(rate=500.0, seconds=60.0, *, drift_ppm=0.0, offset=1234.5, chunk=10, jitter_ms=8.0, latency_ms=5.0,
           lose=(), stall=(), stamp="arrival", seed=0, true_rate=None):
    """A simulated stream. Returns the true times, device times, arrival times and the sample counter.

    lose    [(second, samples), ...]   samples that never arrive
    stall   [(second, seconds), ...]   the link stops, then delivers everything late in one burst
    stamp   "arrival": the times are made when the chunk arrives; "device": the device stamps every sample
    """
    rng = np.random.default_rng(seed)
    r = true_rate or rate
    n = int(seconds * r)
    true = 100.0 + np.arange(n) / r
    seq = np.arange(n)
    keep = np.ones(n, bool)
    for at, count in lose:
        first = int(at * r)
        keep[first:first + count] = False
    true, seq = true[keep], seq[keep]
    ends = np.arange(chunk - 1, len(true) + chunk - 1, chunk).clip(max=len(true) - 1)
    arrive_chunk = true[ends] + latency_ms / 1000 + rng.gamma(1.0, jitter_ms / 1000, len(ends))
    for at, length in stall:
        inside = (true[ends] >= 100.0 + at) & (true[ends] < 100.0 + at + length)
        arrive_chunk[inside] = 100.0 + at + length + 0.002
    arrive_chunk = np.maximum.accumulate(arrive_chunk)
    which = np.arange(len(true)) // chunk
    arrival = arrive_chunk[which]
    if stamp == "device":
        host = true
    else:                                       # like an LSL chunk: spaced back from the arrival of the last sample
        host = arrival - (ends[which] - np.arange(len(true))) / rate
    t_device = (host - 100.0) * (1 + drift_ppm * 1e-6) + 100.0 - offset
    return true, t_device, arrival, seq


def offsets(true, drift_ppm, offset, *, every=5.0, noise_ms=0.3, seed=1):
    rng = np.random.default_rng(seed)
    t = np.arange(true[0], true[-1] + every, every)
    dev = (t - 100.0) * (1 + drift_ppm * 1e-6) + 100.0 - offset
    return t, t - dev + rng.normal(0, noise_ms / 1000, len(t))


def spread_ms(true, got):
    """Largest error after removing the constant transmission delay, in ms."""
    e = got - true
    return 1000 * float(np.max(np.abs(e - np.median(e))))


class ImpossibleStamps(unittest.TestCase):
    """Stamps that say a sample arrived before it was measured, or that belong to a clock that is wrong by hours."""

    def times(self, ahead=0.0, delay=0.012, **more):
        rng = np.random.default_rng(0)
        true = 100.0 + np.arange(6000) / 100.0
        return true, *clock.align(true + ahead, true + delay + rng.exponential(0.004, 6000), 100.0, None, "stamps", **more)

    def test_right_stamps_stay(self):
        true, out, info = self.times()
        np.testing.assert_array_equal(out, true)
        self.assertEqual((info.moved_ms, info.restarts, info.lost), (0.0, 0, 0))

    def test_stamps_ahead_of_the_arrival(self):
        true, out, info = self.times(ahead=0.026)                       # 14 ms after the arrival
        self.assertAlmostEqual(info.moved_ms, -14.0, delta=0.5)
        np.testing.assert_allclose(out - true, 0.012, atol=5e-4)        # as far back as it must be, not further
        true, out, info = self.times(ahead=0.026, least_delay_ms=12.0)
        np.testing.assert_allclose(out, true, atol=5e-4)

    def test_a_clock_that_is_hours_off(self):
        for ahead in (-104543.0, 7200.0):
            true, out, info = self.times(ahead=ahead, least_delay_ms=12.0)
            np.testing.assert_allclose(out, true, atol=5e-4)
            self.assertEqual(info.gaps, [])

    def test_a_clock_that_is_set_in_the_middle(self):
        true = 100.0 + np.arange(6000) / 100.0
        stamps = true + np.where(np.arange(6000) < 2500, 0.0, 3600.0)
        out, info = clock.align(stamps, true + 0.005, 100.0, None, "stamps")
        self.assertEqual(info.restarts, 1)
        np.testing.assert_allclose(out, true, atol=6e-3)


class MeasuredOffsets(unittest.TestCase):
    """Stamps on a clock whose offset is measured (Neon, most LSL programs)."""

    def test_offset_and_drift_are_removed(self):
        true, dev, arr, _ = device(seconds=600, drift_ppm=60, stamp="device")
        t, info = clock.align(dev, arr, 500, offsets(true, 60, 1234.5))
        self.assertEqual(info.method, "stamps")
        self.assertLess(np.max(np.abs(t - true)) * 1000, 0.5)
        self.assertAlmostEqual(info.drift_ppm, -60, delta=2)
        self.assertEqual(info.lost, 0)

    def test_stamps_with_losses_are_kept(self):
        true, dev, arr, _ = device(rate=200, seconds=60, stamp="device", lose=[(5, 1), (6, 2), (20, 60)])
        t, info = clock.align(dev, arr, 200, offsets(true, 0, 1234.5, noise_ms=0.0))
        self.assertEqual(info.method, "stamps")
        self.assertLess(np.max(np.abs(t - true)) * 1000, 0.1)
        self.assertEqual(info.lost, 63)

    def test_latency_is_subtracted(self):
        true, dev, arr, _ = device(seconds=20, stamp="device")
        a, _ = clock.align(dev, arr, 500, offsets(true, 0, 1234.5, noise_ms=0))
        b, _ = clock.align(dev, arr, 500, offsets(true, 0, 1234.5, noise_ms=0), latency_ms=25)
        self.assertAlmostEqual(float(np.mean(a - b)), 0.025, places=9)


class FreeClock(unittest.TestCase):
    """Regular stamps from a device clock that nobody compares with the computer clock (Enobio with NIC2)."""

    def test_drift_is_found_in_the_arrival_times(self):
        true, dev, arr, _ = device(seconds=1200, drift_ppm=-45, offset=0.25, stamp="device", jitter_ms=8)
        self.assertGreater(spread_ms(true, dev), 20)                    # the stamps alone are off by many ms
        t, info = clock.align(dev, arr, 500)
        self.assertEqual(info.method, "follow")
        self.assertLess(spread_ms(true, t), 1.5)
        self.assertAlmostEqual(info.drift_ppm, 45, delta=2)
        self.assertLess(abs(float(np.median(t - true)) - 0.005), 0.002)  # only the constant 5 ms delay is left

    def test_stamps_that_restart_at_zero(self):
        true, dev, arr, _ = device(seconds=700, stamp="device", offset=0.0, jitter_ms=6)
        stamps = (dev - 100.0) % 200.0                                  # NIC2 did this in a real recording
        t, info = clock.align(stamps, arr, 500)
        self.assertEqual((info.method, info.restarts, info.gaps), ("follow", 3, []))
        self.assertLess(spread_ms(true, t), 2.0)

    def test_dropouts_that_restart_the_stamps(self):
        # Enobio over WiFi: the link drops, one stray sample with a stamp of its own arrives, and a few seconds later
        # the stream goes on with stamps that start from a new value
        true, dev, arr, _ = device(seconds=900, drift_ppm=-45, offset=0.02, stamp="device", jitter_ms=5)
        rng = np.random.default_rng(5)
        keep = np.ones(len(true), bool)
        for at in (200.0, 420.0, 700.0):
            inside = (true > 100.0 + at) & (true < 100.0 + at + 25.0)
            keep[inside] = False
            stray = np.flatnonzero(inside)[10000]
            keep[stray] = True
            arr[stray], dev[stray] = true[stray] + 0.02, true[stray] + 0.0193
            dev[true >= 100.0 + at + 25.0] += float(rng.uniform(-0.03, 0.03))
        t, info = clock.align(dev[keep], arr[keep], 500, timing="follow")
        self.assertEqual(len(info.gaps), 6)
        error = t - true[keep]
        whole = np.ones(len(t), bool)
        whole[np.flatnonzero(np.isin(np.flatnonzero(keep), [np.flatnonzero(true > 100.0 + a)[0] + 10000
                                                            for a in (200.0, 420.0, 700.0)]))] = False
        error = error[whole]
        self.assertLess(1000 * float(np.max(np.abs(error - np.median(error)))), 1.5)

    def test_stamps_far_away_from_the_computer_clock(self):
        true, dev, arr, _ = device(seconds=60, stamp="device", offset=104543.0, jitter_ms=6)
        t, info = clock.align(dev, arr, 500)
        self.assertEqual(info.method, "follow")
        self.assertLess(abs(float(np.median(t - true)) - 0.005), 0.002)

    def test_good_stamps_are_left_alone(self):
        true, dev, arr, _ = device(seconds=900, stamp="device", offset=0.0, jitter_ms=15, latency_ms=80)
        t, info = clock.align(dev, arr, 500)
        self.assertEqual(info.method, "stamps")
        self.assertLess(np.max(np.abs(t - true)) * 1000, 0.01)


class Grid(unittest.TestCase):
    """Stamps made on arrival, and devices that send only a sample counter."""

    def test_jitter_is_removed(self):
        true, dev, arr, _ = device(seconds=120, jitter_ms=10)
        t, info = clock.align(dev, arr, 500, offsets(true, 0, 1234.5))
        self.assertEqual(info.method, "grid")
        self.assertGreater(spread_ms(true, dev), 30)
        self.assertLess(spread_ms(true, t), 1.5)
        self.assertAlmostEqual(info.rate, 500, delta=0.05)

    def test_wrong_nominal_rate_is_measured(self):
        true, dev, arr, _ = device(rate=500, true_rate=499.2, seconds=120, jitter_ms=4)
        t, info = clock.align(dev, arr, 500, offsets(true, 0, 1234.5))
        self.assertAlmostEqual(info.rate, 499.2, delta=0.05)
        self.assertLess(spread_ms(true, t), 1.5)

    def test_lost_samples_leave_a_gap(self):
        true, dev, arr, _ = device(seconds=120, jitter_ms=5, lose=[(40, 200), (80, 1500)])
        t, info = clock.align(dev, arr, 500, offsets(true, 0, 1234.5))
        self.assertLess(spread_ms(true, t), 2.5)
        self.assertEqual(len(info.gaps), 2)
        self.assertAlmostEqual(info.gaps[0].seconds, 0.4, delta=0.01)
        self.assertAlmostEqual(info.lost, 1700, delta=8)

    def test_a_stall_without_loss_leaves_no_gap(self):
        for length in (0.3, 0.8, 2.5, 5.0):
            for chunk in (1, 10, 100):
                with self.subTest(length=length, chunk=chunk):
                    true, dev, arr, _ = device(seconds=120, jitter_ms=5, stall=[(50, length)], chunk=chunk)
                    t, info = clock.align(dev, arr, 500, offsets(true, 0, 1234.5))
                    self.assertEqual((info.gaps, info.lost), ([], 0))
                    self.assertLess(spread_ms(true, t), 2.5)

    def test_long_stalls_that_drain_slowly(self):
        # after a pause of 5 s the biosignalsplux link needed half a minute to deliver everything that was waiting
        n = 500 * 300
        true = 100.0 + np.arange(n) / 500.0
        rng = np.random.default_rng(2)
        arr = true + 0.01 + np.repeat(rng.gamma(1.0, 0.008, n // 10), 10)
        for at, late, drain in ((80.0, 5.0, 30.0), (200.0, 10.0, 60.0)):
            waiting = late * (1.0 - (true - 100.0 - at - late) / drain)
            waiting = np.where(true < 100.0 + at, 0.0, np.where(true < 100.0 + at + late, 100.0 + at + late - true, waiting))
            arr = arr + np.where((true < 100.0 + at + late), np.maximum(waiting, 0.0),
                                 np.maximum(0.0, late * 0.6 * (1.0 - (true - 100.0 - at - late) / drain)))
        arr = np.maximum.accumulate(arr)
        for seq in (np.arange(n), None):
            with self.subTest(counter=seq is not None):
                t, info = clock.align(arr, arr, 500, seq=seq, timing="grid")
                self.assertEqual((info.lost, info.gaps), (0, []))
                self.assertLess(spread_ms(true, t), 3.0)

    def test_counter_finds_every_lost_sample(self):
        rng = np.random.default_rng(3)
        lose = [(float(s), int(k)) for s, k in zip(np.sort(rng.uniform(1, 110, 40)), rng.integers(1, 30, 40))]
        true, dev, arr, seq = device(seconds=120, jitter_ms=8, lose=lose)
        t, info = clock.align(dev, arr, 500, offsets(true, 0, 1234.5), seq=seq)
        self.assertEqual(info.lost, 60000 - len(true))
        self.assertLess(spread_ms(true, t), 1.5)

    def test_counter_that_wraps(self):
        true, dev, arr, seq = device(seconds=300, jitter_ms=8, lose=[(131.0, 40)])
        t, info = clock.align(dev, arr, 500, offsets(true, 0, 1234.5), seq=seq % 65536)
        self.assertEqual((info.lost, info.restarts), (40, 0))
        self.assertLess(spread_ms(true, t), 1.5)

    def test_counter_that_restarts_after_a_dropout(self):
        true, dev, arr, seq = device(seconds=120, jitter_ms=5, lose=[(60.0, 2500)])
        seq = np.where(true > 160.0, seq - seq[true > 160.0][0], seq)
        t, info = clock.align(arr, arr, 500, seq=seq, timing="grid")
        self.assertEqual(info.restarts, 1)
        self.assertAlmostEqual(info.gaps[0].seconds, 5.0, delta=0.05)
        self.assertLess(spread_ms(true, t), 3.0)

    def test_sample_clock_that_wanders(self):
        # the biosignalsplux clock moved by up to +-35 ms per minute, up and down, in a real session
        n = 500 * 1500
        true = 100.0 + np.arange(n) / 500.0
        wander = 0.15 * np.sin(2 * np.pi * (true - 100.0) / 1100.0)     # up to 51 ms per minute
        true = true + wander
        rng = np.random.default_rng(0)
        arr = np.maximum.accumulate(true + 0.012 + np.repeat(rng.gamma(1.0, 0.012, n // 10), 10))
        t, info = clock.align(arr, arr, 500, seq=np.arange(n), timing="grid")
        self.assertEqual((info.lost, info.gaps), (0, []))
        self.assertLess(spread_ms(true, t), 4.0)


class SmallCases(unittest.TestCase):
    def test_irregular_streams_keep_their_times(self):
        t = np.array([1.0, 1.5, 4.0, 4.1])
        out, info = clock.align(t, t, 0, None)
        self.assertEqual(info.method, "none")
        np.testing.assert_array_equal(out, t)

    def test_empty_and_single_sample(self):
        self.assertEqual(len(clock.align([], [], 500)[0]), 0)
        self.assertEqual(clock.align([5.0], [5.0], 500)[0].tolist(), [5.0])

    def test_few_samples(self):
        for n in (2, 3, 7, 30, 700):
            for timing in ("auto", "stamps", "follow", "grid"):
                with self.subTest(n=n, timing=timing):
                    t = 10.0 + np.arange(n) / 500
                    out, info = clock.align(t, t + 0.01, 500, timing=timing)
                    self.assertEqual(len(out), n)
                    self.assertTrue(np.all(np.isfinite(out)))
                    self.assertEqual(info.lost, 0)

    def test_times_never_go_backwards(self):
        true, dev, arr, _ = device(seconds=60, jitter_ms=30, chunk=100, lose=[(20, 300)], stall=[(40, 1.0)])
        for timing in ("auto", "stamps", "follow", "grid"):
            t, _ = clock.align(dev, arr, 500, offsets(true, 0, 1234.5), timing=timing)
            self.assertGreaterEqual(float(np.diff(t).min()), 0.0)


class Offsets(unittest.TestCase):
    def test_clock_reset_gives_two_lines(self):
        t = np.arange(0, 200, 5.0)
        v = np.where(t < 100, 10.0, -250.0) + np.random.default_rng(0).normal(0, 3e-4, len(t))
        lines = clock.fit_offsets(t, v)
        self.assertEqual(len(lines), 2)
        self.assertAlmostEqual(float(lines[0].at(50)), 10.0, places=2)
        self.assertAlmostEqual(float(lines[1].at(150)), -250.0, places=2)

    def test_one_wild_reading_is_ignored(self):
        t = np.arange(0, 200, 5.0)
        v = 10.0 + 20e-6 * t
        v[17] += 0.4
        lines = clock.fit_offsets(t, v)
        self.assertEqual(len(lines), 1)
        self.assertAlmostEqual(float(lines[0].at(180)), 10.0 + 20e-6 * 180, places=4)

    def test_no_measurement(self):
        self.assertEqual(clock.fit_offsets([], []), [])


class Counter(unittest.TestCase):
    def test_restart_counts_on(self):
        count, restarts = clock.unwrap_counter([10, 11, 12, 0, 1, 2])
        self.assertEqual((count.tolist(), restarts.tolist()), ([0, 1, 2, 3, 4, 5], [3]))

    def test_wrap(self):
        count, restarts = clock.unwrap_counter([253, 254, 255, 0, 1, 4])
        self.assertEqual((count.tolist(), restarts.tolist()), ([0, 1, 2, 3, 4, 7], []))


if __name__ == "__main__":
    unittest.main()
