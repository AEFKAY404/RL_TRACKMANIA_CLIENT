"""Reconnect-capable background client for the local Openplanet TCP server."""

from __future__ import annotations

import socket
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from protocol import recv_exact
from telemetry.telemetry_protocol import TELEMETRY_SIZE, Telemetry, decode_telemetry


@dataclass(frozen=True)
class TelemetrySnapshot:
    telemetry: Telemetry
    received_ns: int


class TelemetryReceiver:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 9000,
        reconnect_delay: float = 1.0,
        socket_timeout: float = 1.0,
        debug: bool = False,
        status_callback: Callable[[str], None] | None = print,
    ) -> None:
        self.host = host
        self.port = port
        self.reconnect_delay = reconnect_delay
        self.socket_timeout = socket_timeout
        self.debug = debug
        self.status_callback = status_callback
        self._lock = threading.Lock()
        self._snapshot: TelemetrySnapshot | None = None
        self._timestamps: deque[int] = deque(maxlen=101)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._socket: socket.socket | None = None
        self._connected = False
        self._last_vehicle_state: bool | None = None

    def _status(self, message: str) -> None:
        if self.status_callback is not None:
            self.status_callback(message)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="openplanet-telemetry", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        sock = self._socket
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
        if self._thread is not None:
            self._thread.join(timeout=self.socket_timeout + 1.0)

    def __enter__(self) -> "TelemetryReceiver":
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def rate_hz(self) -> float:
        with self._lock:
            if len(self._timestamps) < 2:
                return 0.0
            elapsed = (self._timestamps[-1] - self._timestamps[0]) / 1e9
            return (len(self._timestamps) - 1) / elapsed if elapsed > 0 else 0.0

    def get_latest(self, max_age: float | None = None) -> Telemetry | None:
        with self._lock:
            snapshot = self._snapshot
        if snapshot is None:
            return None
        if max_age is not None:
            age = (time.perf_counter_ns() - snapshot.received_ns) / 1e9
            if age > max_age:
                return None
        return snapshot.telemetry

    def wait_for_latest(self, timeout: float, max_age: float) -> Telemetry | None:
        deadline = time.monotonic() + timeout
        while not self._stop.is_set():
            telemetry = self.get_latest(max_age=max_age)
            if telemetry is not None:
                return telemetry
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self._stop.wait(min(0.02, remaining))
        return None

    def _set_connected(self, connected: bool) -> None:
        with self._lock:
            changed = self._connected != connected
            self._connected = connected
        if changed:
            self._status(
                "Openplanet telemetry connected"
                if connected
                else "Telemetry disconnected; reconnecting"
            )

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                sock = socket.create_connection(
                    (self.host, self.port), timeout=self.socket_timeout
                )
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.settimeout(self.socket_timeout)
                self._socket = sock
                self._set_connected(True)
                self._receive_loop(sock)
            except (OSError, ConnectionError, ValueError) as exc:
                if self.debug and not self._stop.is_set():
                    self._status(f"Telemetry connection error: {exc}")
            finally:
                self._set_connected(False)
                sock = self._socket
                self._socket = None
                if sock is not None:
                    sock.close()
            self._stop.wait(self.reconnect_delay)

    def _receive_loop(self, sock: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                packet = recv_exact(sock, TELEMETRY_SIZE)
            except socket.timeout:
                continue
            telemetry = decode_telemetry(packet)
            received_ns = time.perf_counter_ns()
            with self._lock:
                self._snapshot = TelemetrySnapshot(telemetry, received_ns)
                self._timestamps.append(received_ns)
            if telemetry.is_running != self._last_vehicle_state:
                self._status(
                    "Trackmania vehicle detected"
                    if telemetry.is_running
                    else "Trackmania vehicle unavailable"
                )
                self._last_vehicle_state = telemetry.is_running
