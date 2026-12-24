"""Questions of a run to the human: something to do by hand, a value to read off. The run waits for the answer."""
import itertools
import math
import threading


class Prompts:
    """Open and answered questions. `changed(open)` is told whether at least one question is open."""

    def __init__(self, changed, log):
        self._changed, self._log = changed, log
        self._lock, self._numbers = threading.RLock(), itertools.count(1)
        self._open, self.answers = [], []

    @property
    def current(self):
        with self._lock:
            return {k: v for k, v in self._open[0].items() if k != "event"} if self._open else None

    def ask(self, actor, t, text, *, confirm=False, unit=None, choices=None):
        text = str(text).strip()
        if not 0 < len(text) <= 500:
            raise ValueError("A question needs a text of at most 500 characters")
        if choices is not None and (isinstance(choices, str) or not choices):
            raise ValueError("choices must be a list with at least one entry")
        kind = "confirm" if confirm else "choice" if choices else "number" if unit is not None else "text"
        with self._lock:
            question = {"id": next(self._numbers), "t": round(t, 1), "actor": actor, "text": text, "kind": kind, "unit": unit,
                        "choices": [str(c) for c in choices] if choices else None, "event": threading.Event()}
            self._open.append(question)
            self._changed(True)
        self._log(actor, "question", number=question["id"], text=text, answer_as=kind, unit=unit, choices=question["choices"])
        return question

    def answer(self, number, value):
        """`value` None means skipped, for a confirmation False means not done."""
        with self._lock:
            question = next((q for q in self._open if q["id"] == number), None)
            if not question:
                raise ValueError("This question is no longer open")
            value = self._check(question, value)
            self._open.remove(question)
            entry = {"id": number, "t": question["t"], "actor": question["actor"], "text": question["text"], "kind": question["kind"], "unit": question["unit"], "answer": value}
            self.answers = [*self.answers, entry]
            question["answer"] = value
            if not self._open:
                self._changed(False)
        self._log("human", "answer", **{k: v for k, v in entry.items() if k != "actor"})
        question["event"].set()
        return entry

    @staticmethod
    def _check(question, value):
        kind = question["kind"]
        if kind == "confirm":
            if not isinstance(value, bool):
                raise ValueError("Answer with done or not done")
        elif value is None:
            pass
        elif kind == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("Enter a number")
        elif kind == "choice":
            if value not in question["choices"]:
                raise ValueError("Choose one of the given answers")
        elif not isinstance(value, str) or not value.strip() or len(value) > 2000:
            raise ValueError("Enter a text")
        return value

    def close(self):
        """The run is over, nobody waits any more."""
        with self._lock:
            self._open = []
