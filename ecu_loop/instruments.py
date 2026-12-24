"""Instruments that measure next to the CAN bus. The first one is the microphone of the computer.

The browser records and measures. This side keeps the recording next to the log of the run, on the same clock,
and evaluates it: when was there sound, how loud, which tone, and which signals it follows.
"""
import bisect
import cmath
import math
import statistics
import struct
import threading
import wave

LEVEL, TONE = "Sound level", "Main tone"  # names of the samples in the log
MARGIN = 10.0  # dB above the background that count as sound
MAX_AUDIO = 30 * 60  # seconds of audio per run. Values are kept beyond that.


class Ear:
    """Tells while recording when a sound starts and stops. Two loud values start it, half a second of silence ends it."""

    def __init__(self, background):
        self.background, self.first, self.on, self.count, self.since = background, [], False, 0, None
        self.now = None

    def hear(self, t, level, tone):
        """Returns (time, on) when that changed, otherwise None."""
        if self.background is None:  # no silence was measured before the run: the quietest of the first second has to do
            self.first.append(level)
            if len(self.first) < 10:
                return None
            self.background = min(self.first)
        above = level - self.background
        self.count = self.count + 1 if (above >= MARGIN) != self.on else 0
        if self.count == 1:
            self.since = t
        self.now = {"t": t, "level_db": round(level, 1), "above_background_db": round(above, 1), "tone_hz": round(tone) if tone else None, "sound": self.on}
        if self.count < (5 if self.on else 2):
            return None
        self.on, self.count = not self.on, 0
        self.now["sound"] = self.on
        return self.since, self.on


class Microphone:
    def __init__(self):
        self._lock = threading.Lock()
        self._session = self._wav = self._recorder = self._ear = self._changed = None
        self._status = {"state": "off", "device": None, "text": None}

    def report(self, state, device=None, text=None):
        """What the browser says about its microphone, so that agents know whether a run will have sound."""
        self._status = {"state": state, "device": device, "text": text}

    @property
    def status(self):
        """`now` only exists while a run is recorded: level, distance to the background, main tone and whether that is a sound."""
        ear = self._ear
        return self._status | {"now": ear.now if ear else None}

    def start(self, session, recorder, rate, device, background, before_run, changed=None):
        """`changed(time, on, now)` is called when a sound starts or stops."""
        if not 8000 <= rate <= 192000:
            raise ValueError("Sample rate out of range")
        with self._lock:
            if self._session is session:
                if self._recorder == recorder:
                    return
                raise ValueError("Another window already records this run")
            self._finish()
            session.event("microphone", "sound_recording", rate=rate, device=device, background_db=background, background_before_run=before_run)
            wav = wave.open(str(session.path.with_suffix(".wav")), "wb")
            wav.setnchannels(1), wav.setsampwidth(2), wav.setframerate(rate)
            self._session, self._wav, self._recorder, self._first = session, wav, recorder, None
            self._ear, self._changed = Ear(background), changed

    def add(self, recorder, values, pcm):
        """`values`: [time, level in dBFS, main tone in Hz or None]. Returns False once the run is over."""
        with self._lock:
            if self._recorder != recorder or not self._session:
                return False
            if len(pcm) % 2 or any(len(v) != 3 or not all(x is None or math.isfinite(x) for x in v) or None in v[:2] for v in values):
                raise ValueError("Malformed recording")
            if self._first is None and values:
                self._first = values[0][0]
                self._session.event("microphone", "sound_start", t=self._first)
            for t, level, tone in values:
                self._session.sample("microphone", LEVEL, level, t)
                if tone:
                    self._session.sample("microphone", TONE, tone, t)
                change = self._ear.hear(t, level, tone)
                if change and self._changed:
                    self._changed(*change, self._ear.now)
            if self._wav.tell() < MAX_AUDIO * self._wav.getframerate():
                self._wav.writeframes(pcm)
            return True

    def finish(self):
        with self._lock:
            self._finish()

    def _finish(self):
        if self._wav:
            self._wav.close()
        self._session = self._wav = self._recorder = self._ear = self._changed = None


def intervals(points, threshold, gap=0.35, shortest=0.15):
    """Stretches of time in which the level is above the threshold. Short dips do not split them."""
    out = []
    for t, level in points:
        if level >= threshold:
            if out and t - out[-1][1] <= gap:
                out[-1][1] = t
            else:
                out.append([t, t])
    return [x for x in out if x[1] - x[0] >= shortest]


def _ranks(values):
    order, out, i = sorted(range(len(values)), key=values.__getitem__), [0.0] * len(values), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2
        i = j + 1
    return out


def rank_correlation(x, y):
    """-1 to 1: does y rise or fall together with x? None if one of them does not change."""
    if len(x) < 20 or min(x) == max(x) or min(y) == max(y):
        return None
    return round(statistics.correlation(_ranks(x), _ranks(y)), 2)


def evaluate(series, recordings, started=None):
    """`series`: {(source, name): [(t, value)]}, `recordings`: details of the events sound_recording."""
    level, tone = series.get(("microphone", LEVEL), []), series.get(("microphone", TONE), [])
    if not level:
        return None
    note = recordings[-1] if recordings else {}
    background, before = note.get("background_db"), bool(note.get("background_before_run"))
    if background is None:  # nothing measured before the run: the quietest tenth has to do
        background, before = sorted(v for _, v in level)[len(level) // 10], False
    t0 = started or level[0][0]
    # Only signals that change can explain a change of the sound.
    sent = {n: p for (source, n), p in series.items() if source == "sent" and not n.endswith(("_BZ", "_CRC")) and len({v for _, v in p}) > 1}
    times = {n: [t for t, _ in p] for n, p in sent.items()}

    def at(name, t):
        i = bisect.bisect_right(times[name], t)
        return sent[name][i - 1][1] if i else None
    parts = []
    for a, b in intervals(level, background + MARGIN):
        tones = [v for t, v in tone if a <= t <= b]
        parts.append({"start_s": round(a - t0, 1), "duration_s": round(b - a + 0.1, 1),
                      "loudest_above_background_db": round(max(v for t, v in level if a <= t <= b) - background, 1),
                      "tone_hz": round(statistics.median(tones)) if tones else None, "tone_min_hz": round(min(tones)) if tones else None,
                      "tone_max_hz": round(max(tones)) if tones else None,
                      "signals_at_start": {n: at(n, a) for n in sent if at(n, a) is not None}})
    follows = []
    for name in sent if parts else ():
        row = {"signal": name}
        for key, points in (("level", level), ("tone", tone)):
            pairs = [(at(name, t), v) for t, v in points if at(name, t) is not None]
            row[key] = rank_correlation([x for x, _ in pairs], [y for _, y in pairs])
        if max(abs(row["level"] or 0), abs(row["tone"] or 0)) >= 0.6:
            follows.append(row)
    follows.sort(key=lambda r: -max(abs(r["level"] or 0), abs(r["tone"] or 0)))
    return {"device": note.get("device"), "seconds": round(level[-1][0] - level[0][0] + 0.1, 1), "recording_starts_s": round(level[0][0] - t0, 1),
            "background_db": round(background, 1), "background_before_run": before, "threshold_db": round(background + MARGIN, 1),
            "heard": bool(parts), "intervals": parts[:200], "follows": follows[:20],
            "note": "Levels are relative to full scale of the microphone, not calibrated sound pressure. follows: rank correlation from -1 to 1, a hint and not a proof."}


def fft(x):
    n = len(x)
    if n == 1:
        return x
    even, odd = fft(x[::2]), fft(x[1::2])
    turned = [cmath.exp(-2j * math.pi * k / n) * odd[k] for k in range(n // 2)]
    return [e + o for e, o in zip(even, turned)] + [e - o for e, o in zip(even, turned)]


def spectrum(path, at, count=8, size=8192):
    """The strongest tones of the recording `at` seconds after its start."""
    with wave.open(str(path), "rb") as wav:
        rate, start = wav.getframerate(), int(at * wav.getframerate())
        if not 0 <= start <= wav.getnframes() - size:
            raise ValueError(f"The recording lasts {wav.getnframes() / rate:.1f} s")
        wav.setpos(start)
        data = struct.unpack(f"<{size}h", wav.readframes(size))
    mean = sum(data) / size
    bins = fft([(v - mean) / 32768 * (0.5 - 0.5 * math.cos(2 * math.pi * i / size)) for i, v in enumerate(data)])[:size // 2]
    db = [20 * math.log10(max(abs(b) * 4 / size, 1e-9)) for b in bins]
    low = max(2, int(50 * size / rate))
    peaks = sorted((i for i in range(low, size // 2 - 1) if db[i] > db[i - 1] and db[i] >= db[i + 1]), key=lambda i: -db[i])[:max(1, min(count, 30))]
    tones = []
    for i in peaks:
        a, b, c = db[i - 1:i + 2]
        shift = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c else 0.0
        tones.append({"hz": round((i + shift) * rate / size, 1), "db": round(b, 1)})
    return {"at_s": at, "window_s": round(size / rate, 3), "tones": tones}
