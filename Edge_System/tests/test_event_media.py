import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from event_recorder import EventRecorder


@unittest.skipUnless(importlib.util.find_spec("cv2"), "OpenCV is needed for media tests")
class EventMediaTests(unittest.TestCase):
    def test_decodable_mp4_and_matching_thumbnail(self):
        import cv2
        import numpy as np
        from event_media import MediaWriter, pack_frame, unpack_frame

        with TemporaryDirectory() as directory:
            events = []
            recorder = EventRecorder(lambda event_id, first: MediaWriter(Path(directory) / event_id, 5),
                                     lambda *event: events.append(event),
                                     pack_frame=pack_frame, unpack_frame=unpack_frame)
            recorder.enable()
            for time in range(0, 25200, 200):
                detected = 10000 <= time < 14000 or 16000 <= time < 20000
                frame = np.full((96, 128, 3), 190 if detected else 40, dtype=np.uint8)
                recorder.feed(time, frame, detected)
            recorder.disable(25200)
            self.assertEqual(len(events), 1)
            event_id, first, last, detected, duration = events[0]
            self.assertEqual((first, last, detected, duration), (10000, 20000, 8000, 20000))
            event_dir = Path(directory) / event_id
            self.assertGreater(unpack_frame((event_dir / "thumbnail.jpg").read_bytes()).mean(), 160)
            video = cv2.VideoCapture(str(event_dir / "clip.mp4"))
            try:
                self.assertEqual(int(video.get(cv2.CAP_PROP_FRAME_COUNT)), 100)
                fourcc = int(video.get(cv2.CAP_PROP_FOURCC)).to_bytes(4, "little")
                self.assertIn(fourcc.lower(), (b"avc1", b"h264"))
                for index, visible in [(0, False), (25, True), (48, False), (55, True), (99, False)]:
                    video.set(cv2.CAP_PROP_POS_FRAMES, index)
                    ok, decoded = video.read()
                    self.assertTrue(ok)
                    self.assertEqual(bool(decoded.mean() > 110), visible)
            finally:
                video.release()
