"""Region checks and event timing, independent of cameras, codecs and the network."""

from collections import deque
from dataclasses import dataclass
from uuid import uuid4


@dataclass(frozen=True)
class FrameDetection:
    label: str
    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True)
class Zone:
    left: float
    top: float
    right: float
    bottom: float

    def __post_init__(self):
        if not (0 <= self.left < self.right <= 1 and 0 <= self.top < self.bottom <= 1):
            raise ValueError("The zone must be a nonempty normalized rectangle.")

    def matches(self, detection, width, height, target_class):
        foot_x = (detection.left + detection.right) / 2
        return (
            detection.label == target_class
            and self.left * width <= foot_x <= self.right * width
            and self.top * height <= detection.bottom <= self.bottom * height
        )


@dataclass
class _ActiveEvent:
    event_id: str
    writer: object
    first_detection: int
    last_detection_end: int
    detected_ms: int = 0
    missing_since: int | None = None


def _identity(value):
    return value


class EventRecorder:
    """Samples hold their state until the next timestamp. All intervals are [start, end)."""

    def __init__(self, writer_factory, on_complete, *, pack_frame=_identity, unpack_frame=_identity,
                 pre_ms=5000, post_ms=5000):
        if pre_ms < 0 or post_ms <= 0:
            raise ValueError("Pre-roll must be nonnegative and post-roll must be positive.")
        self.writer_factory = writer_factory
        self.on_complete = on_complete
        self.pack_frame = pack_frame
        self.unpack_frame = unpack_frame
        self.pre_ms = pre_ms
        self.post_ms = post_ms
        self.enabled = False
        self.history = deque()
        self._event = None
        self._previous_ms = None

    @property
    def recording(self):
        return self._event is not None

    def enable(self):
        self.enabled = True

    def _advance(self, now):
        if self._previous_ms is not None and now < self._previous_ms:
            raise ValueError("Frame timestamps must be nondecreasing.")
        event = self._event
        if event is not None:
            if event.missing_since is None:
                event.detected_ms += now - self._previous_ms
                event.last_detection_end = now
            elif now >= event.missing_since + self.post_ms:
                self._finish(event.missing_since + self.post_ms)
        self._previous_ms = now

    def _start(self, now, frame):
        event_id = str(uuid4())
        writer = self.writer_factory(event_id, now)
        self._event = _ActiveEvent(event_id, writer, now, now)
        writer.set_thumbnail(frame)
        for timestamp, packed in self.history:
            # The oldest sample may cover the exact start of the pre-roll interval.
            writer.write(self.unpack_frame(packed), max(timestamp, now - self.pre_ms))

    def feed(self, timestamp_ms, frame, detected):
        if not self.enabled:
            return
        try:
            self._advance(timestamp_ms)
            while len(self.history) > 1 and self.history[1][0] <= timestamp_ms - self.pre_ms:
                self.history.popleft()
            if detected and not self.recording:
                self._start(timestamp_ms, frame)
            event = self._event
            if event is not None:
                event.writer.write(frame, timestamp_ms)
                if detected:
                    event.missing_since = None
                elif event.missing_since is None:
                    event.missing_since = timestamp_ms
            # A second event can start exactly at the first event's post-roll boundary.
            # Keep the recent frames available in both idle and recording states.
            self.history.append((timestamp_ms, self.pack_frame(frame)))
        except Exception:
            self.abort()
            raise

    def _finish(self, end_ms):
        event = self._event
        duration = event.writer.finish(end_ms)
        self._event = None
        self.on_complete(event.event_id, event.first_detection, event.last_detection_end,
                         event.detected_ms, duration)

    def disable(self, end_ms):
        """Finish through the exclusive end of the last available frame."""
        if not self.enabled:
            return
        try:
            self._advance(end_ms)
            if self.recording:
                self._finish(end_ms)
        finally:
            self.abort()

    def abort(self):
        """Discard an unfinished recording, for example after an encoding error."""
        event, self._event = self._event, None
        self.enabled = False
        self._previous_ms = None
        self.history.clear()
        if event is not None:
            event.writer.abort()
