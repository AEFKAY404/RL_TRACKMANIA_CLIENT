"""Verified, bounded Win32 foreground activation for the captured game HWND."""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from typing import Callable


SW_RESTORE = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class WindowFocusError(RuntimeError):
    pass


def focus_trackmania(
    hwnd: int,
    expected_process_id: int,
    timeout_seconds: float = 5.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    _user32=None,
    _kernel32=None,
    retry_interval_seconds: float = 0.075,
) -> bool:
    """Make a verified Trackmania HWND foreground; return True if already focused."""
    if timeout_seconds <= 0 or retry_interval_seconds <= 0:
        raise ValueError("focus timeout and retry interval must be positive")
    user32 = _user32 or ctypes.windll.user32
    kernel32 = _kernel32 or ctypes.windll.kernel32
    if _user32 is None:
        user32.IsWindow.argtypes = (wintypes.HWND,)
        user32.IsWindow.restype = wintypes.BOOL
        user32.IsIconic.argtypes = (wintypes.HWND,)
        user32.IsIconic.restype = wintypes.BOOL
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = (
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        )
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.ShowWindow.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = (wintypes.HWND,)
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.SetActiveWindow.argtypes = (wintypes.HWND,)
        user32.SetActiveWindow.restype = wintypes.HWND
        user32.AttachThreadInput.argtypes = (
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.BOOL,
        )
        user32.AttachThreadInput.restype = wintypes.BOOL
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        )
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL

    attempts = 0
    set_foreground_ever_succeeded = False
    attach_attempted = False
    last_error = 0

    def window_pid(window: int) -> tuple[int, int]:
        pid = wintypes.DWORD()
        thread_id = user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        return int(thread_id), int(pid.value)

    def process_name(pid: int) -> str:
        if pid <= 0 or _kernel32 is not None:
            return "unavailable"
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return "unavailable"
        try:
            size = wintypes.DWORD(32768)
            path = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                return path.value.rsplit("\\", 1)[-1]
            return "unavailable"
        finally:
            kernel32.CloseHandle(handle)

    def fail(reason: str) -> WindowFocusError:
        is_window = bool(hwnd and user32.IsWindow(hwnd))
        foreground = int(user32.GetForegroundWindow() or 0)
        _, foreground_pid = window_pid(foreground) if foreground else (0, 0)
        iconic = bool(is_window and user32.IsIconic(hwnd))
        return WindowFocusError(
            f"{reason}; refusing to start episode; trackmania_hwnd=0x{hwnd:08X}; "
            f"expected_pid={expected_process_id}; is_window={is_window}; "
            f"foreground_hwnd=0x{foreground:08X}; foreground_pid={foreground_pid}; "
            f"foreground_process={process_name(foreground_pid)}; iconic={iconic}; "
            f"timeout={timeout_seconds:g}s; attempts={attempts}; "
            f"set_foreground_succeeded={set_foreground_ever_succeeded}; "
            f"attach_thread_input_attempted={attach_attempted}; last_error={last_error}"
        )

    def validate_target() -> int:
        if not hwnd or not user32.IsWindow(hwnd):
            raise fail("validated Trackmania HWND is no longer valid")
        thread_id, actual_pid = window_pid(hwnd)
        if not thread_id or actual_pid != expected_process_id:
            raise fail("Trackmania HWND ownership changed")
        return thread_id

    validate_target()
    if user32.GetForegroundWindow() == hwnd:
        return True

    deadline = clock() + timeout_seconds
    while clock() < deadline:
        validate_target()
        if user32.GetForegroundWindow() == hwnd:
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)

        attempts += 1
        set_result = bool(user32.SetForegroundWindow(hwnd))
        set_foreground_ever_succeeded = set_foreground_ever_succeeded or set_result
        if user32.GetForegroundWindow() == hwnd:
            return False

        foreground = user32.GetForegroundWindow()
        foreground_thread = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        current_thread = kernel32.GetCurrentThreadId()
        attached = False
        try:
            if foreground_thread and foreground_thread != current_thread:
                attach_attempted = True
                attached = bool(user32.AttachThreadInput(current_thread, foreground_thread, True))
            if attached or foreground_thread == current_thread:
                user32.BringWindowToTop(hwnd)
                user32.SetActiveWindow(hwnd)
                result = bool(user32.SetForegroundWindow(hwnd))
                set_foreground_ever_succeeded = set_foreground_ever_succeeded or result
        finally:
            if attached:
                user32.AttachThreadInput(current_thread, foreground_thread, False)
        if user32.GetForegroundWindow() == hwnd:
            return False
        if hasattr(kernel32, "GetLastError"):
            last_error = int(kernel32.GetLastError())
        sleep(min(retry_interval_seconds, max(0.0, deadline - clock())))

    raise fail("Failed to activate Trackmania")
