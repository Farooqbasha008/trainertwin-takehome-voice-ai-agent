"""Tests for the two custom processors, using Pipecat's own test harness.

Run:  uv run python -m pytest tests      (needs pytest-asyncio: uv add --dev pytest pytest-asyncio)
Or:   uv run python tests/test_processors.py
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.tests.utils import SleepFrame, run_test

import config
import prompts
from interview import Interview
from processors import InterviewDirector, TagStripper


def reply(*pieces):
    return [LLMFullResponseStartFrame(), *[LLMTextFrame(p) for p in pieces], LLMFullResponseEndFrame()]


async def spoken_text(interview, frames, finished=None):
    done = finished if finished is not None else []

    async def on_finished():
        done.append(True)

    down, _ = await run_test(TagStripper(interview, on_finished), frames_to_send=frames)
    return "".join(f.text for f in down if isinstance(f, LLMTextFrame))


async def test_tag_split_across_pieces_is_removed():
    i = Interview()
    i.turn_note()
    text = await spoken_text(i, reply("[NE", "XT] Nice", " work. Next?"))
    assert text == "Nice work. Next?"
    assert i._pending.question == 1


async def test_no_tag_is_spoken_in_full_and_counts_as_follow_up():
    i = Interview()
    i.turn_note()
    text = await spoken_text(i, reply("Tell me more", " about that."))
    assert text == "Tell me more about that."
    assert i._pending.followups_used == 1


async def test_unknown_tag_is_not_spoken_as_tag():
    i = Interview()
    i.turn_note()
    await spoken_text(i, reply("[BANANA] Hello."))
    assert i._pending.followups_used == 1


async def test_change_applies_when_bot_starts_speaking():
    async def fin():
        pass

    # reply sent but no sound yet -> nothing changes
    i = Interview()
    i.turn_note()
    await run_test(TagStripper(i, fin), frames_to_send=reply("[NEXT] ok."))
    assert i.state.question == 0

    # bot starts speaking -> the interview has moved on (SleepFrame: real life has a delay)
    i = Interview()
    i.turn_note()
    await run_test(
        TagStripper(i, fin),
        frames_to_send=reply("[NEXT] ok.") + [SleepFrame(sleep=0.2), BotStartedSpeakingFrame()],
    )
    assert i.state.question == 1


async def test_interrupted_after_speaking_started_keeps_progress():
    async def fin():
        pass

    i = Interview()
    i.turn_note()
    await run_test(
        TagStripper(i, fin),
        frames_to_send=reply("[NEXT] ok.")
        + [SleepFrame(sleep=0.2), BotStartedSpeakingFrame(), SleepFrame(sleep=0.2), InterruptionFrame()],
    )
    assert i.state.question == 1  # user heard part of it; "repeat that" repeats question 2


async def test_cancelled_before_any_sound_changes_nothing():
    async def fin():
        pass

    i = Interview()
    i.turn_note()
    await run_test(
        TagStripper(i, fin),
        frames_to_send=reply("[NEXT] ok.") + [SleepFrame(sleep=0.2), InterruptionFrame()],
    )
    assert i.state.question == 0


async def test_interrupted_feedback_is_not_treated_as_finished():
    i = Interview()
    for tag in ("NEXT", "NEXT", "NEXT"):
        i.turn_note(); i.resolve(tag); i.start_speaking()
    i.turn_note()
    ended = []

    async def fin():
        ended.append(True)

    await run_test(
        TagStripper(i, fin),
        frames_to_send=reply("[NEXT] Great job. Bye!")
        + [SleepFrame(sleep=0.2), BotStartedSpeakingFrame(), SleepFrame(sleep=0.2), InterruptionFrame(),
           SleepFrame(sleep=0.2), BotStoppedSpeakingFrame()],
    )
    assert ended == [] and not i.state.finished


async def test_session_ends_after_feedback():
    i = Interview()
    for tag in ("NEXT", "NEXT", "NEXT"):
        i.turn_note(); i.resolve(tag); i.commit()
    i.turn_note()
    ended = []

    async def fin():
        ended.append(True)

    await run_test(
        TagStripper(i, fin),
        frames_to_send=reply("[NEXT] Great job. Bye!")
        + [SleepFrame(sleep=0.2), BotStartedSpeakingFrame(), SleepFrame(sleep=0.2), BotStoppedSpeakingFrame()],
    )
    assert ended == [True]


def make_context(user_text):
    ctx = LLMContext()
    ctx.add_message({"role": "developer", "content": prompts.NOTE_MARKER + " old note"})
    ctx.add_message({"role": "user", "content": user_text})
    return ctx


async def test_director_adds_one_fresh_note():
    i = Interview()
    ctx = make_context("I built a payments service for a bank.")
    down, _ = await run_test(
        InterviewDirector(i), frames_to_send=[LLMContextFrame(ctx)], expected_down_frames=[LLMContextFrame]
    )
    notes = [m for m in ctx.messages if str(m["content"]).startswith(prompts.NOTE_MARKER)]
    assert len(notes) == 1 and "old note" not in notes[0]["content"]
    assert ctx.messages[-1]["role"] == "developer"


async def test_opening_note_is_left_alone_at_the_start_of_the_call():
    # Regression test for the bug where Maya never greeted: at connect the
    # history holds only the opening note, and the director used to replace it.
    i = Interview()
    ctx = LLMContext()
    opening = i.opening_note()
    ctx.add_message({"role": "developer", "content": opening})
    await run_test(
        InterviewDirector(i), frames_to_send=[LLMContextFrame(ctx)], expected_down_frames=[LLMContextFrame]
    )
    assert [m["role"] for m in ctx.messages] == ["developer"]
    assert ctx.messages[0]["content"] == opening
    assert config.QUESTIONS[0] in opening


async def test_director_holds_half_finished_sentence():
    i = Interview()
    ctx = make_context("So I worked on, um,")
    old = config.HOLD_TIMEOUT_SECS
    config.HOLD_TIMEOUT_SECS = 0.2
    try:
        # nothing comes out immediately...
        down, _ = await run_test(InterviewDirector(i), frames_to_send=[LLMContextFrame(ctx)], expected_down_frames=[])
        assert down == []
    finally:
        config.HOLD_TIMEOUT_SECS = old


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            asyncio.run(fn())
            print("ok", name)
