"""UDS over ISO-TP with protection levels and approval.

Level "read"    is open to everyone.
Level "write"   needs approval by the human in the user interface (includes security access).
Level "blocked" is never sent (programming, flashing).
"""
import itertools
import queue
import threading
import time

import isotp

from .profile import decode

NRC = {0x10: "General reject", 0x11: "Service not supported", 0x12: "Sub-function not supported",
       0x13: "Incorrect length", 0x14: "Response too long", 0x21: "Busy, repeat request", 0x22: "Conditions not correct",
       0x24: "Request sequence error", 0x31: "Request out of range", 0x33: "Security access denied",
       0x72: "General programming failure", 0x78: "Response pending", 0x7E: "Sub-function not supported in active session",
       0x7F: "Service not supported in active session"}


BLOCKED_ROUTINES = {0xFF00, 0xFF01, 0x0202, 0x0203}  # erase memory and other steps of flash programming


READ_ONLY = (0x22, 0x19, 0x3E)


def level(payload):
    if payload[0] == 0x31 and int.from_bytes(payload[2:4], "big") in BLOCKED_ROUTINES:
        return "blocked"
    sid, sub = payload[0], payload[1] & 0x7F if len(payload) > 1 else None
    if sid in READ_ONLY or (sid == 0x10 and sub in (0x01, 0x03)):
        return "read"
    if sid == 0x10 and sub in (0x40, 0x4F):
        # VW EndOfLine (0x40) and Development (0x4F) diagnostic sessions: this ECU's coding (0x2E to
        # 0x0600) is allowed in EndOfLine/Development per the ODX state model, so a coding run may need
        # to enter one of them. Gated like a write (declared in WRITES + confirmed by the human).
        # ECU programming session (0x02) stays blocked (falls through to "blocked" below).
        return "write"
    if sid in (0x2E, 0x2F, 0x31, 0x14, 0x11, 0x85, 0x28):
        # write and routine services, plus ControlDTCSetting (0x85) and CommunicationControl (0x28), which VW
        # coding sequences use as preconditions before a 0x2E write; all gated like a write (declared + confirmed).
        return "write"
    if sid == 0x27:
        # SecurityAccess (seed request, odd sub-function, and key send, even sub-function) is gated like a
        # write: it must be declared in the script's WRITES and confirmed by the human when the run starts.
        # The coding script sends a key only once and never retries, which is what guards against a
        # wrong-key lockout; programming/flashing (0x34, 0x36, blocked routines) stays blocked below.
        return "write"
    return "blocked"


class IsoTp:
    """ISO-TP endpoint on our bus, so that every diagnostic frame carries a sender too."""

    def __init__(self, bus, tx, rx, extended, sender="diagnostics"):
        self.rx, self.extended = rx, extended
        self.origin = ""
        self._queue = queue.Queue()
        self._stop = bus.listen(self._frame)
        mode = isotp.AddressingMode.Normal_29bits if extended else isotp.AddressingMode.Normal_11bits
        self.layer = isotp.TransportLayer(
            self._read, lambda m: bus.send(sender, m.arbitration_id, m.data, ext=extended, origin=self.origin),
            isotp.Address(mode, txid=tx, rxid=rx), params={"tx_padding": 0x55, "stmin": 0, "blocksize": 0}, read_timeout=0.02)
        self.layer.start()

    def _frame(self, frame):
        if frame.dir == "rx" and frame.can_id == self.rx and frame.ext == self.extended:
            self._queue.put(frame)

    def _read(self, timeout):
        try:
            f = self._queue.get(timeout=timeout)
        except queue.Empty:
            return None
        return isotp.CanMessage(arbitration_id=f.can_id, data=f.data, dlc=len(f.data), extended_id=f.ext)

    def close(self):
        self.layer.stop()
        self._stop()


class Diagnostics:
    def __init__(self, bus, profile, timeout=1.0):
        t = profile.data["transport"]
        self.bus, self.profile, self.timeout = bus, profile, timeout
        self.tp = IsoTp(bus, int(t["request_id"], 16), int(t["response_id"], 16), t["extended"])
        self.fault_memory = None  # what the ECU last listed on this connection, whoever asked
        self.approvals = {}
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._approval_lock = threading.Lock()

    # Requests -------------------------------------------------------------
    def request(self, actor, payload, *, reason="", human=False):
        payload = bytes(payload)
        if not payload or len(payload) > 4095:
            raise ValueError("Empty or oversized request")
        stage = level(payload)
        if stage == "blocked":
            raise PermissionError(f"Service 0x{payload[0]:02X} is blocked")
        self._check_mode(payload)
        if stage == "write" and not human:
            return self._ask(actor, payload, reason)
        return self._exchange(actor, payload)

    def _check_mode(self, payload):
        if self.bus.mode == "read" and payload[0] not in READ_ONLY:
            raise PermissionError(f"This connection only reads, service 0x{payload[0]:02X} is not sent")

    def _exchange(self, actor, payload):
        self._check_mode(payload)
        with self._lock:
            self.tp.origin = f"UDS {payload[:3].hex().upper()} by {actor}"
            while self.tp.layer.recv() is not None:
                pass
            start = time.time()
            if self.bus.mode == "listen":
                raise PermissionError("This connection only listens")
            self.tp.layer.send(payload)
            response, wait = None, self.timeout
            while (left := start + wait - time.time()) > 0:
                part = self.tp.layer.recv(block=True, timeout=left)
                if part is None:
                    break
                part = bytes(part)
                if len(part) == 3 and part[0] == 0x7F and part[1] == payload[0]:
                    response = part
                    if part[2] == 0x78:
                        response, wait = None, time.time() - start + 5
                        continue
                    break
                if part[0] == payload[0] + 0x40 and self._echo(payload, part):
                    response = part
                    break
            ms = round((time.time() - start) * 1000, 1)
        result = self._interpret(payload, response)
        out = {"t": start, "actor": actor, "request": payload.hex(" ").upper(),
               "response": response.hex(" ").upper() if response else None, "ms": ms, "simulated": self.bus.adapter.simulated, **result}
        if result["result"] == "positive" and payload == b"\x19\x02\xFF":
            keep = ("code", "sae", "text", "effect", "active")
            self.fault_memory = {"t": start, "codes": [{k: d[k] for k in keep} for d in result["dtcs"]], "untested": len(result["untested"])}
        elif result["result"] == "positive" and payload[0] == 0x14:
            self.fault_memory = None  # cleared, so what was read before no longer holds
        if self.bus.session:
            self.bus.session.uds(start, actor, out["request"], out["response"], ms, result)
        return out

    @staticmethod
    def _echo(request, response):
        size = {0x22: 2, 0x2E: 2, 0x2F: 2, 0x31: 3, 0x19: 1, 0x10: 1, 0x11: 1, 0x3E: 1}.get(request[0], 0)
        return response[1:1 + size] == request[1:1 + size]

    def _interpret(self, request, response):
        if response is None:
            return {"result": "timeout", "text": "No response"}
        if response[0] == 0x7F:
            return {"result": "negative", "nrc": response[2], "text": NRC.get(response[2], f"NRC 0x{response[2]:02X}")}
        out = {"result": "positive"}
        if request[0] == 0x22 and len(request) == 3:
            did = int.from_bytes(request[1:3], "big")
            definition = self.profile.did(did)
            out["did"] = f"0x{did:04X}"
            out["name"] = definition["name"] if definition else None
            out["fields"] = decode((definition or {}).get("fields") or [{"name": "Raw value", "kind": "hex"}], response[3:])
        elif request[0] == 0x19 and request[1] in (0x02, 0x0A):
            body = response[3:]
            if len(body) % 4:
                return {"result": "error", "text": "Length of the DTC list does not add up"}
            codes = [self._dtc(int.from_bytes(body[i:i + 3], "big"), body[i + 3]) for i in range(0, len(body), 4)]
            # With mask FF an ECU also lists every code whose test has not run yet (only bits 4 and 6 set). That is no fault.
            out["dtcs"] = [d for d in codes if d["status"] & ~0x50]
            out["untested"] = [d for d in codes if not d["status"] & ~0x50]
        return out

    def _dtc(self, code, status):
        d = self.profile.dtc(code) or {}
        return {"code": f"0x{code:06X}", "sae": d.get("sae"), "text": d.get("text"), "definition": d.get("status", "unknown"),
                "message_id": d.get("message_id"), "condition": d.get("condition"), "effect": d.get("effect"),
                "status": status, "active": bool(status & 0x01), "confirmed": bool(status & 0x08)}

    def read_did(self, actor, did):
        return self.request(actor, b"\x22" + int(did, 16).to_bytes(2, "big"))

    def read_dtcs(self, actor):
        return self.request(actor, bytes((0x19, 0x02, 0xFF)))

    # Approvals ------------------------------------------------------------
    def _ask(self, actor, payload, reason):
        with self._approval_lock:
            number = next(self._ids)
            self.approvals[number] = {"id": number, "actor": actor, "request": payload.hex(" ").upper(), "reason": reason,
                                      "t": time.time(), "state": "pending", "result": None}
        if self.bus.session:
            self.bus.session.event(actor, "approval_requested", id=number, request=payload.hex(" ").upper(), reason=reason)
        return {"result": "approval_required", "approval": self.approvals[number]}

    def decide(self, number, approve, max_age=300):
        with self._approval_lock:
            item = self.approvals[number]
            if item["state"] != "pending":
                raise ValueError("This request has already been decided")
            expired = time.time() - item["t"] > max_age
            item["state"] = "expired" if expired else "approved" if approve else "denied"
        if self.bus.session:
            self.bus.session.event("human", f"approval_{item['state']}", id=number, request=item["request"])
        if item["state"] == "approved":
            item["result"] = self._exchange(item["actor"], bytes.fromhex(item["request"]))
        return item

    def close(self):
        self.tp.close()
