"""LatencyObserver test: feed it a made-up conversation and check the numbers."""

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pipecat.frames.frames import (
    BotStartedSpeakingFrame, BotStoppedSpeakingFrame, InterruptionFrame, LLMTextFrame,
    StartFrame, TranscriptionFrame, VADUserStoppedSpeakingFrame,
)

from session_log import LatencyObserver


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def test_one_turn_with_interruption():
    clock, stt, llm = Clock(), object(), object()
    obs = LatencyObserver(stt, llm, tempfile.mkdtemp() + "/latency.jsonl", clock=clock)
    obs.handle(StartFrame(), None)                       # session starts at t=1000.0
    clock.t = 1010.0
    # VAD decided at 1010.0 after 0.2 s of silence -> voice went quiet at 1009.8
    obs.handle(VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=1010.0), None)
    clock.t = 1010.5
    obs.handle(TranscriptionFrame(text="hi", user_id="", timestamp="", finalized=True), stt)
    clock.t = 1011.0
    obs.handle(LLMTextFrame("[NEXT] ok"), llm)
    clock.t = 1011.4
    obs.handle(BotStartedSpeakingFrame(), None)
    assert obs.records == [{"turn": 1, "user_stopped_ms": 9800, "stt_final_ms": 10500,
                            "llm_first_token_ms": 11000, "tts_first_audio_ms": 11400,
                            "interrupted": False}]
    obs.handle(InterruptionFrame(), None)                # user cut the bot off
    assert obs.records[0]["interrupted"] is True
    obs.handle(BotStoppedSpeakingFrame(), None)
    lines = open(obs._path).read().splitlines()
    assert len(lines) == 1 and '"interrupted": true' in lines[0]


def test_pause_then_continue_uses_last_stop_and_greeting_is_skipped():
    clock, stt, llm = Clock(), object(), object()
    obs = LatencyObserver(stt, llm, tempfile.mkdtemp() + "/l.jsonl", clock=clock)
    obs.handle(StartFrame(), None)
    clock.t = 1001.0
    obs.handle(BotStartedSpeakingFrame(), None)          # greeting: nothing to time
    obs.handle(BotStoppedSpeakingFrame(), None)
    assert obs.records == []
    obs.handle(VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=1005.0), None)  # a pause
    obs.handle(VADUserStoppedSpeakingFrame(stop_secs=0.2, timestamp=1008.0), None)  # really done
    clock.t = 1008.5
    obs.handle(LLMTextFrame("x"), llm)
    clock.t = 1009.0
    obs.handle(BotStartedSpeakingFrame(), None)
    assert obs.records[0]["user_stopped_ms"] == 7800


if __name__ == "__main__":
    test_one_turn_with_interruption()
    test_pause_then_continue_uses_last_stop_and_greeting_is_skipped()
    print("ok")
