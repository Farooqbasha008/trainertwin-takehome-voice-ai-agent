"""The two custom Pipecat processors. Each one is a small stage on the assembly line.

   user_aggregator -> InterviewDirector -> llm -> TagStripper -> tts

InterviewDirector  runs BEFORE the LLM. It (1) holds back replies to
                   half-finished sentences, (2) adds the director note.
TagStripper        runs AFTER the LLM. It removes the [TAG] from the text
                   before it is spoken, and tells the Interview what the tag was.
"""

import asyncio

from loguru import logger

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    UserStartedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

import config
import prompts
from interview import FOLLOW, NEXT, STAY, Interview, looks_unfinished

TAGS = (FOLLOW, NEXT, STAY)


class InterviewDirector(FrameProcessor):
    def __init__(self, interview: Interview, **kwargs):
        super().__init__(**kwargs)
        self._interview = interview
        self._hold_task: asyncio.Task | None = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        # The user started talking again: whatever we were holding is part of
        # a longer answer, so stop the countdown. (The finished sentence will
        # arrive as a fresh turn.)
        if isinstance(frame, UserStartedSpeakingFrame):
            self._cancel_hold()

        if (
            isinstance(frame, LLMContextFrame)
            and direction == FrameDirection.DOWNSTREAM
            and not frame.speculation
        ):
            await self._on_user_turn(frame)
            return

        await self.push_frame(frame, direction)

    async def _on_user_turn(self, frame: LLMContextFrame):
        self._cancel_hold()

        # Only act when the newest message is from the user. At the very start
        # of the call there is no user message yet: the history holds just the
        # opening note (greet + ask question 1), and we must leave it alone.
        # (Bug found 29 Nov: without this check the opening note was replaced
        # by "the candidate just answered question 1", so Maya never greeted
        # and invented a follow-up to an answer that did not exist.)
        messages = frame.context.messages
        if not messages or messages[-1].get("role") != "user":
            await self.push_frame(frame)
            return

        last_user_text = _last_user_text(frame.context)

        if looks_unfinished(last_user_text):
            # Scenario B: "...I worked on, um," -> wait instead of replying.
            logger.info(f"Holding reply, user seems mid-sentence: {last_user_text!r}")
            self._hold_task = asyncio.create_task(self._release_after_timeout(frame))
            return

        await self._send_to_llm(frame)

    async def _release_after_timeout(self, frame: LLMContextFrame):
        await asyncio.sleep(config.HOLD_TIMEOUT_SECS)
        logger.info("Hold timed out, answering anyway")
        self._hold_task = None
        await self._send_to_llm(frame)

    async def _send_to_llm(self, frame: LLMContextFrame):
        _replace_note(frame.context, self._interview.turn_note())
        await self.push_frame(frame)

    def _cancel_hold(self):
        if self._hold_task:
            self._hold_task.cancel()
            self._hold_task = None


def _last_user_text(context) -> str:
    for message in reversed(context.messages):
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            return message["content"]
    return ""


def _replace_note(context, note: str):
    """Keep exactly one director note in the history: the newest one."""
    context.set_messages(
        [
            m
            for m in context.messages
            if not (
                isinstance(m.get("content"), str)
                and m["content"].startswith(prompts.NOTE_MARKER)
            )
        ]
    )
    context.add_message({"role": "developer", "content": note})


class TagStripper(FrameProcessor):
    """Removes a leading [TAG] from the LLM's streamed text.

    The LLM's reply arrives in small pieces ("[NE", "XT] Nice", ...), so we
    hold the first few characters until we know whether they are a tag.
    The state change is applied when the bot STARTS speaking (the final feedback:
    when it finishes), so a reply cancelled before any sound changes nothing.
    """

    def __init__(self, interview: Interview, on_finished, **kwargs):
        super().__init__(**kwargs)
        self._interview = interview
        self._on_finished = on_finished  # async callback: the interview is over
        self._reset()

    def _reset(self):
        self._checking_for_tag = True  # still looking at the start of the reply
        self._buffer = ""
        self._reply_complete = False  # the LLM has sent its last word
        self._awaiting_speech_end = False

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)

        if isinstance(frame, LLMFullResponseStartFrame):
            self._reset()
        elif isinstance(frame, LLMTextFrame) and self._checking_for_tag:
            await self._handle_start_of_reply(frame)
            return
        elif isinstance(frame, LLMFullResponseEndFrame):
            await self._flush_buffer()  # a very short reply with no tag
            self._reply_complete = True
            self._awaiting_speech_end = True
        elif isinstance(frame, BotStartedSpeakingFrame):
            # First sound heard by the user: the interview has moved on.
            self._interview.start_speaking()
        elif isinstance(frame, InterruptionFrame):
            # If the bot had not made a sound yet (or this was the final
            # feedback) the pending change is dropped.
            self._interview.discard()
            self._reset()
        elif isinstance(frame, BotStoppedSpeakingFrame) and self._awaiting_speech_end:
            self._awaiting_speech_end = False
            if self._interview.commit():
                logger.info("Interview finished, ending the session")
                await self._on_finished()

        await self.push_frame(frame, direction)

    async def _handle_start_of_reply(self, frame: LLMTextFrame):
        self._buffer += frame.text
        stripped = self._buffer.lstrip()

        if not stripped:
            return  # only whitespace so far, keep holding
        if stripped.startswith("[") and "]" not in stripped:
            return  # the tag is still arriving, keep holding

        self._checking_for_tag = False
        tag = None
        if stripped.startswith("[") and "]" in stripped:
            name, _, rest = stripped[1:].partition("]")
            tag = name.strip().upper()
            text = rest.lstrip()
            if tag not in TAGS:
                logger.warning(f"Unknown tag {tag!r}, treating as no tag")
                tag = None
        else:
            text = self._buffer
        logger.info(f"LLM decision tag: {tag}")
        self._interview.resolve(tag)
        self._buffer = ""
        if text:
            await self.push_frame(LLMTextFrame(text))

    async def _flush_buffer(self):
        """Reply ended while we were still holding characters (no tag found)."""
        if self._checking_for_tag:
            self._checking_for_tag = False
            self._interview.resolve(None)
            text, self._buffer = self._buffer, ""
            if text.strip():
                await self.push_frame(LLMTextFrame(text))
