import importlib.util
from pathlib import Path
from struct import unpack
from tempfile import TemporaryDirectory
import unittest

from event_recorder import EventRecorder


def _mp4_top_boxes(path):
    size = path.stat().st_size
    boxes = []
    with path.open("rb") as stream:
        while stream.tell() < size:
            start = stream.tell()
            header = stream.read(8)
            if len(header) != 8:
                break
            length, kind = unpack(">I4s", header)
            if length == 1:
                length = int.from_bytes(stream.read(8), "big")
            elif length == 0:
                length = size - start
            boxes.append(kind)
            stream.seek(start + length)
    return boxes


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
            clip_path = event_dir / "clip.mp4"
            if importlib.util.find_spec("imageio_ffmpeg"):
                boxes = _mp4_top_boxes(clip_path)
                self.assertIn(b"moov", boxes)
                self.assertIn(b"mdat", boxes)
                self.assertLess(boxes.index(b"moov"), boxes.index(b"mdat"))
            video = cv2.VideoCapture(str(clip_path))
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

    def test_large_portrait_frames_are_capped_faststart_and_abortable(self):
        import cv2
        import numpy as np
        from event_media import MediaWriter

        with TemporaryDirectory() as directory:
            writer = MediaWriter(Path(directory) / "portrait", 10)
            frame = np.full((1920, 1080, 3), 120, dtype=np.uint8)
            writer.set_thumbnail(frame)
            writer.write(frame, 0)
            writer.write(frame, 500)
            duration = writer.finish(1000)
            self.assertEqual(duration, 1000)
            video = cv2.VideoCapture(str(writer.clip))
            try:
                self.assertEqual(int(video.get(cv2.CAP_PROP_FRAME_WIDTH)), 720)
                self.assertEqual(int(video.get(cv2.CAP_PROP_FRAME_HEIGHT)), 1280)
                self.assertEqual(int(video.get(cv2.CAP_PROP_FRAME_COUNT)), 10)
            finally:
                video.release()
            if importlib.util.find_spec("imageio_ffmpeg"):
                boxes = _mp4_top_boxes(writer.clip)
                self.assertLess(boxes.index(b"moov"), boxes.index(b"mdat"))

            aborted = MediaWriter(Path(directory) / "aborted", 10)
            aborted.set_thumbnail(frame)
            aborted.write(frame, 0)
            aborted.write(frame, 100)
            aborted.abort()
            self.assertFalse(aborted.clip.exists())
            self.assertFalse(aborted.thumbnail.exists())
