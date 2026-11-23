from datetime import timezone
from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.db import OperationalError
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from .media import MEDIA_FILES, event_directory, serve_file
from .models import Event
from .serializers import EventUpload
from .storage import register_event


def event_data(event, owner):
    identity = event.key.event_id
    data = {
        "event_id": str(identity),
        "owner": owner.get_username(),
        "title": event.title,
        "zone_name": event.zone_name,
        "target_class": event.target_class,
        "detected_ms": event.detected_ms,
        "clip_duration_ms": event.clip_duration_ms,
        "thumbnail_url": reverse("events:thumbnail", args=[identity]),
        "clip_url": reverse("events:clip", args=[identity]),
    }
    for field in ("first_detected_at", "last_detected_at", "registered_at"):
        utc = getattr(event, field).astimezone(timezone.utc)
        data[field] = utc.isoformat().replace("+00:00", "Z")
    return data


def owned_event(user, event_id):
    return get_object_or_404(Event.objects.visible_to(user), key__event_id=event_id)


@method_decorator(never_cache, name="dispatch")
class PrivateAPI(APIView):
    authentication_classes = [TokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]


class Collection(PrivateAPI):
    parser_classes = [MultiPartParser]

    def get(self, request):
        events = Event.objects.visible_to(request.user)
        if "min_detected_seconds" in request.query_params:
            seconds = serializers.DecimalField(max_digits=16, decimal_places=3, min_value=0)
            minimum = seconds.run_validation(request.query_params["min_detected_seconds"])
            events = events.filter(detected_ms__gte=int(minimum * 1000))
        return Response([event_data(event, request.user) for event in events])

    def post(self, request):
        upload = EventUpload(data=request.data)
        upload.is_valid(raise_exception=True)
        try:
            delivery_id = UUID(request.headers.get("Idempotency-Key", ""))
        except ValueError:
            delivery_id = None
        if delivery_id != upload.validated_data["event_id"]:
            raise serializers.ValidationError({"Idempotency-Key": "event_id와 같은 UUID가 필요합니다."})
        try:
            event, status = register_event(request.user, upload.validated_data)
        except OperationalError as exc:
            # SQLite can briefly refuse the write lock during concurrent uploads.
            if "locked" not in str(exc).lower():
                raise
            return Response({"detail": "잠시 후 재전송해 주세요."}, 503, headers={"Retry-After": "1"})
        if status == 410:
            return Response({"detail": "보관 기간이 지난 사건입니다."}, status)
        if status == 409:
            return Response({"detail": "같은 사건 ID의 내용이 다릅니다."}, status)
        return Response(event_data(event, request.user), status)


class Detail(PrivateAPI):
    def get(self, request, event_id):
        return Response(event_data(owned_event(request.user, event_id), request.user))


class Media(PrivateAPI):
    def perform_content_negotiation(self, request, force=False):
        # Success is a binary HttpResponse with its own MIME type. Some players
        # send only Accept: video/mp4 and would otherwise get DRF's 406 before
        # our view runs. Only error responses need a DRF renderer.
        renderer = JSONRenderer()
        return renderer, renderer.media_type

    def get(self, request, event_id, kind):
        event = owned_event(request.user, event_id)
        path = event_directory(event.key) / MEDIA_FILES[kind]
        content_type = "video/mp4" if kind == "clip" else "image/jpeg"
        return serve_file(request, path, content_type)


@never_cache
@login_required
@require_safe
def web_list(request):
    return render(request, "events/list.html", {"events": Event.objects.visible_to(request.user)})


@never_cache
@login_required
@require_safe
def web_detail(request, event_id):
    event = owned_event(request.user, event_id)
    return render(request, "events/detail.html", {"event": event})
