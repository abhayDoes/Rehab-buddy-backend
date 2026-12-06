from __future__ import annotations

import base64
import logging
import threading
import time
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np

from app.core.config import get_settings
from app.schemas import NormalizedLandmarkSchema

logger = logging.getLogger(__name__)

MODEL_PATH = Path(__file__).resolve().parents[2] / "models" / "pose_landmarker_lite.task"


class PoseDetector:
    """
    Server-side MediaPipe PoseLandmarker (Tasks API) detector for incoming camera frames.
    Lazily initializes PoseLandmarker on first frame.
    """

    def __init__(self) -> None:
        self._landmarker = None
        self._init_attempted = False
        self._init_error: Optional[str] = None
        self._last_timestamp_ms = 0
        self._lock = threading.Lock()

    def is_ready(self) -> bool:
        return self._landmarker is not None

    def get_init_error(self) -> Optional[str]:
        return self._init_error

    def _ensure_initialized(self) -> bool:
        if self._landmarker is not None:
            return True
        if self._init_attempted:
            return False
        self._init_attempted = True

        settings = get_settings()
        try:
            import mediapipe as mp
            from mediapipe.tasks import python as mp_python
            from mediapipe.tasks.python import vision as mp_vision

            if not MODEL_PATH.exists():
                self._init_error = f"Pose model not found at {MODEL_PATH}"
                logger.warning(self._init_error)
                return False

            base_options = mp_python.BaseOptions(
                model_asset_path=str(MODEL_PATH),
                delegate=mp_python.BaseOptions.Delegate.CPU,
            )
            options = mp_vision.PoseLandmarkerOptions(
                base_options=base_options,
                running_mode=mp_vision.RunningMode.VIDEO,
                num_poses=1,
                min_pose_detection_confidence=settings.pose_min_detection_confidence,
                min_pose_presence_confidence=settings.pose_min_detection_confidence,
                min_tracking_confidence=settings.pose_min_tracking_confidence,
            )
            self._landmarker = mp_vision.PoseLandmarker.create_from_options(options)
            self._mp = mp
            self._init_error = None
            logger.info("Initialized MediaPipe PoseLandmarker (Tasks API) from %s", MODEL_PATH)
            return True
        except Exception as exc:
            self._init_error = str(exc)
            logger.warning("Failed to initialize MediaPipe PoseLandmarker: %s", exc)
            return False

    @staticmethod
    def decode_base64_image(image_base64: str) -> Optional[np.ndarray]:
        if not image_base64:
            return None
        raw = image_base64
        if "," in raw and raw.startswith("data:"):
            raw = raw.split(",", 1)[1]
        try:
            data = base64.b64decode(raw)
        except Exception:
            return None
        return PoseDetector.decode_bytes_image(data)

    @staticmethod
    def decode_bytes_image(data: bytes) -> Optional[np.ndarray]:
        if not data:
            return None
        arr = np.frombuffer(data, dtype=np.uint8)
        return cv2.imdecode(arr, cv2.IMREAD_COLOR)

    def detect_from_bgr(
        self, frame_bgr: np.ndarray
    ) -> Tuple[Optional[List[NormalizedLandmarkSchema]], int, int]:
        height, width = frame_bgr.shape[:2]
        frame_rgb = np.ascontiguousarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))

        with self._lock:
            if not self._ensure_initialized() or self._landmarker is None:
                return None, width, height

            mp_image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=frame_rgb)

            now_ms = int(time.monotonic() * 1000)
            if now_ms <= self._last_timestamp_ms:
                now_ms = self._last_timestamp_ms + 1
            self._last_timestamp_ms = now_ms

            result = self._landmarker.detect_for_video(mp_image, now_ms)

        if not result.pose_landmarks or len(result.pose_landmarks) == 0:
            return None, width, height

        landmarks = [
            NormalizedLandmarkSchema(
                x=float(lm.x),
                y=float(lm.y),
                z=float(lm.z),
                visibility=float(getattr(lm, "visibility", 1.0) or 1.0),
                presence=float(getattr(lm, "presence", 1.0) or 1.0),
            )
            for lm in result.pose_landmarks[0]
        ]
        return landmarks, width, height

    def close(self) -> None:
        if self._landmarker is not None:
            try:
                self._landmarker.close()
            except Exception:
                pass
            self._landmarker = None


pose_detector = PoseDetector()
