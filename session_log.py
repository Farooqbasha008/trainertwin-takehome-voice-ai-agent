"""Writes the two log files the brief asks for, for every session:

    sessions/<time>/latency.jsonl   one line per turn (LatencyObserver)
    sessions/<time>/transcript.txt  who said what, interruptions marked

LatencyObserver only WATCHES frames go by; it never changes them.
All times are milliseconds since the session started, from ONE clock
(time.time), so the stages can be subtracted from each other safely.

How each field is measured (and where it is approximate):
  user_stopped_ms     The VAD's "user stopped" decision minus the VAD's silence
                      window (stop_secs). That is when the voice actually went
                      quiet, not when our end-of-turn logic fired.
  stt_final_ms        The last FINAL transcript before the LLM started.
  llm_first_token_ms  First text chunk coming out of the LLM service.
  tts_first_audio_ms  BotStartedSpeakingFrame: the server-side moment the first
                      audio goes to the WebRTC output. Approximation: the
                      browser's jitter buffer and network add a bit more
                      (not measured). Deepgram's leading silence is included.
  interrupted         True if the user cut the bot off while it was talking
                      (set when the interruption happens, after the line is written).
Greeting turn (no user speech before it) is not logged.
"""

import json
import time
from pathlib import Path

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InterruptionFrame,
    LLMTextFrame,
    StartFrame,
    TranscriptionFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed


class LatencyObserver(BaseObserver):
    def __init__(self, stt, llm, path: Path, clock=time.time):
        super().__init__(observe_every_push=False)  # each frame is seen once
        self._stt, self._llm = stt, llm
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text("")
        self._clock = clock
        self.t0: float | None = None
        self.records: list[dict] = []
        self._open: dict | None = None  # the turn we are timing right now
        self._current: dict | None = None  # the last logged turn (for 'interrupted')
        self._bot_speaking = False

    async def on_push_frame(self, data: FramePushed):
        self.handle(data.frame, data.source)

    def handle(self, frame, source):
        """All the logic, kept separate from Pipecat so tests can call it directly."""
        now = self._clock()
        if isinstance(frame, StartFrame) and self.t0 is None:
            self.t0 = now
        if self.t0 is None:
            return

        if isinstance(frame, VADUserStoppedSpeakingFrame):
            # (Re)start timing. If the user pauses and carries on, the LAST stop
            # before the agent answers is the one that counts.
            went_quiet = frame.timestamp - frame.stop_secs
            self._open = {"user_stopped": went_quiet, "stt": None, "llm": None}
        elif self._open is None:
            pass
        elif isinstance(frame, TranscriptionFrame) and source is self._stt and frame.finalized:
            if self._open["llm"] is None:
                self._open["stt"] = now
        elif isinstance(frame, LLMTextFrame) and source is self._llm:
            if self._open["llm"] is None:
                self._open["llm"] = now

        if isinstance(frame, BotStartedSpeakingFrame) and not self._bot_speaking:
            self._bot_speaking = True
            if self._open and self._open["llm"] is not None:
                self._log_turn(now)
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
        elif isinstance(frame, InterruptionFrame) and self._bot_speaking:
            if self._current and not self._current["interrupted"]:
                self._current["interrupted"] = True
                self._write()

    def _ms(self, t: float | None):
        return None if t is None else round((t - self.t0) * 1000)

    def _log_turn(self, tts_time: float):
        o = self._open
        self._current = {
            "turn": len(self.records) + 1,
            "user_stopped_ms": self._ms(o["user_stopped"]),
            "stt_final_ms": self._ms(o["stt"]),
            "llm_first_token_ms": self._ms(o["llm"]),
            "tts_first_audio_ms": self._ms(tts_time),
            "interrupted": False,
        }
        self.records.append(self._current)
        self._open = None
        self._write()

    def _write(self):
        self._path.write_text("".join(json.dumps(r) + "\n" for r in self.records))


def attach_transcript(path: Path, user_aggregator, assistant_aggregator, name: str):
    """Append one line per finished turn to transcript.txt."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    start = time.time()

    def add(who: str, text: str, note: str = ""):
        with path.open("a") as f:
            f.write(f"[{time.time() - start:6.1f}s] {who}: {text}{note}\n")

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message):
        if message.content:
            add("USER", message.content)

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message):
        if message.content:
            note = "   <-- INTERRUPTED by the user (this is what was spoken so far)" if message.interrupted else ""
            add(name.upper(), message.content, note)
