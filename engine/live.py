"""Readable terminal lines (and an optional JSONL feed) for live jury events.

Used by `python -m engine.run --live`. `format_event(event, style)` turns one event into
zero or more lines; `LiveView` filters (all / deliberation only, one run id), prints and
flushes each line immediately, and optionally appends each event as one JSON line to a
separate file (`--live-jsonl`; unstable, not part of RESULTS_SCHEMA.md).

Colour is used only when stdout is a TTY and NO_COLOR is unset.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import textwrap
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from engine.events import (
    JudgeInstruction,
    JuryDrawn,
    JuryEvent,
    MeasurementTaken,
    PhaseStarted,
    RoundEnded,
    RoundStarted,
    RunStopped,
    SpeakerStatement,
)

LIVE_MODES = ("all", "deliberation")
LABEL_WIDTH = 10  # "round 12  ", "arg D2    "
DEFAULT_WIDTH = 120  # when not a terminal
MINUS = "−"

_VERDICT_COLOUR = {"A": "31", "B": "33", "C": "36", "hung": "35"}  # red, yellow, cyan, magenta


@dataclass(frozen=True)
class Style:
    colour: bool = False
    width: int = DEFAULT_WIDTH

    def c(self, text: str, code: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self.colour and code else text

    def verdict(self, v: str) -> str:
        return self.c(v, "1;" + _VERDICT_COLOUR.get(v, "0"))

    def dim(self, text: str) -> str:
        return self.c(text, "2")

    def bold(self, text: str) -> str:
        return self.c(text, "1")


def terminal_style(stream: IO[str] | None = None) -> Style:
    """Colour if `stream` (default stdout) is a TTY and NO_COLOR is unset; width from the terminal."""
    stream = stream or sys.stdout
    is_tty = hasattr(stream, "isatty") and stream.isatty()
    colour = is_tty and "NO_COLOR" not in os.environ
    width = shutil.get_terminal_size((DEFAULT_WIDTH, 24)).columns if is_tty else DEFAULT_WIDTH
    return Style(colour=colour, width=max(60, width))


# ---------------------------------------------------------------------------- pieces


def signed(n: int) -> str:
    """+20, −20 (real minus sign), 0."""
    return f"+{n}" if n > 0 else f"{MINUS}{-n}" if n < 0 else "0"


def _delta(d: int | None, style: Style) -> str:
    """'▲+5' / '▼−5' (leaning moved toward guilty / not guilty); '' for no change."""
    if not d:
        return ""
    arrow = "▲" if d > 0 else "▼"
    return style.dim(f"{arrow}{signed(d)}")


def _position(
    verdict: str, leaning: int, prev_verdict: str | None, changed: bool, style: Style, *, align: bool = True
) -> str:
    """'B  +20' or, for a verdict change, highlighted 'C→B  +20'. `align` pads to a fixed width."""
    if changed and prev_verdict is not None:
        v, pad = f"{style.verdict(prev_verdict)}{style.bold('→')}{style.verdict(verdict)}", ""
    else:
        v, pad = style.verdict(verdict), "  "  # line up with "C→B"
    if not align:
        return f"{v} {signed(leaning)}"
    return f"{v}{pad} {signed(leaning):>4}"


def _truncate(text: str, width: int) -> str:
    text = " ".join(text.split())
    if width < 8:
        width = 8
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def _seat(seat: int) -> str:
    return f"J{seat}"


def _tally(t: dict[str, int], style: Style) -> str:
    return " · ".join(f"{style.verdict(v)} {n}" for v, n in t.items())


def _label(event: JuryEvent) -> str:
    if isinstance(event, (RoundStarted, SpeakerStatement, RoundEnded)):
        return f"round {event.round}"
    if isinstance(event, MeasurementTaken):
        if event.phase == "deliberation":
            return f"round {event.round}"
        if event.phase == "argument":
            return f"arg {event.trigger}"
        return event.phase
    return ""


def _visible_len(text: str) -> int:
    """Length without ANSI escapes."""
    out, i = 0, 0
    while i < len(text):
        if text[i] == "\x1b":
            j = text.find("m", i)
            i = len(text) if j < 0 else j + 1
        else:
            out += 1
            i += 1
    return out


# ---------------------------------------------------------------------------- formatter


def format_event(event: JuryEvent, style: Style = Style()) -> list[str]:
    """Lines for one event (each already prefixed with the run id)."""
    prefix = style.dim(f"[{event.run_id}]") + " "
    head = prefix + f"{_label(event):<{LABEL_WIDTH}} "

    if isinstance(event, JuryDrawn):
        lines = [prefix + style.bold(f"jury drawn: {len(event.seats)} jurors") +
                 f", arguments in order {' '.join(event.argument_order)}"]
        for s in event.seats:
            lines.append(
                prefix + f"  seat {s.seat:>2} {s.resident_id}  ({s.description}; "
                f"persuadable {s.persuadability}, assertive {s.assertiveness})"
            )
        return lines

    if isinstance(event, PhaseStarted):
        if event.phase == "gut":
            title = "gut reaction to the neutral case packet"
        elif event.phase == "evidence":
            title = "trial: facts, evidence, witnesses, legal rules"
        else:
            side = f" ({event.side})" if event.side else ""
            title = f"argument {event.pos}/{event.of} {event.trigger}{side}: {event.title}"
        return [prefix + style.bold(f"── {title} ──")]

    if isinstance(event, MeasurementTaken):
        if event.role == "speaker" and event.valid:
            return []  # shown by the SpeakerStatement that follows
        who = f"{_seat(event.seat):<4}"
        if not event.valid:
            what = "speaker call failed" if event.role == "speaker" else "call failed"
            pos = _position(event.verdict, event.leaning, event.prev_verdict, event.verdict_changed, style)
            text = f"{who}{style.c(what, '1;31')}, kept {pos}: {_truncate(event.error or '', 80)}"
            return [head + text]
        pos = _position(event.verdict, event.leaning, event.prev_verdict, event.verdict_changed, style)
        delta = _delta(event.leaning_delta, style)
        delta = f"({delta})" if delta else ""
        parts = [who + pos, delta + " " * max(0, 9 - _visible_len(delta))]
        if event.influenced_by_seat is not None:
            parts.append(style.c(f"moved by {_seat(event.influenced_by_seat)}", "1;35"))
        line = head + " ".join(parts) + " "
        room = style.width - _visible_len(line) - 2
        return [line + f'"{_truncate(event.reason, room)}"']

    if isinstance(event, RoundStarted):
        swing = set(event.swing)
        order = [_seat(s) + (" (swing)" if s in swing else "") for s in event.speakers]
        return [head + style.bold(f"── speakers in order: {', '.join(order) or 'none'} ──")]

    if isinstance(event, SpeakerStatement):
        changed = event.prev_verdict is not None and event.prev_verdict != event.verdict
        pos = _position(event.verdict, event.leaning, event.prev_verdict, changed, style, align=False)
        delta = _delta(event.leaning_delta, style)
        lines = [head + f"{style.bold(_seat(event.seat) + ' says')} ({pos}{', ' + delta if delta else ''}):"]
        # Continuation lines keep the run id (grep-able) and are indented under the label.
        cont = prefix + " " * (LABEL_WIDTH + 3)
        wrapped = textwrap.wrap(" ".join(event.text.split()), width=max(30, style.width - _visible_len(cont) - 1))
        lines.extend(cont + w for w in wrapped)
        return lines

    if isinstance(event, RoundEnded):
        changes = f"  ({event.verdict_changes} verdict change{'s' if event.verdict_changes != 1 else ''})"
        return [head + f"tally {_tally(event.tally, style)}" + style.dim(changes)]

    if isinstance(event, JudgeInstruction):
        text = (
            f"⚖ judge's instruction after round {event.after_round} ({_tally(event.tally, style)}): "
            "the jury is sent back to keep deliberating"
        )
        return [prefix + style.bold(text)]

    if isinstance(event, RunStopped):
        text = (
            f"STOP {event.stop_reason} after round {event.rounds_used} — "
            f"{style.verdict(event.final_verdict)} ({_tally(event.tally, style)})"
        )
        return [prefix + style.bold(text)]

    return [prefix + repr(event)]


def wanted(event: JuryEvent, mode: str) -> bool:
    """Is `event` shown in live mode `mode` ("all" or "deliberation")."""
    if mode == "all":
        return True
    if isinstance(event, (RoundStarted, SpeakerStatement, RoundEnded, JudgeInstruction, RunStopped)):
        return True
    return isinstance(event, MeasurementTaken) and event.phase == "deliberation"


# ---------------------------------------------------------------------------- sink


class LiveView:
    """Callback for `run_jury(on_event=...)`: prints (and/or logs to JSONL) each event."""

    def __init__(
        self,
        mode: str | None = "all",
        *,
        run_id: str | None = None,
        out: IO[str] | None = None,
        style: Style | None = None,
        jsonl_path: str | os.PathLike[str] | None = None,
    ) -> None:
        if mode is not None and mode not in LIVE_MODES:
            raise ValueError(f"live mode must be one of {LIVE_MODES}, got {mode!r}")
        self.mode = mode  # None: no terminal output (JSONL only)
        self.run_id = run_id
        self.out = out or sys.stdout
        self.style = style or terminal_style(self.out)
        self._jsonl: IO[str] | None = None
        if jsonl_path is not None:
            path = Path(jsonl_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._jsonl = path.open("a", encoding="utf-8", newline="\n")

    def __call__(self, event: JuryEvent) -> None:
        if self.run_id is not None and event.run_id != self.run_id:
            return
        if self._jsonl is not None:
            self._jsonl.write(json.dumps({"ts": round(time.time(), 3), **event.to_dict()}, ensure_ascii=False) + "\n")
            self._jsonl.flush()
        if self.mode is not None and wanted(event, self.mode):
            lines = format_event(event, self.style)
            if lines:
                self.out.write("\n".join(lines) + "\n")
                self.out.flush()

    def close(self) -> None:
        if self._jsonl is not None:
            self._jsonl.close()
            self._jsonl = None


__all__ = ["LIVE_MODES", "Style", "terminal_style", "format_event", "wanted", "LiveView", "signed"]
