"""H.264/MP4 output. The camera clock determines playback length even with slow inference."""

import math
import sys
from pathlib import Path

import cv2
import numpy as np


def pack_frame(frame, quality=85):
    """Keep five seconds of JPEGs in the RAM buffer instead of raw color images."""
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise OSError("Could not encode JPEG.")
    return encoded.tobytes()


def unpack_frame(data):
    frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise OSError("Could not decode buffered JPEG.")
    return frame


MAX_CLIP_EDGE = 1280


def _clip_dimensions(width, height, max_edge):
    if max_edge and max(width, height) > max_edge:
        scale = max_edge / max(width, height)
        width = max(2, int(round(width * scale)) // 2 * 2)
        height = max(2, int(round(height * scale)) // 2 * 2)
    else:
        width += width % 2
        height += height % 2
    return width, height


class MediaWriter:
    def __init__(self, stage_dir, fps, *, max_edge=MAX_CLIP_EDGE):
        if not math.isfinite(fps) or fps <= 0:
            raise ValueError("The video frame rate must be positive and finite.")
        if max_edge is not None and max_edge < 2:
            raise ValueError("max_edge must be at least 2 pixels or None.")
        # Use a whole output rate supported by both encoders. Input timestamps can be fractional-rate.
        self.fps = max(1, round(fps))
        self.max_edge = max_edge
        self.directory = Path(stage_dir)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.clip = self.directory / "clip.mp4"
        self.thumbnail = self.directory / "thumbnail.jpg"
        if self.clip.exists() or self.thumbnail.exists():
            raise FileExistsError(f"Event directory already contains media: {self.directory}")
        self._encode = None
        self._close = None
        self._shape = None
        self._out_size = None
        self._pending_frame = None
        self._start_ms = None
        self._frame_count = 0

    def set_thumbnail(self, frame):
        self.thumbnail.write_bytes(pack_frame(frame, quality=92))

    def _open(self, size):
        try:
            import imageio_ffmpeg

            # Prefer libx264 with CRF + faststart over Windows MSMF, which
            # writes high-bitrate (~58 Mbps) clips with moov at the end.
            encoder = imageio_ffmpeg.write_frames(
                str(self.clip), size, pix_fmt_in="bgr24", pix_fmt_out="yuv420p",
                fps=self.fps, quality=None, codec="libx264", macro_block_size=1,
                output_params=[
                    "-profile:v", "baseline", "-preset", "veryfast",
                    "-crf", "26", "-movflags", "+faststart",
                ],
            )
            encoder.send(None)
            self._encode = encoder.send
            self._close = encoder.close
            return
        except ImportError:
            if sys.platform != "win32":
                raise
        writer = cv2.VideoWriter(str(self.clip), cv2.CAP_MSMF,
                                 cv2.VideoWriter_fourcc(*"H264"), self.fps, size)
        if not writer.isOpened():
            writer.release()
            raise OSError("Could not open an H.264 video encoder.")
        self._encode = writer.write
        self._close = writer.release

    def write(self, frame, timestamp_ms):
        if frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != 3:
            raise ValueError("Expected an 8-bit BGR frame.")
        if self._start_ms is None:
            self._start_ms = timestamp_ms
            self._shape = frame.shape
            height, width = frame.shape[:2]
            self._out_size = _clip_dimensions(width, height, self.max_edge)
            self._open(self._out_size)
        elif frame.shape != self._shape:
            raise ValueError("Frame dimensions changed during an event.")
        self._flush_until(timestamp_ms)
        height, width = frame.shape[:2]
        out_w, out_h = self._out_size
        if (width, height) != (out_w, out_h):
            if out_w >= width and out_h >= height:
                frame = cv2.copyMakeBorder(frame, 0, out_h - height, 0, out_w - width, cv2.BORDER_REPLICATE)
            else:
                frame = cv2.resize(frame, (out_w, out_h), interpolation=cv2.INTER_AREA)
        self._pending_frame = np.ascontiguousarray(frame)

    def _flush_until(self, end_ms):
        # Hold the previous sample until the next arrives. ceil preserves the exclusive end.
        duration_ms = end_ms - self._start_ms
        required_frames = (duration_ms * self.fps + 999) // 1000
        while self._frame_count < required_frames:
            self._encode(self._pending_frame)
            self._frame_count += 1

    def finish(self, end_ms):
        if self._pending_frame is None or not self.thumbnail.is_file():
            raise OSError("The event is missing video frames or its thumbnail.")
        self._flush_until(end_ms)
        if self._frame_count == 0:
            self._encode(self._pending_frame)
            self._frame_count = 1
        self._close_encoder()
        # Open the finished container and decode both ends before exposing it to the outbox.
        video = cv2.VideoCapture(str(self.clip))
        try:
            frames = round(video.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = video.get(cv2.CAP_PROP_FPS)
            if frames != self._frame_count or fps <= 0 or not video.read()[0]:
                raise OSError("Incomplete or undecodable event clip.")
            if frames > 1:
                video.set(cv2.CAP_PROP_POS_FRAMES, frames - 1)
                if not video.read()[0]:
                    raise OSError("Could not decode the last frame of the event.")
            return round(1000 * frames / fps)
        finally:
            video.release()

    def _close_encoder(self):
        close, self._close = self._close, None
        self._encode = None
        self._pending_frame = None
        if close is not None:
            close()

    def abort(self):
        try:
            self._close_encoder()
        finally:
            self.clip.unlink(missing_ok=True)
            self.thumbnail.unlink(missing_ok=True)
