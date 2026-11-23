import json
import tempfile
import unittest
from email.parser import BytesParser
from email.policy import default
from pathlib import Path
from uuid import uuid4

import requests

from changedetection import ChangeDetection
from detect_intrusion import CaptureClock
from edge_outbox import Outbox, Uploader
from event_recorder import FrameDetection


class Reply:
    def __init__(self, status, body):
        self.status_code = status
        self.body = body

    def json(self):
        return self.body


class FakeService:
    """Accept a first POST, lose its reply, then acknowledge the identical retry."""
    def __init__(self):
        self.accepted = {}
        self.expired = False

    def post(self, url, *, data, headers=None, **kwargs):
        if url.endswith("/api-token-auth/"):
            return Reply(200, {"token": "test-token"})
        assert headers["Authorization"] == "Token test-token"
        event_id = headers["Idempotency-Key"]
        if self.expired:
            return Reply(410, {})
        body = b"".join(data)
        assert len(data) == len(body)
        message = BytesParser(policy=default).parsebytes(
            ("Content-Type: " + headers["Content-Type"] + "\r\n\r\n").encode() + body)
        parts = {part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
                 for part in message.iter_parts()}
        if event_id not in self.accepted:
            self.accepted[event_id] = parts
            raise requests.ConnectionError("ack lost")
        assert self.accepted[event_id] == parts
        return Reply(200, {"event_id": event_id})


class EdgeOutboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.box = Outbox(self.temp.name, "http://localhost:8000", "alice")
        self.event_id = str(uuid4())
        self.fields = {"event_id": self.event_id, "title": self.box.next_title("방문-5748")}
        self.folder = self.box.stage_dir(self.event_id)
        self.folder.mkdir()
        (self.folder / "thumbnail.jpg").write_bytes(b"photo fixture")
        (self.folder / "clip.mp4").write_bytes(b"clip fixture")

    def test_lost_reply_recovery_owner_and_cleanup(self):
        self.box.publish(self.fields)
        remote = FakeService()
        Uploader(self.box, "test", remote).flush_once()
        self.assertEqual(self.box.status()[0]["state"], "pending")
        self.assertTrue((self.folder / "clip.mp4").exists())

        other = Outbox(self.temp.name, "http://localhost:8000", "bob")
        self.assertEqual(other.status(), [])
        recovered = Outbox(self.temp.name, "http://localhost:8000", "alice")
        recovered.retry()
        Uploader(recovered, "test", remote).flush_once()
        self.assertEqual(recovered.status()[0]["state"], "sent")
        self.assertFalse(self.folder.exists())
        self.assertEqual(remote.accepted[self.event_id]["clip"], b"clip fixture")
        self.assertEqual(remote.accepted[self.event_id]["title"].decode(), "방문-5748-01")

    def test_manifest_recovery_and_terminal_expiry(self):
        self.box.recover()
        self.assertIsNone(self.box.claim())
        (self.folder / "event.json").write_text(json.dumps(self.fields), encoding="utf-8")
        self.box.recover()
        remote = FakeService()
        remote.expired = True
        Uploader(self.box, "test", remote).flush_once()
        self.box.retry()
        self.assertIsNone(self.box.claim())
        self.assertEqual(self.box.status()[0]["state"], "expired")
        self.assertFalse(self.folder.exists())

    def test_file_timestamps_and_class_changes(self):
        clock = CaptureClock(False, 25, None)
        self.assertEqual([clock.stamp(v) for v in (0, 40, 140, 0)], [0, 40, 140, 180])
        self.assertEqual(clock.end(), 220)
        changes = ChangeDetection()
        box = FrameDetection("person", 0, 0, 2, 2)
        self.assertEqual(changes.add([box]), ["person"])
        self.assertEqual(changes.add([box, box]), [])
        changes.add([])
        self.assertEqual(changes.add([box]), ["person"])


if __name__ == "__main__":
    unittest.main()
