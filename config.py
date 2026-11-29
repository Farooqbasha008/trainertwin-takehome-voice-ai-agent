"""Every setting you might want to change lives here, with the reason for it.

If you are asked to change behaviour in the review call, look here first.
"""

TRAINER_NAME = "Maya"

# The brief fixes these four questions and their order. The code asks them
# word for word (the LLM is told the exact text), so they never drift.
QUESTIONS = [
    "Tell me about a project you're proud of.",
    "What was the hardest technical problem in it?",
    "How did you know it was working well?",
    "What would you do differently now?",
]

# Brief: "one follow-up or a gentle nudge". One per question, then move on.
MAX_FOLLOWUPS = 1

# --- Mid-sentence pauses (scenario B) -----------------------------------
# Baseline problem (TUNING_LOG.md, entry 2): the agent replied to
# "...added a bit of", "...speak in" and "...a bit of uh,". If the transcript
# of a finished turn ends on one of these words, the person is almost
# certainly still thinking, so we hold the reply and wait.
UNFINISHED_ENDINGS = {
    # fillers
    "uh", "um", "umm", "uhm", "er", "erm", "hmm", "like",
    # words that cannot end a sentence
    "and", "but", "so", "or", "because", "of", "the", "a", "an", "to", "in",
    "on", "for", "with", "that", "which", "as", "at", "by", "from", "my",
    "our", "about", "then", "is", "was", "were", "i", "we",
}  # fmt: skip

# Smart Turn is the small model that listens to the audio and decides "is this
# sentence finished?". When it says "still going", Pipecat waits until the
# silence reaches this many seconds, then ends the turn anyway.
# Pipecat's default is 3.0 s. In our 29 Nov session a turn ending "Uh, yeah."
# waited 3.2 s before the agent replied (TUNING_LOG.md, entry 3): too long.
# 1.5 s still rides out most thinking pauses; fillers get extra time from the
# hold rule below.
SMART_TURN_STOP_SECS = 1.5

# How long we keep waiting for the rest of the sentence before answering
# anyway (the person may really have stopped on "uh").
HOLD_TIMEOUT_SECS = 2.5
