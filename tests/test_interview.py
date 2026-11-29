"""Tests for the interview rules. Run:  python -m pytest tests   (or: python tests/test_interview.py)"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config
from interview import FOLLOW, NEXT, STAY, Interview, looks_unfinished


def play(interview, *tags):
    """One turn per tag: user answers, LLM replies with tag, bot finishes."""
    for tag in tags:
        interview.turn_note()
        interview.resolve(tag)
        interview.commit()


def test_opening_keeps_question_one():
    i = Interview()
    assert config.QUESTIONS[0] in i.opening_note()
    i.commit()
    assert i.state.question == 0


def test_next_moves_on_and_names_next_question():
    i = Interview()
    note = i.turn_note()
    assert config.QUESTIONS[1] in note  # the NEXT branch carries question 2 word for word
    i.resolve(NEXT)
    i.commit()
    assert (i.state.question, i.state.followups_used) == (1, 0)


def test_follow_then_forced_move_on():
    i = Interview()
    play(i, FOLLOW)
    assert (i.state.question, i.state.followups_used) == (0, 1)
    note = i.turn_note()  # answer to the follow-up: code decides, no tag needed
    assert config.QUESTIONS[1] in note
    i.commit()
    assert (i.state.question, i.state.followups_used) == (1, 0)


def test_question_about_the_follow_up_does_not_skip_ahead():
    # Real failure from the 29 Nov session: user said "Which project?" in reply
    # to the follow-up and the agent jumped to question 2.
    i = Interview()
    play(i, FOLLOW)
    i.turn_note()
    i.resolve(STAY)
    i.commit()
    assert (i.state.question, i.state.followups_used) == (0, 1)


def test_missing_tag_counts_as_follow_up():
    i = Interview()
    play(i, None)
    assert i.state.followups_used == 1


def test_stay_changes_nothing():
    i = Interview()
    play(i, STAY)
    assert i.state.question == 0 and i.state.followups_used == 0


def test_reply_cancelled_before_any_sound_changes_nothing():
    i = Interview()
    i.turn_note()
    i.resolve(NEXT)
    i.discard()  # user spoke before the bot made a sound
    i.start_speaking()
    assert i.state.question == 0


def test_bot_started_speaking_applies_the_change_but_not_the_final_one():
    i = Interview()
    i.turn_note()
    i.resolve(NEXT)
    i.start_speaking()
    assert i.state.question == 1
    for _ in range(2):
        i.turn_note(); i.resolve(NEXT); i.start_speaking()
    i.turn_note(); i.resolve(NEXT)  # feedback
    i.start_speaking()
    assert not i.state.finished  # only commit() (bot finished) ends the interview
    assert i.commit() is True


def test_full_run_ends_with_feedback_after_four_questions():
    i = Interview()
    play(i, NEXT, NEXT, NEXT)
    assert i.state.question == 3 and not i.state.finished
    note = i.turn_note()
    assert "feedback" in note and config.QUESTIONS[0] not in note
    i.resolve(NEXT)
    assert i.commit() is True  # interview over


def test_follow_up_on_last_question_still_ends_with_feedback():
    i = Interview()
    play(i, NEXT, NEXT, NEXT, FOLLOW)
    note = i.turn_note()
    assert "feedback" in note
    assert i.commit() is True


def test_questions_asked_in_order_never_skipped():
    i = Interview()
    asked = []
    for tag in [FOLLOW, None, STAY, NEXT, FOLLOW, NEXT, NEXT]:
        asked.append(i.state.question)
        play(i, tag)
        if i.state.finished:
            break
    assert asked == sorted(asked)
    assert set(asked) <= {0, 1, 2, 3}


def test_note_sends_filler_only_answers_to_follow_up_not_next():
    # Real failure (29 Nov 17:20): "Uh, I built this" counted as a clear answer and the
    # agent moved on to question 2.
    note = Interview().turn_note()
    assert "only filler words" in note
    assert "[NEXT] only if the answer has at least one concrete detail" in note


def test_looks_unfinished():
    # the three real failures from TUNING_LOG.md
    assert looks_unfinished("The rubber spot was making the kiosk speak in")
    assert looks_unfinished("Yeah, so I added a bit of")
    assert looks_unfinished("Uh, basically added a bit of uh,")
    assert looks_unfinished("I worked on, um...")
    assert not looks_unfinished("I built a payments service for a bank.")
    assert not looks_unfinished("")


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print("ok", t.__name__)
