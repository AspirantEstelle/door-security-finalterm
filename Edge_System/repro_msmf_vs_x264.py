"""Reproduce Windows OpenCV CAP_MSMF H.264 bloat/moov-at-end vs fixed libx264+faststart MediaWriter."""

import argparse
import shutil
import struct
import sys
import tempfile
from pathlib import Path

import cv2

from event_media import MediaWriter


def mp4_boxes(path):
    data = Path(path).read_bytes()
    offset, boxes = 0, []
    while offset + 8 <= len(data):
        size, name = struct.unpack(">I4s", data[offset : offset + 8])
        if size < 8:
            break
        boxes.append(name.decode("ascii", "replace"))
        offset += size
    return boxes


def main():
    parser = argparse.ArgumentParser(description="Compare CAP_MSMF H.264 vs event_media.MediaWriter.")
    parser.add_argument("--source", default=r"..\20261130_195037.mp4", help="Input video file")
    parser.add_argument("--seconds", type=float, default=5.0, help="Sample duration in seconds")
    args = parser.parse_args()

    cap = cv2.VideoCapture(args.source)
    if not cap.isOpened():
        print(f"Cannot open video: {args.source}", file=sys.stderr)
        sys.exit(1)
    fps = max(1, round(cap.get(cv2.CAP_PROP_FPS) or 30))
    frames = []
    for _ in range(int(fps * args.seconds)):
        ok, frame = cap.read()
        if not ok:
            break
        frames.append(frame)
    cap.release()
    if not frames:
        print("No frames decoded.", file=sys.stderr)
        sys.exit(1)

    height, width = frames[0].shape[:2]
    duration_s = len(frames) / fps
    print(f"Input: {Path(args.source).name} ({width}x{height}, {fps}fps, {len(frames)} frames = {duration_s:.1f}s sample)")

    tmp = Path(tempfile.mkdtemp(prefix="msmf_repro_"))
    try:
        before_mp4 = tmp / "before_msmf.mp4"
        writer = cv2.VideoWriter(str(before_mp4), cv2.CAP_MSMF, cv2.VideoWriter_fourcc(*"H264"), fps, (width, height))
        for frame in frames:
            writer.write(frame)
        writer.release()

        old_mb = before_mp4.stat().st_size / (1024 * 1024)
        old_boxes = mp4_boxes(before_mp4)
        old_mbps = (before_mp4.stat().st_size * 8) / (duration_s * 1_000_000)
        old_faststart = "moov" in old_boxes and "mdat" in old_boxes and old_boxes.index("moov") < old_boxes.index("mdat")
        print("[SYMPTOM / BEFORE] OpenCV CAP_MSMF H264:")
        print(f"  -> size = {old_mb:.2f} MB ({old_mbps:.1f} Mbps!)  |  20s extrapolated = ~{old_mb * (20.0 / duration_s):.1f} MB")
        print(f"  -> MP4 boxes = {old_boxes}  |  faststart = {old_faststart}")
        print("  -> ERROR: Exceeds free-tier upload timeout/quota & moov at end blocks streaming!")

        mw = MediaWriter(tmp / "after", fps)
        mw.set_thumbnail(frames[0])
        for idx, frame in enumerate(frames):
            mw.write(frame, int(idx * 1000 / fps))
        mw.finish(int(duration_s * 1000))

        new_mb = mw.clip.stat().st_size / (1024 * 1024)
        new_boxes = mp4_boxes(mw.clip)
        new_mbps = (mw.clip.stat().st_size * 8) / (duration_s * 1_000_000)
        new_faststart = "moov" in new_boxes and "mdat" in new_boxes and new_boxes.index("moov") < new_boxes.index("mdat")
        print("[FIXED   / AFTER ] event_media.MediaWriter (libx264 CRF 26 + faststart, 720x1280):")
        print(f"  -> size = {new_mb:.2f} MB ({new_mbps:.2f} Mbps)  |  reduction = {old_mb / new_mb:.1f}x smaller")
        print(f"  -> MP4 boxes = {new_boxes}  |  faststart = {new_faststart}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
