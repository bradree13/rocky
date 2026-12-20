"""ADB `getevent` touchscreen calibrator and touch-coordinate -> UiNode correlator."""

from __future__ import annotations

import queue
import re
import subprocess
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass

from rocky_core.device import UiNode
from rocky_core.pool import find_adb_binary
from rocky_core.viewport import app_nodes

DEV_HEADER_RE = re.compile(r"^add device \d+:\s+(/dev/input/event\d+)")
ABS_X_RE = re.compile(r"(?:0035|ABS_MT_POSITION_X)\s*:\s*.*min\s+(-?\d+),\s*max\s+(\d+)")
ABS_Y_RE = re.compile(r"(?:0036|ABS_MT_POSITION_Y)\s*:\s*.*min\s+(-?\d+),\s*max\s+(\d+)")
EVENT_LINE_RE = re.compile(
    r"EV_(?:ABS|KEY)\s+(ABS_MT_POSITION_X|ABS_MT_POSITION_Y|ABS_MT_TRACKING_ID|BTN_TOUCH)\s+([0-9a-fA-F]+|UP|DOWN)"
)


@dataclass(frozen=True)
class TouchCalibration:
    event_device: str
    min_x: int
    max_x: int
    min_y: int
    max_y: int
    screen_width: int
    screen_height: int
    swap_axes: bool = False

    def raw_to_screen(self, raw_x: int, raw_y: int) -> tuple[int, int]:
        span_x = max(1, self.max_x - self.min_x)
        span_y = max(1, self.max_y - self.min_y)
        nx = (raw_x - self.min_x) / span_x
        ny = (raw_y - self.min_y) / span_y
        if self.swap_axes:
            # Handle landscape digitizer hardware mounted on a portrait tablet (e.g., B-Tab gslX680)
            px = int(ny * self.screen_width)
            py = int((1.0 - nx) * self.screen_height)
        else:
            px = int(nx * self.screen_width)
            py = int(ny * self.screen_height)
        return (
            max(0, min(self.screen_width, px)),
            max(0, min(self.screen_height, py)),
        )


@dataclass(frozen=True)
class TouchEvent:
    x: int
    y: int
    timestamp: float


def parse_getevent_calibration(
    getevent_p_output: str,
    *,
    screen_width: int,
    screen_height: int,
) -> TouchCalibration | None:
    """Parse `adb shell getevent -p` output to find the primary multi-touch input device."""
    current_dev: str | None = None
    cur_x: tuple[int, int] | None = None
    cur_y: tuple[int, int] | None = None

    def _finalize() -> TouchCalibration | None:
        if current_dev and cur_x and cur_y and cur_x[1] > 0 and cur_y[1] > 0:
            return TouchCalibration(
                event_device=current_dev,
                min_x=cur_x[0],
                max_x=cur_x[1],
                min_y=cur_y[0],
                max_y=cur_y[1],
                screen_width=screen_width,
                screen_height=screen_height,
                swap_axes=((cur_x[1] - cur_x[0]) > (cur_y[1] - cur_y[0])) != (screen_width > screen_height),
            )
        return None

    for line in getevent_p_output.splitlines():
        m_dev = DEV_HEADER_RE.match(line.strip())
        if m_dev:
            found = _finalize()
            if found is not None:
                return found
            current_dev = m_dev.group(1)
            cur_x = None
            cur_y = None
            continue
        mx = ABS_X_RE.search(line)
        if mx:
            cur_x = (int(mx.group(1)), int(mx.group(2)))
        my = ABS_Y_RE.search(line)
        if my:
            cur_y = (int(my.group(1)), int(my.group(2)))

    return _finalize()


def correlate_touch_to_node(
    x: int,
    y: int,
    nodes: Sequence[UiNode],
    *,
    package_name: str | None = None,
    edge_tolerance: int = 12,
    nearest_fallback_px: int = 48,
) -> UiNode | None:
    """Find the tightest clickable non-system UiNode matching a calibrated touch point (x, y)."""
    pool = app_nodes(nodes, package_name)
    candidates = [n for n in pool if (n.clickable or "EditText" in n.class_name) and n.enabled]
    if not candidates:
        candidates = [n for n in pool if n.enabled and n.width > 0 and n.height > 0]

    enclosing: list[UiNode] = []
    for n in candidates:
        x1, y1, x2, y2 = n.bounds
        if (x1 - edge_tolerance) <= x <= (x2 + edge_tolerance) and (y1 - edge_tolerance) <= y <= (
            y2 + edge_tolerance
        ):
            enclosing.append(n)

    if enclosing:
        # Prefer smallest enclosing clickable element (avoids matching the full-screen root ViewGroup)
        return min(enclosing, key=lambda n: max(1, n.width * n.height))

    # Fallback: closest center within tolerance
    best: UiNode | None = None
    best_dist_sq = nearest_fallback_px * nearest_fallback_px
    for n in candidates:
        cx, cy = n.center
        dist_sq = (cx - x) ** 2 + (cy - y) ** 2
        if dist_sq <= best_dist_sq:
            best = n
            best_dist_sq = dist_sq
    return best


class TouchStream:
    """Non-blocking background reader for calibrated touch-up events via `adb shell getevent -l`."""

    def __init__(self, serial: str, calibration: TouchCalibration) -> None:
        self.serial = serial
        self.calibration = calibration
        self._queue: queue.Queue[TouchEvent] = queue.Queue()
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        adb = find_adb_binary()
        self._stop.clear()
        self._proc = subprocess.Popen(
            [adb, "-s", self.serial, "shell", "getevent", "-l", self.calibration.event_device],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        self._thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._thread.start()

    def _reader_loop(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        last_x: int | None = None
        last_y: int | None = None
        for line in self._proc.stdout:
            if self._stop.is_set():
                break
            m = EVENT_LINE_RE.search(line)
            if not m:
                continue
            code, val = m.group(1), m.group(2)
            if code == "ABS_MT_POSITION_X":
                last_x = int(val, 16)
            elif code == "ABS_MT_POSITION_Y":
                last_y = int(val, 16)
            elif (code == "BTN_TOUCH" and val == "UP") or (
                code == "ABS_MT_TRACKING_ID" and val.lower() == "ffffffff"
            ):
                if last_x is not None and last_y is not None:
                    px, py = self.calibration.raw_to_screen(last_x, last_y)
                    self._queue.put(TouchEvent(x=px, y=py, timestamp=time.monotonic()))
                    last_x, last_y = None, None

    def drain(self) -> list[TouchEvent]:
        events: list[TouchEvent] = []
        while True:
            try:
                events.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return events

    def stop(self) -> None:
        self._stop.set()
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
