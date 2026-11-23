from datetime import timedelta
from io import BytesIO, StringIO
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from .media import event_directory
from .models import Event, EventKey


def jpeg():
    stream = BytesIO()
    Image.new("RGB", (8, 8), "green").save(stream, format="JPEG")
    return stream.getvalue()


def boxed_mp4(payload=b"test video bytes"):
    # Container-level fixture. Actual decoding is exercised by the edge and device.
    boxes = [(b"ftyp", b"isom\x00\x00\x02\x00isom"), (b"moov", b"metadata"), (b"mdat", payload)]
    return b"".join(pack(">I4s", len(data) + 8, kind) + data for kind, data in boxes)


class EventsContractTests(TransactionTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        config = override_settings(PRIVATE_MEDIA_ROOT=self.root)
        config.enable()
        self.addCleanup(config.disable)
        self.owner = get_user_model().objects.create_user(username="edge-user")
        self.client = APIClient()
        self.sign_in(self.owner)
        self.identity = str(uuid4())

    def sign_in(self, user):
        token, _ = Token.objects.get_or_create(user=user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def post(self, identity=None, video=None, key=None, **fields):
        event_id = identity or self.identity
        data = {
            "event_id": event_id, "title": "방문-5748-01",
            "zone_name": "방문 주변", "target_class": "person",
            "first_detected_at": "2026-11-23T12:00:00+09:00",
            "last_detected_at": "2026-11-23T12:00:14+09:00",
            "detected_ms": 10000, "clip_duration_ms": 20000,
            "thumbnail": SimpleUploadedFile("photo.jpg", jpeg(), "image/jpeg"),
            "clip": SimpleUploadedFile("record.mp4", boxed_mp4() if video is None else video, "video/mp4"),
            **fields,
        }
        return self.client.post("/api/events/", data, format="multipart",
                                HTTP_IDEMPOTENCY_KEY=event_id if key is None else key)

    def test_idempotent_delivery_compares_fields_and_both_files(self):
        response = self.post()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["first_detected_at"], "2026-11-23T03:00:00Z")
        retry = self.post(first_detected_at="2026-11-23T03:00:00Z")
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.data["registered_at"], response.data["registered_at"])
        self.assertEqual(self.post(video=boxed_mp4(b"new video")).status_code, 409)
        self.assertEqual(self.post(title="다른 제목").status_code, 409)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(len([path for path in self.root.rglob("*") if path.is_file()]), 2)

    def test_filter_exact_milliseconds_and_latest_first(self):
        self.post(detected_ms=9999)
        newer = str(uuid4())
        self.post(newer, first_detected_at="2026-11-23T12:00:01+09:00")
        self.assertEqual([e["event_id"] for e in self.client.get("/api/events/").json()], [newer, self.identity])
        filtered = self.client.get("/api/events/?min_detected_seconds=10")
        self.assertEqual([e["event_id"] for e in filtered.json()], [newer])
        self.assertEqual(self.client.get("/api/events/?min_detected_seconds=-1").status_code, 400)

    def test_token_session_owner_and_media_range(self):
        self.assertEqual(self.post(owner="spoof").data["owner"], "edge-user")
        detail = f"/api/events/{self.identity}/"
        clip = detail + "clip/"
        thumbnail = detail + "thumbnail/"
        partial = self.client.get(clip, HTTP_RANGE="bytes=4-11", HTTP_ACCEPT="video/mp4")
        self.assertEqual(partial.status_code, 206)
        self.assertEqual(partial["Content-Range"], f"bytes 4-11/{len(boxed_mp4())}")
        self.assertEqual(b"".join(partial.streaming_content), boxed_mp4()[4:12])
        self.assertIn("no-store", partial["Cache-Control"])
        self.assertEqual(self.client.get(clip, HTTP_RANGE="bytes=999-").status_code, 416)
        self.assertEqual(self.client.head(clip)["Content-Length"], str(len(boxed_mp4())))
        self.client.credentials()
        self.assertEqual(self.client.get(detail).status_code, 401)
        self.assertEqual(self.client.get(clip).status_code, 401)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(f"/events/{self.identity}/"), "방문-5748-01")
        photo = self.client.get(thumbnail, HTTP_ACCEPT="image/jpeg")
        self.assertEqual(b"".join(photo.streaming_content), jpeg())
        self.client.logout()
        other = get_user_model().objects.create_user(username="other")
        self.sign_in(other)
        self.assertEqual(self.client.get("/api/events/").json(), [])
        for url in (detail, thumbnail, clip):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(other)
        self.assertEqual(self.client.get(f"/events/{self.identity}/").status_code, 404)
        self.assertEqual(self.post().status_code, 201)  # UUID scope is per owner.

    def test_expired_event_hidden_then_purged_and_retired(self):
        self.post()
        folder = event_directory(EventKey.objects.get())
        Event.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.get("/api/events/").json(), [])
        for suffix in ("", "thumbnail/", "clip/"):
            self.assertEqual(self.client.get(f"/api/events/{self.identity}/{suffix}").status_code, 404)
        self.assertEqual(self.post().status_code, 410)
        call_command("purge_expired_events", stdout=StringIO())
        self.assertFalse(folder.exists())
        self.assertFalse(Event.objects.exists())
        self.assertTrue(EventKey.objects.get().retired)
        self.assertEqual(self.post().status_code, 410)

    def test_invalid_inputs_do_not_publish(self):
        self.assertEqual(self.post(key=str(uuid4())).status_code, 400)
        self.assertEqual(self.post(detected_ms=20001).status_code, 400)
        self.assertEqual(self.post(video=b"truncated").status_code, 400)
        self.assertEqual(self.post(first_detected_at="2026-11-23T12:00:00").status_code, 400)
        self.assertFalse(EventKey.objects.exists())

    def test_deleting_an_event_or_account_removes_private_media(self):
        self.post()
        folder = event_directory(EventKey.objects.get())
        Event.objects.get().delete()
        self.assertFalse(folder.exists())
        self.assertEqual(self.post().status_code, 410)
        self.assertEqual(self.post(identity=str(uuid4())).status_code, 201)
        self.owner.delete()
        self.assertFalse(any(path.is_file() for path in self.root.rglob("*")))

    def test_failed_publication_commit_leaves_recoverable_reservation(self):
        EventKey.objects.create(owner=self.owner, event_id=self.identity)
        with patch.object(connection, "commit", side_effect=OperationalError("database is locked")):
            self.assertEqual(self.post().status_code, 503)
        self.assertFalse(Event.objects.exists())
        self.assertEqual(self.client.get("/api/events/").json(), [])
        call_command("purge_expired_events", stdout=StringIO())
        self.assertFalse(any(path.is_file() for path in self.root.rglob("*")))
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(self.post().status_code, 200)
