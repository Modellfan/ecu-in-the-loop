"""Virtual ECU for practising without hardware.

Its behaviour is a model from the "simulation" section of the profile. Results only show
that the tool works and say nothing about a real device.
"""
import queue
import threading
import time

import cantools
import isotp

from .profile import number


class SimAdapter:
    simulated = True
    error = note = None

    def __init__(self, profile):
        self.name = "Virtual ECU"
        self.profile = profile
        self.model = profile.data.get("simulation", {})
        truth = profile.folder / self.model.get("dbc", "")
        self.db = cantools.database.load_file(truth) if truth.is_file() else None
        self.values, self.seen, self.dtcs = {}, {}, {}
        self.stored = {}
        self.t0 = time.time()
        self._incoming = queue.Queue()

    def start(self, receive):
        t = self.profile.data["transport"]
        self._receive, self.rx, self.ext = receive, int(t["request_id"], 16), t["extended"]
        mode = isotp.AddressingMode.Normal_29bits if self.ext else isotp.AddressingMode.Normal_11bits
        self.layer = isotp.TransportLayer(self._read, lambda m: receive(m.arbitration_id, self.ext, bytes(m.data), "ecu (simulated)"),
                                          isotp.Address(mode, txid=int(t["response_id"], 16), rxid=self.rx),
                                          params={"tx_padding": 0xAA}, read_timeout=0.02)
        self.layer.start()
        self._run = True
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _read(self, timeout):
        try:
            f = self._incoming.get(timeout=timeout)
        except queue.Empty:
            return None
        return isotp.CanMessage(arbitration_id=f.can_id, data=f.data, dlc=len(f.data), extended_id=f.ext)

    def send(self, frame):
        if frame.can_id == self.rx and frame.ext == self.ext:
            self._incoming.put(frame)
        elif self.db:
            try:
                m = self.db.get_message_by_frame_id(frame.can_id)
                for name, value in m.decode(frame.data, decode_choices=False).items():
                    self.values[f"{m.name}.{name}"] = value
                self.seen[m.name] = time.time()
            except (KeyError, ValueError, cantools.database.DecodeError):
                pass

    def _serve(self):
        while self._run:
            request = self.layer.recv(block=True, timeout=0.05)
            self._monitor()
            if request:
                self.layer.send(self._answer(bytes(request)))

    def _monitor(self):
        now = time.time()
        for rule in self.model.get("timeouts", []):
            code = number(rule["dtc"])
            if (now - self.seen.get(rule["message"], self.t0)) * 1000 > rule["ms"]:
                self.dtcs[code] = 0x09
            elif code in self.dtcs:
                self.dtcs[code] = 0x08

    def _answer(self, request):
        sid = request[0]
        no = lambda nrc: bytes((0x7F, sid, nrc))
        if sid == 0x22 and len(request) == 3:
            did = int.from_bytes(request[1:], "big")
            value = self._value(did)
            return bytes((0x62,)) + request[1:] + value if value is not None else no(0x31)
        if sid == 0x19 and len(request) == 3 and request[1] == 0x02:
            return b"\x59\x02\xff" + b"".join(c.to_bytes(3, "big") + bytes((s,)) for c, s in sorted(self.dtcs.items()) if s & request[2])
        if sid == 0x14 and len(request) == 4:
            self.dtcs.clear()
            return b"\x54"
        if sid == 0x10 and len(request) == 2 and request[1] in (1, 3):
            return bytes((0x50, request[1], 0, 50, 1, 0xF4))
        if sid == 0x3E:
            return b"\x7e\x00"
        if sid == 0x2E and len(request) > 3:
            did = int.from_bytes(request[1:3], "big")
            d = self.profile.did(did)
            if not d or not d.get("writable"):
                return no(0x31)
            self.stored[did] = request[3:]
            return b"\x6e" + request[1:3]
        if sid == 0x31 and len(request) >= 4:
            known = any(number(r["id"]) == int.from_bytes(request[2:4], "big") for r in self.profile.items("routines"))
            return b"\x71" + request[1:4] + b"\x00" if known else no(0x31)
        return no(0x11)

    def _value(self, did):
        definition = self.profile.did(did)
        if did in self.stored:
            return self.stored[did]
        if not definition:
            return None
        source = self.model.get("dids", {}).get(f"0x{did:04X}")
        if isinstance(source, dict) and "hex" in source:
            return bytes.fromhex(source["hex"])
        fields = definition.get("fields") or []
        size = max((f.get("byte", 0) + ((f.get("length") or 0) + f.get("bit", 0) + 7) // 8 for f in fields), default=0)
        out = bytearray(size)
        for f in fields:
            if source and f["name"] in source and f.get("kind", "uint") in ("uint", "int"):
                raw = round((self.values.get(source[f["name"]], 0) - f.get("offset", 0)) / f.get("factor", 1))
                bits, shift = f["length"], f.get("bit", 0)
                low, high = (-(1 << bits - 1), (1 << bits - 1) - 1) if f.get("kind") == "int" else (0, (1 << bits) - 1)
                raw = min(max(raw, low), high) & ((1 << bits) - 1)
                width = (bits + shift + 7) // 8
                a, order = f.get("byte", 0), f.get("order", "big")
                merged = int.from_bytes(out[a:a + width], order) | raw << shift
                out[a:a + width] = merged.to_bytes(width, order)
        return bytes(out)

    def close(self):
        self._run = False
        self._thread.join(1)
        self.layer.stop()
