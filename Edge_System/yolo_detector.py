"""COCO YOLOv5 v7.0 inference adapted from the course detect_intrusion.run loop."""
import hashlib
import json
import logging
import sys
from pathlib import Path

from event_recorder import FrameDetection

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "third_party" / "yolov5"


class YoloDetector:
    def __init__(self, weights, device_name, confidence):
        # torch.load in the course YOLO version consumes a pickle. Only accept
        # the pinned upstream model, including when its path is overridden.
        spec = json.loads((ROOT / "MODEL.json").read_text(encoding="utf-8"))
        if not weights.is_file():
            raise ValueError("Model not found. Run python download_model.py first.")
        if hashlib.sha256(weights.read_bytes()).hexdigest() != spec["sha256"]:
            raise ValueError("Model digest differs from MODEL.json.")
        sys.path.insert(0, str(VENDOR))
        import torch
        from models.common import DetectMultiBackend
        from utils.augmentations import letterbox
        from utils.general import non_max_suppression, scale_boxes
        from utils.torch_utils import select_device

        self.torch = torch
        self.letterbox = letterbox
        self.nms = non_max_suppression
        self.scale_boxes = scale_boxes
        self.model = DetectMultiBackend(str(weights), device=select_device(device_name))
        self.confidence = confidence
        self.names = self.model.names
        if len(self.names) != 80:
            raise ValueError(f"Expected all 80 COCO classes, got {len(self.names)}")
        logging.info("model=%s classes=%s confidence=%s", weights, len(self.names), confidence)

    def __call__(self, frame):
        import numpy as np

        image = self.letterbox(frame, 640, stride=self.model.stride, auto=True)[0]
        image = np.ascontiguousarray(image.transpose(2, 0, 1)[::-1])
        with self.torch.inference_mode():
            tensor = self.torch.from_numpy(image).to(self.model.device).float().div_(255)[None]
            detections = self.nms(self.model(tensor), self.confidence, 0.45)[0]
            detections[:, :4] = self.scale_boxes(tensor.shape[2:], detections[:, :4], frame.shape)
            return [
                FrameDetection(self.names[int(cls)], left, top, right, bottom)
                for left, top, right, bottom, _, cls in detections.cpu().tolist()
            ]
