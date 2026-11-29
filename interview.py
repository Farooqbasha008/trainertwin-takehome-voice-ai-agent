"""The interview rules, in plain Python. No Pipecat, no audio, no LLM here.

Why this is separate: "which question are we on?" must never be left to the
LLM, which can lose count. This class owns that. The LLM only makes one small
decision (follow up, or move on) and tells us with a tag. See PROMPTS.md.

How state changes (the "layman" version):
  1. The user answers.               -> turn_note() writes instructions for the LLM.
  2. The LLM starts its reply with a tag like [NEXT].  -> resolve(tag) works out
     what the new state WOULD be, but does not apply it yet.
  3. The bot STARTS speaking.  -> start_speaking() applies it: the user has now
     heard the beginning, so the conversation has really moved on. If they
     interrupt and say "sorry, repeat that", the agent repeats the NEW question.
  If the user speaks before the bot makes a sound (the reply is cancelled),
  discard() throws the change away.
  The final feedback is the exception: it only counts as done when the bot
  FINISHES speaking (commit()), so an interrupted goodbye is not skipped.
"""

import re
from dataclasses import dataclass
from enum import Enum

import config
import prompts

FOLLOW, NEXT, STAY = "FOLLOW", "NEXT", "STAY"


@dataclass(frozen=True)
class State:
    question: int = 0  # index into config.QUESTIONS of the question being worked on
    followups_used: int = 0  # follow-ups already asked for this question
    finished: bool = False  # True once the feedback has been spoken


class Kind(Enum):
    OPENING = "opening"  # the greeting + question 1
    FIRST_ANSWER = "first_answer"  # LLM decides: follow up / next / stay
    FOLLOWUP_ANSWER = "followup_answer"  # code decides: always move on


class Interview:
    def __init__(self):
        self.state = State()
        self._kind: Kind | None = None
        self._pending: State | None = None  # the state to apply on commit()

    # ---- step 1: write the instruction for this turn ----------------------
    def opening_note(self) -> str:
        self._kind = Kind.OPENING
        self._pending = self.state  # greeting asks question 1: no change
        return prompts.opening_note()

    def turn_note(self) -> str:
        """Called when the user finishes a turn. Returns the director note."""
        q = self.state.question
        if self.state.followups_used >= config.MAX_FOLLOWUPS:
            self._kind = Kind.FOLLOWUP_ANSWER
            self._pending = self._advanced()  # decided by code, not the LLM
            return prompts.followup_answer_note(q)
        self._kind = Kind.FIRST_ANSWER
        self._pending = None  # unknown until the LLM's tag arrives
        return prompts.first_answer_note(q)

    # ---- step 2: the LLM's tag arrives ------------------------------------
    def resolve(self, tag: str | None) -> None:
        if self._kind is Kind.OPENING:
            return
        if tag == STAY:
            # They asked something / did not hear: say it again, change nothing.
            self._pending = self.state
        elif self._kind is Kind.FIRST_ANSWER:
            if tag == NEXT:
                self._pending = self._advanced()
            else:
                # FOLLOW, or the LLM forgot the tag. Treat both as a follow-up:
                # this still makes progress, because the next answer always moves on.
                self._pending = State(
                    self.state.question, self.state.followups_used + 1, False
                )
        # FOLLOWUP_ANSWER with any other tag: keep what turn_note() decided (move on).

    # ---- step 3: the bot starts speaking / finishes / is cancelled ---------
    def start_speaking(self) -> None:
        """Apply the pending change, except the final one (see commit)."""
        if self._pending is not None and not self._pending.finished:
            self.state = self._pending
            self._pending = None

    def commit(self) -> bool:
        """Apply the pending change. Returns True if the interview is over."""
        if self._pending is not None:
            self.state = self._pending
            self._pending = None
        return self.state.finished

    def discard(self) -> None:
        self._pending = None

    def _advanced(self) -> State:
        if self.state.question + 1 >= len(config.QUESTIONS):
            return State(self.state.question, 0, True)
        return State(self.state.question + 1, 0, False)


def looks_unfinished(text: str) -> bool:
    """True if the user's turn ends mid-thought, e.g. 'a bit of' or 'so, uh,'."""
    words = re.findall(r"[a-z']+", text.lower())
    if not words:
        return False
    return words[-1] in config.UNFINISHED_ENDINGS
