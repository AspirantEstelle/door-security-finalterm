import unittest

from event_recorder import EventRecorder, FrameDetection, Zone


class SampleWriter:
    def __init__(self):
        self.frames = []
        self.thumbnail = None
        self.end = None
        self.aborted = False

    def set_thumbnail(self, frame):
        self.thumbnail = frame

    def write(self, frame, timestamp_ms):
        self.frames.append((timestamp_ms, frame))

    def finish(self, end_ms):
        self.end = end_ms
        return end_ms - self.frames[0][0]

    def abort(self):
        self.aborted = True


class EventTimingTests(unittest.TestCase):
    def setUp(self):
        self.writers = []
        self.events = []
        self.recorder = EventRecorder(self.new_writer, lambda *args: self.events.append(args))

    def new_writer(self, event_id, first_detected_ms):
        writer = SampleWriter()
        self.writers.append(writer)
        return writer

    def capture(self, samples):
        for time, visible in samples:
            self.recorder.feed(time, time, visible)

    def test_mode_and_zone(self):
        zone = Zone(0.25, 0.25, 0.75, 0.75)
        self.assertTrue(zone.matches(FrameDetection("person", 50, 0, 100, 75), 100, 100, "person"))
        self.assertFalse(zone.matches(FrameDetection("person", 50, 0, 100, 76), 100, 100, "person"))
        self.assertFalse(zone.matches(FrameDetection("dog", 50, 0, 100, 75), 100, 100, "person"))
        self.capture([(0, True)])
        self.recorder.enable()
        self.capture([(1000, False), (2000, False)])
        self.assertFalse(self.writers)
        self.capture([(3000, True), (4000, True)])
        self.recorder.disable(5000)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.writers[0].frames[0][0], 1000)

    def test_eight_seconds_visible_twenty_seconds_of_clip(self):
        self.recorder.enable()
        self.capture((t, 10000 <= t < 14000 or 16000 <= t < 20000) for t in range(0, 26000, 100))
        self.recorder.disable(26000)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0][1:], (10000, 20000, 8000, 20000))
        writer = self.writers[0]
        self.assertEqual((writer.frames[0][0], writer.frames[-1][0], writer.end), (5000, 24900, 25000))
        self.assertEqual(writer.thumbnail, 10000)

    def test_gap_boundaries(self):
        for gap, expected in [(4900, 1), (5000, 2)]:
            with self.subTest(gap=gap):
                self.events.clear()
                self.recorder.enable()
                self.capture([(0, True), (1000, False), (1000 + gap, True)])
                self.recorder.disable(2000 + gap)
                self.assertEqual(len(self.events), expected)
                self.assertEqual(len({event[0] for event in self.events}), expected)
                self.assertEqual(sum(event[3] for event in self.events), 2000)

    def test_irregular_sample_times_and_simultaneous_people(self):
        self.recorder.enable()
        samples = [(0, 1), (137, 1), (3000, 2), (7000, 1), (9999, 1), (10000, 0)]
        self.capture((timestamp, count > 0) for timestamp, count in samples)
        self.recorder.disable(16000)
        self.assertEqual(self.events[0][1:], (0, 10000, 10000, 15000))

    def test_short_buffer_and_new_session(self):
        self.recorder.enable()
        self.capture([(0, False), (2000, True)])
        self.recorder.disable(2300)
        self.recorder.enable()
        self.capture([(0, True)])
        self.recorder.disable(150)
        self.assertEqual([event[3:] for event in self.events], [(300, 2300), (150, 150)])
        self.assertEqual(self.writers[1].frames, [(0, 0)])

    def test_irregular_frames_cover_the_start_of_pre_roll(self):
        self.recorder.enable()
        self.capture([(0, False), (4300, False), (5900, False), (10100, True)])
        self.recorder.disable(10500)
        self.assertEqual(self.writers[0].frames, [(5100, 4300), (5900, 5900), (10100, 10100)])
        self.assertEqual(self.events[0][3:], (400, 5400))

    def test_failed_clip_is_discarded(self):
        self.recorder.enable()
        self.capture([(0, True)])
        self.writers[0].finish = lambda end: self.fail_encode()
        with self.assertRaises(OSError):
            self.recorder.disable(100)
        self.assertTrue(self.writers[0].aborted)
        self.assertFalse(self.events)

    @staticmethod
    def fail_encode():
        raise OSError("encoder failed")
