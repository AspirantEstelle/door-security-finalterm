from datetime import timezone
from struct import unpack

from PIL import Image
from rest_framework import serializers


class Timestamp(serializers.DateTimeField):
    def enforce_timezone(self, value):
        if value.utcoffset() is None:
            raise serializers.ValidationError("시각에 UTC 또는 시간대 오프셋이 필요합니다.")
        return value.astimezone(timezone.utc)


def validate_jpeg(upload):
    try:
        with Image.open(upload) as image:
            if image.format != "JPEG":
                raise serializers.ValidationError("JPEG 사진이 필요합니다.")
            image.verify()
        upload.seek(-2, 2)
        if upload.read(2) != b"\xff\xd9":
            raise serializers.ValidationError("JPEG 파일이 완성되지 않았습니다.")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise serializers.ValidationError("올바른 JPEG 사진이 필요합니다.") from exc
    finally:
        upload.seek(0)
    return upload


def validate_mp4(upload):
    """Check top-level ISO BMFF box boundaries without loading the clip into RAM."""
    found = set()
    try:
        while upload.tell() < upload.size:
            start = upload.tell()
            header = upload.read(8)
            if len(header) != 8:
                break
            length, kind = unpack(">I4s", header)
            if length == 1:
                wide = upload.read(8)
                if len(wide) != 8:
                    break
                length = int.from_bytes(wide, "big")
            elif length == 0:
                length = upload.size - start
            end = start + length
            if end < upload.tell() or end > upload.size:
                break
            if end > upload.tell():
                found.add(kind)
            upload.seek(end)
        else:
            if {b"ftyp", b"moov", b"mdat"} <= found:
                return upload
        raise serializers.ValidationError("완성된 MP4 영상이 필요합니다.")
    finally:
        upload.seek(0)


class EventUpload(serializers.Serializer):
    event_id = serializers.UUIDField()
    title = serializers.CharField(max_length=200)
    zone_name = serializers.CharField(max_length=100)
    target_class = serializers.CharField(max_length=80)
    first_detected_at = Timestamp()
    last_detected_at = Timestamp()
    detected_ms = serializers.IntegerField(min_value=0, max_value=2**63 - 1)
    clip_duration_ms = serializers.IntegerField(min_value=0, max_value=2**63 - 1)
    thumbnail = serializers.FileField(validators=[validate_jpeg])
    clip = serializers.FileField(validators=[validate_mp4])

    def validate(self, data):
        if data["last_detected_at"] < data["first_detected_at"]:
            raise serializers.ValidationError("마지막 감지 시각이 최초 감지 시각보다 빠릅니다.")
        if data["detected_ms"] > data["clip_duration_ms"]:
            raise serializers.ValidationError("감지 시간은 영상 길이를 넘을 수 없습니다.")
        return data
