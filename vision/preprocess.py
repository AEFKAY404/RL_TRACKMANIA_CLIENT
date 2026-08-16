"""Resize and color-convert captured BGR frames for network transport."""

from __future__ import annotations


def preprocess_frame(frame, width: int = 160, height: int = 90, grayscale: bool = True):
    if width <= 0 or height <= 0:
        raise ValueError("output dimensions must be positive")
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise RuntimeError(
            "NumPy and OpenCV are required; install requirements.txt"
        ) from exc
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] < 3:
        raise ValueError("frame must be an HxWx3 NumPy BGR array")
    resized = cv2.resize(frame[:, :, :3], (width, height), interpolation=cv2.INTER_AREA)
    if grayscale:
        resized = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)[:, :, np.newaxis]
    else:
        resized = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
    return np.ascontiguousarray(resized, dtype=np.uint8)


def encode_jpeg(frame, quality: int = 80) -> bytes:
    if not 1 <= quality <= 100:
        raise ValueError("JPEG quality must be between 1 and 100")
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("OpenCV is required for JPEG encoding") from exc
    image = frame[:, :, 0] if frame.ndim == 3 and frame.shape[2] == 1 else frame[:, :, ::-1]
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("OpenCV could not encode the frame as JPEG")
    return encoded.tobytes()
