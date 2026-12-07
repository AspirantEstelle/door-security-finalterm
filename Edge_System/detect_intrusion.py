"""Record one camera or one video into account-owned intrusion events."""
import argparse
import logging
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from changedetection import ChangeDetection
from edge_outbox import Outbox, Uploader, UploadWorker, add_connection_options
from event_recorder import EventRecorder, Zone

ROOT = Path(__file__).resolve().parent


class CaptureClock:
    """Camera time comes from monotonic capture, file time from presentation timestamps."""
    def __init__(self, live, fps, wall_start):
        self.live = live
        self.period = 1000 / fps
        self.wall_start = wall_start
        self.monotonic_start = time.monotonic()
        self.last = None
        self.file_frame = 0

    def stamp(self, pts):
        if self.live:
            value = round((time.monotonic() - self.monotonic_start) * 1000)
        else:
            # Some OpenCV backends only report zero/NaN PTS. Use the source
            # frame rate to recover regular file timestamps in that case.
            if math.isfinite(pts) and pts >= 0 and (self.last is None or pts > self.last):
                value = round(pts)
            else:
                value = 0 if self.last is None else max(round(self.file_frame * self.period),
                                                        round(self.last + self.period))
            self.file_frame += 1
        if self.last is not None:
            value = max(self.last + 1, value)
        self.last = value
        return value

    def end(self):
        if self.last is None:
            return 0
        if self.live:
            return max(self.last + 1, round((time.monotonic() - self.monotonic_start) * 1000))
        return self.last + max(1, round(self.period))

    def wall_time(self, offset_ms):
        return (self.wall_start + timedelta(milliseconds=offset_ms)).astimezone(timezone.utc).isoformat()


def annotate(frame, boxes, zone, target, cv2):
    height, width = frame.shape[:2]
    cv2.rectangle(frame, (int(zone.left * width), int(zone.top * height)),
                  (min(width - 1, int(zone.right * width)), min(height - 1, int(zone.bottom * height))),
                  (255, 170, 40), 2)
    detected = False
    for box in boxes:
        if box.label == target:
            inside = zone.matches(box, width, height, target)
            detected = detected or inside
            color = (40, 220, 80) if inside else (50, 170, 240)
            cv2.rectangle(frame, (int(box.left), int(box.top)), (int(box.right), int(box.bottom)), color, 2)
            cv2.circle(frame, (int((box.left + box.right) / 2), int(box.bottom)), 4, color, -1)
            cv2.putText(frame, target, (int(box.left), max(15, int(box.top) - 4)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 1)
    return detected


def run(args):
    import cv2
    from event_media import MediaWriter, pack_frame, unpack_frame
    from yolo_detector import YoloDetector

    zone = Zone(*args.zone)
    live = args.source.isdecimal()
    if not live and not Path(args.source).is_file():
        raise ValueError("Source must be a local video file or a camera index.")
    if live and args.recorded_at:
        raise ValueError("--recorded-at applies to video files.")
    if args.start_disarmed and not args.view:
        raise ValueError("--start-disarmed requires --view so Space can enable recording.")
    if not args.zone_name.strip() or not args.title_prefix.strip() or not 0 < args.confidence <= 1:
        raise ValueError("Set a zone name, title prefix, and confidence in (0, 1].")
    if len(args.zone_name) > 100 or len(args.title_prefix) > 180:
        raise ValueError("Use up to 100 characters for the zone name and 180 for the title prefix.")
    recording_date = datetime.fromisoformat(args.recorded_at) if args.recorded_at else None
    if recording_date and recording_date.utcoffset() is None:
        raise ValueError("--recorded-at must include its UTC offset (e.g. +09:00).")

    outbox = Outbox(args.state_dir, args.server, args.username)
    sender = None if args.queue_only else Uploader(outbox, os.getenv("PHOTOBLOG_PASSWORD"))
    model = YoloDetector(args.weights, args.device, args.confidence)
    if args.target not in [model.names[i] for i in range(len(model.names))]:
        raise ValueError(f"Unknown COCO target: {args.target}")
    capture = cv2.VideoCapture(int(args.source) if live else args.source)
    worker = UploadWorker(sender) if sender else None
    try:
        if not capture.isOpened():
            raise ValueError(f"Cannot open input {args.source}")
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            if not live:
                raise ValueError("Video does not report a valid playback frame rate.")
            fps = 25.0
        clock = CaptureClock(live, fps, recording_date or datetime.now(timezone.utc))

        def complete(event_id, first_ms, last_ms, detected_ms, clip_duration_ms):
            outbox.publish({
                "event_id": event_id, "title": outbox.next_title(args.title_prefix),
                "zone_name": args.zone_name, "target_class": args.target,
                "first_detected_at": clock.wall_time(first_ms), "last_detected_at": clock.wall_time(last_ms),
                "detected_ms": detected_ms, "clip_duration_ms": clip_duration_ms,
            })

        recorder = EventRecorder(lambda event_id, _: MediaWriter(outbox.stage_dir(event_id), fps),
                                 complete, pack_frame=pack_frame, unpack_frame=unpack_frame)
        changes = ChangeDetection()
        armed = not args.start_disarmed
        if armed:
            recorder.enable()
        if worker:
            worker.thread.start()
        logging.info("account=%s target=%s zone=%s armed=%s fps=%.3f", outbox.username,
                     args.target, args.zone_name, armed, fps)
        try:
            while True:
                ok, frame = capture.read()
                if not ok:
                    if clock.last is None:
                        raise ValueError("Input opened but returned no video frames.")
                    break
                timestamp = clock.stamp(capture.get(cv2.CAP_PROP_POS_MSEC))
                boxes = model(frame) if armed else []
                appeared = changes.add(boxes)
                if appeared:
                    logging.info("classes appeared: %s", ", ".join(appeared))
                detected = annotate(frame, boxes, zone, args.target, cv2)
                if armed:
                    recorder.feed(timestamp, frame, detected)
                if args.view:
                    # Draw status on a separate preview so toggling cannot mutate buffered images.
                    height, width = frame.shape[:2]
                    if max(height, width) > 960:
                        scale = 960 / max(height, width)
                        preview = cv2.resize(frame, (round(width * scale), round(height * scale)),
                                             interpolation=cv2.INTER_AREA)
                    else:
                        preview = frame.copy()
                    label = ("ARMED" if armed else "OFF") + "  |  Space: toggle    Q: quit"
                    cv2.putText(preview, label, (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
                    cv2.imshow("Intrusion monitor", preview)
                    key = cv2.waitKey(1) & 0xFF
                    if key in (27, ord("q")) or cv2.getWindowProperty("Intrusion monitor", cv2.WND_PROP_VISIBLE) < 1:
                        break
                    if key == ord(" "):
                        armed = not armed
                        changes.reset()
                        if armed:
                            recorder.enable()
                        else:
                            recorder.disable(clock.end())
                        logging.info("armed=%s", armed)
        finally:
            if armed:
                recorder.disable(clock.end())
    finally:
        capture.release()
        if args.view:
            cv2.destroyAllWindows()
        if worker and worker.thread.ident is not None:
            worker.close()
    # Include the final EOF/toggle event of a short recording, even if the
    # background poll hadn't seen it. Later retries remain durable.
    if sender:
        sender.drain()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="0", help="Camera index, or a local video path")
    parser.add_argument("--weights", type=Path, default=ROOT / "yolov5s.pt")
    parser.add_argument("--device", default="", help="cpu, 0 for first CUDA device, or empty for auto")
    parser.add_argument("--confidence", type=float, default=0.25)
    parser.add_argument("--zone", type=float, nargs=4, default=(0.2, 0.1, 0.85, 1.0),
                        metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"), help="Normalized rectangle from 0 to 1")
    parser.add_argument("--zone-name", default="방문 주변")
    parser.add_argument("--target", default="person")
    parser.add_argument("--title-prefix", default="방문-5748")
    parser.add_argument("--recorded-at", help="File playback origin, ISO 8601 with UTC offset")
    parser.add_argument("--view", action="store_true", help="Preview; Space toggles recording, Q or Esc finishes")
    parser.add_argument("--start-disarmed", action="store_true")
    parser.add_argument("--queue-only", action="store_true", help="Save without making network requests")
    add_connection_options(parser)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        run(args)
    except KeyboardInterrupt:
        logging.info("Capture interrupted; completed events remain available in the outbox.")
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"Capture failed: {exc}\n")


if __name__ == "__main__":
    main()
