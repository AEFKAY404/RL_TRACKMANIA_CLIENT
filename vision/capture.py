"""Verified HWND-targeted Trackmania capture with an explicit DXcam fallback."""

from __future__ import annotations

import ctypes
import os
import threading
import time
from abc import ABC, abstractmethod
from ctypes import wintypes
from dataclasses import dataclass


TH32CS_SNAPPROCESS = 0x00000002
GW_OWNER = 4
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class CaptureError(RuntimeError):
    pass


@dataclass(frozen=True)
class CaptureRect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def as_tuple(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.right, self.bottom


@dataclass(frozen=True)
class CaptureSource:
    hwnd: int
    process_id: int
    process_executable: str
    client_width: int
    client_height: int
    backend: str

    def describe(self) -> str:
        return (
            "Capture source:\n"
            f"  process: {self.process_executable}\n"
            f"  pid: {self.process_id}\n"
            f"  hwnd: 0x{self.hwnd:08X}\n"
            f"  backend: {self.backend}\n"
            f"  client: {self.client_width}x{self.client_height}"
        )


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = (
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    )


def parse_rect(value: str) -> CaptureRect:
    try:
        parts = [int(part.strip()) for part in value.split(",")]
    except ValueError as exc:
        raise ValueError("capture rectangle must contain four integers") from exc
    if len(parts) != 4:
        raise ValueError("capture rectangle must be left,top,right,bottom")
    rect = CaptureRect(*parts)
    if rect.width <= 0 or rect.height <= 0:
        raise ValueError("capture rectangle must have positive width and height")
    return rect


def _enable_physical_coordinates() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except AttributeError:
            pass


def _process_names() -> dict[int, str]:
    kernel32 = ctypes.windll.kernel32
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == INVALID_HANDLE_VALUE:
        raise CaptureError("could not enumerate Windows processes")
    names: dict[int, str] = {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while found:
            names[int(entry.th32ProcessID)] = entry.szExeFile
            found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return names


class TrackmaniaWindow:
    """Resolve only a valid top-level window owned by Trackmania.exe."""

    def __init__(self, process_name: str = "Trackmania.exe") -> None:
        _enable_physical_coordinates()
        self.process_name = process_name
        self._user32 = ctypes.windll.user32

    def _client_rect_for_hwnd(self, hwnd: int) -> CaptureRect:
        client = wintypes.RECT()
        if not self._user32.GetClientRect(hwnd, ctypes.byref(client)):
            raise CaptureError("could not read the Trackmania client rectangle")
        top_left = wintypes.POINT(client.left, client.top)
        bottom_right = wintypes.POINT(client.right, client.bottom)
        if not self._user32.ClientToScreen(hwnd, ctypes.byref(top_left)):
            raise CaptureError("could not translate Trackmania client coordinates")
        if not self._user32.ClientToScreen(hwnd, ctypes.byref(bottom_right)):
            raise CaptureError("could not translate Trackmania client coordinates")
        return CaptureRect(top_left.x, top_left.y, bottom_right.x, bottom_right.y)

    def _window_rect_for_hwnd(self, hwnd: int) -> CaptureRect:
        rect = wintypes.RECT()
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise CaptureError("could not read the Trackmania window rectangle")
        return CaptureRect(rect.left, rect.top, rect.right, rect.bottom)

    def find(self) -> CaptureSource:
        process_names = _process_names()
        candidates: list[tuple[int, int, CaptureRect]] = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        @callback_type
        def callback(hwnd: int, _: int) -> bool:
            if not self._user32.IsWindowVisible(hwnd):
                return True
            if self._user32.GetWindow(hwnd, GW_OWNER):
                return True
            pid = wintypes.DWORD()
            self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            executable = process_names.get(int(pid.value), "")
            if executable.casefold() != self.process_name.casefold():
                return True
            try:
                client = self._client_rect_for_hwnd(hwnd)
            except CaptureError:
                return True
            if client.width > 0 and client.height > 0:
                candidates.append((hwnd, int(pid.value), client))
            return True

        self._user32.EnumWindows(callback, 0)
        if not candidates:
            raise CaptureError(
                f"no visible top-level window owned by {self.process_name} was found"
            )
        hwnd, pid, client = max(candidates, key=lambda item: item[2].width * item[2].height)
        return CaptureSource(
            hwnd=hwnd,
            process_id=pid,
            process_executable=process_names[pid],
            client_width=client.width,
            client_height=client.height,
            backend="Windows.Graphics.Capture",
        )

    def validate(self, source: CaptureSource) -> CaptureSource:
        if not self._user32.IsWindow(source.hwnd):
            raise CaptureError("Trackmania window was destroyed or recreated")
        pid = wintypes.DWORD()
        self._user32.GetWindowThreadProcessId(source.hwnd, ctypes.byref(pid))
        if int(pid.value) != source.process_id:
            raise CaptureError("Trackmania window was destroyed or recreated")
        if self._user32.IsIconic(source.hwnd):
            raise CaptureError(
                "Trackmania is minimized; Windows Graphics Capture does not produce "
                "reliable frames for minimized windows"
            )
        client = self._client_rect_for_hwnd(source.hwnd)
        if client.width <= 0 or client.height <= 0:
            raise CaptureError("Trackmania client area is empty")
        return CaptureSource(
            hwnd=source.hwnd,
            process_id=source.process_id,
            process_executable=source.process_executable,
            client_width=client.width,
            client_height=client.height,
            backend=source.backend,
        )

    def client_crop(self, source: CaptureSource, frame_width: int, frame_height: int) -> CaptureRect:
        client = self._client_rect_for_hwnd(source.hwnd)
        window = self._window_rect_for_hwnd(source.hwnd)
        left = max(0, client.left - window.left)
        top = max(0, client.top - window.top)
        right = min(frame_width, left + client.width)
        bottom = min(frame_height, top + client.height)
        crop = CaptureRect(left, top, right, bottom)
        if crop.width <= 0 or crop.height <= 0:
            raise CaptureError("captured window frame does not contain a valid client area")
        return crop


class CaptureBackend(ABC):
    source: CaptureSource

    @abstractmethod
    def capture(self):
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        raise NotImplementedError

    @property
    @abstractmethod
    def frame_sequence(self) -> int:
        raise NotImplementedError


class WindowCaptureBackend(CaptureBackend):
    """Persistent Windows.Graphics.Capture session bound to a verified HWND."""

    def __init__(
        self,
        process_name: str = "Trackmania.exe",
        target_fps: float = 60.0,
        startup_timeout: float = 10.0,
    ) -> None:
        try:
            from windows_capture import WindowsCapture
        except ImportError as exc:
            raise CaptureError(
                "windows-capture is not installed; activate .venv and install requirements.txt"
            ) from exc
        self._WindowsCapture = WindowsCapture
        self._window = TrackmaniaWindow(process_name)
        self._target_fps = target_fps
        self._startup_timeout = startup_timeout
        self._condition = threading.Condition()
        self._latest = None
        self._generation = 0
        self._closed = False
        self._error: str | None = None
        self._control = None
        self._capture_session = None
        self.source = self._window.find()
        self._start_session()

    def _start_session(self) -> None:
        minimum_interval = max(1, round(1000.0 / self._target_fps))
        session = self._WindowsCapture(
            cursor_capture=False,
            draw_border=False,
            secondary_window=False,
            minimum_update_interval=minimum_interval,
            window_hwnd=self.source.hwnd,
        )

        @session.event
        def on_frame_arrived(frame, _capture_control) -> None:
            try:
                # Copy once while the native mapped frame is valid. The output is BGR.
                bgr = frame.frame_buffer[:, :, :3].copy()
                crop = self._window.client_crop(self.source, frame.width, frame.height)
                bgr = bgr[crop.top:crop.bottom, crop.left:crop.right]
                if bgr.size == 0:
                    raise CaptureError("Windows Graphics Capture produced an empty client frame")
                with self._condition:
                    self._latest = bgr
                    self._generation += 1
                    self._condition.notify_all()
            except Exception as exc:
                with self._condition:
                    self._error = str(exc)
                    self._condition.notify_all()

        @session.event
        def on_closed() -> None:
            with self._condition:
                self._closed = True
                self._condition.notify_all()

        self._capture_session = session
        try:
            self._control = session.start_free_threaded()
        except Exception as exc:
            raise CaptureError(f"could not start Windows Graphics Capture: {exc}") from exc
        deadline = time.monotonic() + self._startup_timeout
        with self._condition:
            while self._generation == 0 and not self._closed and self._error is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._condition.wait(remaining)
            if self._error:
                raise CaptureError(self._error)
            if self._closed:
                raise CaptureError("Trackmania closed before the first frame arrived")
            if self._generation == 0:
                raise CaptureError("timed out waiting for a Trackmania window frame")

    def _restart_for_new_window(self, source: CaptureSource) -> None:
        self.close()
        self.source = source
        self._latest = None
        self._generation = 0
        self._closed = False
        self._error = None
        self._start_session()

    def capture(self):
        try:
            current = self._window.validate(self.source)
        except CaptureError as exc:
            if "destroyed or recreated" not in str(exc):
                raise
            self._restart_for_new_window(self._window.find())
            current = self.source
        if (current.client_width, current.client_height) != (
            self.source.client_width,
            self.source.client_height,
        ):
            self.source = CaptureSource(
                **{**self.source.__dict__, "client_width": current.client_width, "client_height": current.client_height}
            )
        with self._condition:
            if self._error:
                raise CaptureError(self._error)
            if self._closed:
                raise CaptureError("Trackmania capture session closed")
            if self._latest is None:
                raise CaptureError("no Trackmania frame is available")
            return self._latest

    def close(self) -> None:
        control = self._control
        self._control = None
        if control is not None:
            try:
                control.stop()
                control.wait()
            except Exception:
                pass
        self._capture_session = None

    @property
    def frame_sequence(self) -> int:
        with self._condition:
            return self._generation


class DxcamCaptureBackend(CaptureBackend):
    """Explicit debug fallback that captures desktop pixels and may be contaminated."""

    def __init__(
        self,
        process_name: str = "Trackmania.exe",
        manual_rect: CaptureRect | None = None,
        output_idx: int = 0,
    ) -> None:
        try:
            import dxcam
        except ImportError as exc:
            raise CaptureError("DXcam is not installed") from exc
        self._window = TrackmaniaWindow(process_name)
        verified = self._window.find()
        self._manual_rect = manual_rect
        self.source = CaptureSource(
            **{**verified.__dict__, "backend": "DXGI Desktop Duplication (unsafe debug fallback)"}
        )
        self._generation = 0
        try:
            self._camera = dxcam.create(
                output_idx=output_idx,
                output_color="BGR",
                backend="dxgi",
                processor_backend="cv2",
            )
        except Exception as exc:
            raise CaptureError(f"could not initialize DXcam: {exc}") from exc

    def capture(self):
        current = self._window.validate(self.source)
        rect = self._manual_rect or self._window._client_rect_for_hwnd(current.hwnd)
        try:
            frame = self._camera.grab(region=rect.as_tuple(), new_frame_only=False)
        except Exception as exc:
            raise CaptureError(f"DXGI capture failed: {exc}") from exc
        if frame is None:
            raise CaptureError("DXcam returned no frame")
        self._generation += 1
        return frame

    def close(self) -> None:
        camera = getattr(self, "_camera", None)
        if camera is not None:
            camera.release()
            self._camera = None

    @property
    def frame_sequence(self) -> int:
        return self._generation


class TrackmaniaCapture(CaptureBackend):
    """Capture facade. The safe HWND-targeted backend is always the default."""

    def __init__(
        self,
        backend: str = "window",
        process_name: str = "Trackmania.exe",
        manual_rect: CaptureRect | None = None,
        output_idx: int = 0,
        target_fps: float = 60.0,
    ) -> None:
        if backend == "window":
            if manual_rect is not None:
                raise CaptureError("--rect is only valid with --capture-backend dxcam")
            self._backend = WindowCaptureBackend(process_name, target_fps)
        elif backend == "dxcam":
            self._backend = DxcamCaptureBackend(process_name, manual_rect, output_idx)
        else:
            raise CaptureError(f"unknown capture backend: {backend}")

    @property
    def source(self) -> CaptureSource:
        return self._backend.source

    def capture(self):
        return self._backend.capture()

    def close(self) -> None:
        self._backend.close()

    @property
    def frame_sequence(self) -> int:
        return self._backend.frame_sequence

    def __enter__(self) -> "TrackmaniaCapture":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
