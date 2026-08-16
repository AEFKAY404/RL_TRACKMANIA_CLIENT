"""Benchmark Trackmania-window capture without connecting to the Mac."""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vision.capture import CaptureError, TrackmaniaCapture, parse_rect
from vision.preprocess import preprocess_frame


def percentile(values: list[float], percent: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * percent / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (position - low) * (ordered[high] - ordered[low])


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark Trackmania window capture")
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--hz", type=float, default=20.0)
    parser.add_argument("--width", type=int, default=160)
    parser.add_argument("--height", type=int, default=90)
    parser.add_argument("--rgb", action="store_true")
    parser.add_argument("--capture-backend", choices=("window", "dxcam"), default="window")
    parser.add_argument("--process-name", default="Trackmania.exe")
    parser.add_argument("--rect", help="manual left,top,right,bottom screen rectangle")
    parser.add_argument("--output-idx", type=int, default=0)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--save-sample", metavar="PATH")
    parser.add_argument("--isolation-test", action="store_true")
    args = parser.parse_args()
    if args.seconds <= 0 or args.hz <= 0 or args.width <= 0 or args.height <= 0:
        parser.error("seconds, Hz, width, and height must be positive")
    try:
        manual = parse_rect(args.rect) if args.rect else None
    except ValueError as exc:
        parser.error(str(exc))

    latencies: list[float] = []
    preprocess_latencies: list[float] = []
    unique_sequences: set[int] = set()
    frames = 0
    period_ns = round(1e9 / args.hz)
    start_ns = time.perf_counter_ns()
    deadline_ns = start_ns
    last_processed = None
    try:
        if args.isolation_test:
            print(
                "Window-isolation test: while preview runs, focus Trackmania, then "
                "Alt+Tab and cover it partially and fully with PowerShell, a browser, "
                "and Explorer. None may appear in the preview. Finally minimize "
                "Trackmania; capture must fail clearly rather than show desktop pixels."
            )
        with TrackmaniaCapture(
            backend=args.capture_backend,
            process_name=args.process_name,
            manual_rect=manual,
            output_idx=args.output_idx,
            target_fps=max(args.hz, 60.0),
        ) as capture:
            print(capture.source.describe())
            while time.perf_counter_ns() - start_ns < args.seconds * 1e9:
                remaining = deadline_ns - time.perf_counter_ns()
                if remaining > 0:
                    time.sleep(remaining / 1e9)
                capture_start = time.perf_counter_ns()
                frame = capture.capture()
                capture_end = time.perf_counter_ns()
                preprocess_start = time.perf_counter_ns()
                last_processed = preprocess_frame(
                    frame, args.width, args.height, not args.rgb
                )
                preprocess_end = time.perf_counter_ns()
                latencies.append((capture_end - capture_start) / 1e6)
                preprocess_latencies.append((preprocess_end - preprocess_start) / 1e6)
                unique_sequences.add(capture.frame_sequence)
                frames += 1
                deadline_ns += period_ns
                if args.preview:
                    import cv2

                    preview = (
                        last_processed[:, :, 0]
                        if last_processed.shape[2] == 1
                        else last_processed[:, :, ::-1]
                    )
                    cv2.imshow("Trackmania RL capture", preview)
                    if cv2.waitKey(1) & 0xFF == 27:
                        break
    except (CaptureError, RuntimeError) as exc:
        print(f"Capture error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCapture test interrupted.")
    finally:
        if args.preview:
            try:
                import cv2
                cv2.destroyAllWindows()
            except ImportError:
                pass

    elapsed = (time.perf_counter_ns() - start_ns) / 1e9
    if not latencies:
        print("No frames captured.")
        return 1
    if args.save_sample and last_processed is not None:
        import cv2
        sample = last_processed[:, :, 0] if last_processed.shape[2] == 1 else last_processed[:, :, ::-1]
        if not cv2.imwrite(args.save_sample, sample):
            print(f"Warning: could not save {args.save_sample}", file=sys.stderr)
    print(f"Frames: {frames}")
    print(f"Sampling loop rate: {frames / elapsed:.2f} Hz")
    print(f"Unique WGC frame rate observed: {len(unique_sequences) / elapsed:.2f} Hz")
    print(f"Capture latency mean: {statistics.fmean(latencies):.3f} ms")
    print(f"Capture latency median: {statistics.median(latencies):.3f} ms")
    print(f"Capture latency P95: {percentile(latencies, 95):.3f} ms")
    print(f"Preprocessing latency mean: {statistics.fmean(preprocess_latencies):.3f} ms")
    print(f"Preprocessing latency median: {statistics.median(preprocess_latencies):.3f} ms")
    print(f"Preprocessing latency P95: {percentile(preprocess_latencies, 95):.3f} ms")
    print(f"Processed dimensions: {last_processed.shape}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
