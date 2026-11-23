import hashlib
import json
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .media import MEDIA_FILES, discard_files, event_directory
from .models import Event, EventKey


def file_digest(upload):
    digest = hashlib.sha256()
    try:
        for chunk in upload.chunks():
            digest.update(chunk)
    finally:
        upload.seek(0)
    return digest.hexdigest()


def payload_digest(fields, uploads):
    # Extends the evaluation02 blog's canonical content digest to both uploads.
    content = dict(fields)
    for name in ("first_detected_at", "last_detected_at"):
        content[name] = content[name].isoformat()
    for name, upload in uploads.items():
        content[name] = file_digest(upload)
    encoded = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def register_event(owner, data):
    fields = dict(data)
    event_id = fields.pop("event_id")
    uploads = {name: fields.pop(name) for name in MEDIA_FILES}
    digest = payload_digest(fields, uploads)
    # Commit a reservation before touching the disk. A crash or failed commit
    # leaves unpublished files attached to a known key for retry or cleanup.
    key, _ = EventKey.objects.get_or_create(owner=owner, event_id=event_id)
    return publish(key, fields, uploads, digest)


@transaction.atomic
def publish(key, fields, uploads, digest):
    # A write locks the reservation on SQLite as well as PostgreSQL/MySQL.
    # This prevents competing requests from modifying the same private files.
    if not EventKey.objects.filter(pk=key.pk, retired=False).update(retired=False):
        return None, 410
    event = Event.objects.filter(key=key).first()
    if event is not None:
        if event.expires_at <= timezone.now():
            return None, 410
        if event.payload_digest != digest:
            return None, 409
        return event, 200

    folder = event_directory(key)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        for name, upload in uploads.items():
            with (folder / MEDIA_FILES[name]).open("wb") as stream:
                for chunk in upload.chunks():
                    stream.write(chunk)
        now = timezone.now()
        event = Event.objects.create(
            key=key, registered_at=now,
            expires_at=now + timedelta(days=settings.EVENT_RETENTION_DAYS),
            payload_digest=digest, **fields,
        )
    except Exception:
        discard_files(key)
        raise
    return event, 201


def purge_expired():
    """Remove expired media and abandoned partial writes under the writer's lock."""
    cutoff = timezone.now()
    candidates = EventKey.objects.filter(retired=False).filter(
        Q(event__expires_at__lte=cutoff) | Q(event__isnull=True)
    )
    count = 0
    for key in candidates.iterator():
        with transaction.atomic():
            if not EventKey.objects.filter(pk=key.pk, retired=False).update(retired=False):
                continue
            event = Event.objects.filter(key=key).first()
            if event is None:
                discard_files(key)
            elif event.expires_at <= cutoff:
                # Keep the expired row if unlink fails (e.g. an open Windows
                # file). A later maintenance run can retry that deletion.
                discard_files(key)
                event.delete()
                count += 1
    return count
