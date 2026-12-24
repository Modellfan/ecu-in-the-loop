"""CAN bus with sender tracking.

Every frame passes through `Bus`. Transmitted frames carry their sender (e.g. "emulator")
and origin (function and DBC revision). Frames received from a real bus have no technical
sender, which is why they are labelled "bus" and not "ecu".
"""
import threading
import time
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Frame:
    t: float
    dir: str
    sender: str
    origin: str
    can_id: int
    ext: bool
    data: bytes

    def json(self):
        return {"t": self.t, "dir": self.dir, "sender": self.sender, "origin": self.origin,
                "id": self.can_id, "ext": self.ext, "data": self.data.hex(" ").upper()}


class Bus:
    def __init__(self, adapter):
        self.adapter = adapter
        self.session = None
        self.recent = deque(maxlen=400)
        self.stats = {}
        self.tx_enabled = adapter.simulated
        self._listeners = []
        self._lock = threading.Lock()
        adapter.start(self._received)

    def listen(self, callback):
        self._listeners.append(callback)
        return lambda: self._listeners.remove(callback)

    def send(self, sender, can_id, data, *, ext=False, origin=""):
        if not self.tx_enabled:
            raise PermissionError("Transmitting on the real bus is not enabled")
        if len(data) > 8 or not 0 <= can_id < (1 << 29 if ext else 1 << 11):
            raise ValueError("Invalid CAN frame")
        frame = Frame(time.time(), "tx", sender, origin, can_id, ext, bytes(data))
        self._publish(frame)
        self.adapter.send(frame)

    def _received(self, can_id, ext, data, sender="bus"):
        self._publish(Frame(time.time(), "rx", sender, "", can_id, ext, bytes(data)))

    def _publish(self, frame):
        with self._lock:
            self.recent.append(frame)
            entry = self.stats.setdefault((frame.can_id, frame.ext, frame.sender), {"count": 0, "last": 0, "period_ms": None})
            if entry["count"]:
                gap = (frame.t - entry["last"]) * 1000
                entry["period_ms"] = gap if entry["period_ms"] is None else entry["period_ms"] * 0.9 + gap * 0.1
            entry.update(count=entry["count"] + 1, last=frame.t, frame=frame)
        if self.session:
            self.session.frame(frame.t, frame.dir, frame.sender, frame.origin, frame.can_id, frame.ext, frame.data)
        for callback in tuple(self._listeners):
            callback(frame)

    def overview(self):
        with self._lock:
            return [s["frame"].json() | {"count": s["count"], "period_ms": round(s["period_ms"], 1) if s["period_ms"] else None}
                    for _, s in sorted(self.stats.items(), key=lambda kv: kv[0][0])]

    def close(self):
        self.adapter.close()


class SlcanAdapter:
    """CANable with SLCAN firmware via python-can. Listen-only unless told otherwise."""

    simulated = False

    def __init__(self, port, bitrate=500_000, listen_only=True):
        import can
        self.name = f"CANable on {port}, {bitrate // 1000} kbit/s"
        self.listen_only = listen_only
        self._can = can
        self._bus = can.Bus(interface="slcan", channel=port, bitrate=bitrate, listen_only=listen_only)
        self._run = True

    def start(self, receive):
        def loop():
            while self._run:
                msg = self._bus.recv(0.1)
                if msg and not msg.is_error_frame and not msg.is_remote_frame:
                    receive(msg.arbitration_id, msg.is_extended_id, bytes(msg.data))
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def send(self, frame):
        if self.listen_only:
            raise PermissionError("The adapter is in listen-only mode")
        self._bus.send(self._can.Message(arbitration_id=frame.can_id, is_extended_id=frame.ext, data=frame.data))

    def close(self):
        self._run = False
        self._thread.join(1)
        self._bus.shutdown()


def serial_ports():
    from serial.tools import list_ports
    return [{"port": p.device, "text": p.description} for p in list_ports.comports()]
