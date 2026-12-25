"""CAN bus with sender tracking.

Every frame passes through `Bus`. Transmitted frames carry their sender (e.g. "emulator")
and origin (function and DBC revision). Frames received from a real bus have no technical
sender, which is why they are labelled "bus" and not "ecu".
"""
import threading
import time
from collections import deque
from dataclasses import dataclass

# What a connection may do. "listen": send no frame. "read": only UDS services that read. "full": everything, with approvals.
MODES = ("listen", "read", "full")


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
    def __init__(self, adapter, mode="listen"):
        if mode not in MODES:
            raise ValueError(f"Access must be one of {', '.join(MODES)}")
        self.adapter, self.mode = adapter, mode
        self.session = None
        self.recent = deque(maxlen=400)
        self.history, self.number, self.epoch = deque(maxlen=20000), 0, 0  # numbered, for the evaluation of the live bus
        self.stats = {}
        self._listeners = []
        self._lock = threading.Lock()
        adapter.start(self._received)

    def listen(self, callback):
        self._listeners.append(callback)
        return lambda: self._listeners.remove(callback)

    def send(self, sender, can_id, data, *, ext=False, origin=""):
        if self.mode == "listen" or self.mode == "read" and sender != "diagnostics":
            raise PermissionError(f"This connection is set to \"{self.mode}\", so {sender} may not send")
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
            self.number += 1
            self.history.append((self.number, frame))
            entry = self.stats.setdefault((frame.can_id, frame.ext, frame.sender), {"count": 0, "last": 0, "period_ms": None})
            if entry["count"]:
                gap = (frame.t - entry["last"]) * 1000
                entry["period_ms"] = gap if entry["period_ms"] is None else entry["period_ms"] * 0.9 + gap * 0.1
            entry.update(count=entry["count"] + 1, last=frame.t, frame=frame)
        if self.session:
            self.session.frame(frame.t, frame.dir, frame.sender, frame.origin, frame.can_id, frame.ext, frame.data)
        for callback in tuple(self._listeners):
            callback(frame)

    def forget(self):
        """Starts counting anew, so that a run only shows its own messages. The logs keep everything."""
        with self._lock:
            self.stats.clear()
            self.recent.clear()
            self.history.clear()
            self.epoch += 1

    def after(self, number):
        """Frames after `number` and whether some of them are already gone from memory."""
        with self._lock:
            out = []
            for item in reversed(self.history):
                if item[0] <= number:
                    break
                out.append(item)
            return out[::-1], self.number - number > len(out)

    def overview(self):
        with self._lock:
            return [s["frame"].json() | {"count": s["count"], "period_ms": round(s["period_ms"], 1) if s["period_ms"] else None}
                    for _, s in sorted(self.stats.items(), key=lambda kv: kv[0][0])]

    def close(self):
        self.adapter.close()


CANABLE = {(0x16D0, 0x117E), (0xAD50, 0x60C4)}  # USB IDs of CANable and CANable 2 with SLCAN firmware


def usb_id(port):
    from serial.tools import list_ports
    return next(((p.vid, p.pid) for p in list_ports.comports() if p.device == port), None)


class SlcanAdapter:
    """SLCAN adapter via python-can. Listen-only unless told otherwise.

    CANable firmware does not know the listen command "L" of python-can, the channel would stay closed. It uses M1 (silent)
    and M0 (normal) before O. The published firmware of the first CANable accepts M1 but still opens in normal mode: it then
    acknowledges the frames of others, although nothing is sent. `silent` is therefore only a request on those adapters.
    """

    simulated = False

    def __init__(self, port, bitrate=500_000, listen_only=True):
        import can
        from can.interfaces.slcan import slcanBus
        canable = usb_id(port) in CANABLE

        class Channel(slcanBus):
            def open(self):
                if not canable:
                    return super().open()
                self._write("M1" if listen_only else "M0")
                self._write("O")
        self.error = None
        self.note = "CANable firmware may acknowledge frames of others even when only listening" if canable and listen_only else None
        self.name = f"{'CANable' if canable else 'SLCAN'} on {port}, {bitrate // 1000} kbit/s"
        self.listen_only = listen_only
        self._can = can
        self._sending = threading.Lock()
        self._bus = Channel(channel=port, bitrate=bitrate, listen_only=listen_only, sleep_after_open=0.5)
        self._run = True

    def start(self, receive):
        def loop():
            while self._run:
                try:
                    msg = self._bus.recv(0.1)
                except Exception as exc:  # adapter unplugged
                    self.error = f"Adapter lost: {exc}"
                    return
                if msg and not msg.is_error_frame and not msg.is_remote_frame:
                    receive(msg.arbitration_id, msg.is_extended_id, bytes(msg.data))
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def send(self, frame):
        if self.listen_only:
            raise PermissionError("The adapter is in listen-only mode")
        message = self._can.Message(arbitration_id=frame.can_id, is_extended_id=frame.ext, data=frame.data)
        with self._sending:  # pyserial shares one overlapped write on Windows: emulator and diagnostics at once blocked each other for up to 0.3 s
            self._bus.send(message)

    def close(self):
        self._run = False
        self._thread.join(1)
        try:
            self._bus.shutdown()
        except Exception as exc:
            self.error = self.error or f"Adapter lost: {exc}"


def serial_ports():
    from serial.tools import list_ports
    return [{"port": p.device, "can": (p.vid, p.pid) in CANABLE, "text": "CANable" if (p.vid, p.pid) in CANABLE else p.description} for p in list_ports.comports()]
