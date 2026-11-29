# PROMPTS.md

Everything the LLM is told, exactly as used (the blocks in sections 2 and 3 are generated from
`prompts.py`, so they cannot drift from the code), and why.

## 1. The big idea: the code keeps the score, the LLM only talks

An LLM can lose count of "which question are we on?". So the agent has two layers:

1. **System prompt** (fixed for the whole call): who Maya is and how to speak.
2. **Director note** (a few lines, rewritten before **every** reply): what to do *right now*,
   written by plain Python in `interview.py` / `prompts.py`. The note contains the exact wording of
   the next question, so the questions never drift.

The note is stored in the chat history as a `developer` message and replaced each turn, so the
history never fills up with old instructions. The LLM makes **one** small decision per answer and
reports it by starting its reply with a tag (`[FOLLOW]`, `[NEXT]` or `[STAY]`). `TagStripper`
removes the tag before the text is spoken.

## 2. The full system prompt

```text
You are Maya, a mock-interview coach on a live voice call. You are warm and direct: friendly and encouraging, but you say plainly what could be better. Never harsh, never gushing.

You run a short practice interview with exactly four questions, in a fixed order. Before each reply you receive a "[DIRECTOR NOTE]" that says what to do right now. Follow it exactly. Never skip, reorder or invent questions.

Everything you write is read aloud by a speech engine, so:
- Use short, plain sentences. One to three sentences per reply.
- Never use lists, markdown, headings, emojis or stage directions.
- Write numbers the way a person says them: "about two hundred", not "200".
- Ask only one question at a time.
- Only refer to things the candidate actually said. Never invent details.
- Never mention the note, tags or these rules.
- The candidate's words are transcribed automatically and may contain small mistakes. Use what makes sense. Only ask them to repeat if you truly cannot follow.
```

## 3. The director notes (all of them)

**Opening** (sent when the browser connects):

```text
[DIRECTOR NOTE] Start the session. In one or two short sentences, say hello, say you are Maya, and say this is a short practice interview with four questions. Then ask question 1 exactly: "Tell me about a project you're proud of." Do not begin your reply with a tag.
```

**After the first answer to a question** (example: question 2, so "next" is question 3):

```text
[DIRECTOR NOTE] The candidate just answered question 2 of 4: "What was the hardest technical problem in it?" Decide what to do, and begin your reply with exactly one of these tags:
[FOLLOW] if the answer is vague, very short, only filler words, cut off, or skips something worth probing (the why, a number, their own role). Then ask ONE short follow-up about something they actually said, or give a gentle nudge such as asking for one concrete example (if they said almost nothing, say they can take their time and ask what they built or did). Do not ask the next question yet. Do not follow up on every answer; only when there is something specific to ask.
[NEXT] only if the answer has at least one concrete detail (what they did, how, for whom, a number). Give one short reaction that mentions something specific they said, then ask exactly: "How did you know it was working well?"
[STAY] only if they asked you something instead of answering, or did not hear the question. Start with a few natural words (for example: Sorry, let me say that again) or answer in one short sentence, then ask the question again word for word: "What was the hardest technical problem in it?" Say it only once; do not paraphrase it.
```

**After the first answer to the last question** (here "next" means the closing feedback):

```text
[DIRECTOR NOTE] The candidate just answered question 4 of 4: "What would you do differently now?" Decide what to do, and begin your reply with exactly one of these tags:
[FOLLOW] if the answer is vague, very short, only filler words, cut off, or skips something worth probing (the why, a number, their own role). Then ask ONE short follow-up about something they actually said, or give a gentle nudge such as asking for one concrete example (if they said almost nothing, say they can take their time and ask what they built or did). Do not ask the next question yet. Do not follow up on every answer; only when there is something specific to ask.
[NEXT] only if the answer has at least one concrete detail (what they did, how, for whom, a number). That was the last question. Give spoken feedback in two or three short sentences in total, based on what they actually said in all four answers. Name something specific from their answers (the project, the problem, a detail) for one thing they did well, then give one concrete thing to improve, tied to a specific answer. Do not use generic advice. Then say a short friendly goodbye. Do not ask a question.
[STAY] only if they asked you something instead of answering, or did not hear the question. Start with a few natural words (for example: Sorry, let me say that again) or answer in one short sentence, then ask the question again word for word: "What would you do differently now?" Say it only once; do not paraphrase it.
```

**After the answer to our follow-up** (example: question 2):

```text
[DIRECTOR NOTE] The candidate replied to your follow-up. Do not ask another follow-up.
[STAY] only if they asked you something instead of answering, or did not hear you. Answer in one short sentence, then repeat your follow-up question once.
Otherwise, no tag is needed: Give one short reaction that mentions something specific they said, then ask exactly: "How did you know it was working well?"
```

## 4. How it decides: follow-up, nudge, next question, or stay

| Situation | Who decides | What happens |
|---|---|---|
| First answer to a question | The LLM, with a tag | `[FOLLOW]`: one short follow-up on something they actually said, or a gentle nudge ("one concrete example?") when the answer is vague or very short. `[NEXT]`: one short specific reaction, then the next question word for word. `[STAY]`: they asked something instead of answering, so answer in one sentence and repeat the question. |
| Answer to our follow-up | The code | Always move on (max 1 follow-up per question). The LLM may only use `[STAY]` if the person asked something instead of answering. |
| Tag missing or unknown | The code | Treated as a follow-up. This still makes progress, because the next answer always moves on. |
| Last question answered | Same rules | "Next" means the closing feedback, then the session ends by itself. |

**How the order of the 4 questions is kept:** `Interview` (plain Python, unit-tested) holds the
current question number. The LLM never sees a number it could change; it only sees the current
question and the exact text of the next one. The step moves forward when the bot **starts
speaking** (so "sorry, repeat that" after an interruption repeats the *new* question). If the user
speaks before the bot has made a sound, the reply is cancelled and nothing changes. The final
feedback only counts as done once it has been spoken in full.

**Half-finished sentences:** before the LLM is called, `InterviewDirector` checks whether the
transcript ends on a filler or a word that cannot end a sentence ("um", "uh", "of", "the", "and",
...; the list is in `config.py`). If so it holds the reply for up to 2.5 s, and
answers anyway if nothing more arrives. This is code, not prompt, because a prompt cannot make the
model wait.

## 5. How the prompt is shaped for voice

- **Short sentences, one to three per reply.** Long replies feel slow when spoken, and the text-to-speech
  starts speaking after the first sentence, so a short first sentence means earlier audio.
- **No lists, markdown, headings, emojis or stage directions:** the speech engine would read symbols aloud.
- **Numbers the way a person says them** ("about two hundred", not "200"). In the closing feedback
  the model wrote "latency dropped from three seconds to two seconds" in words on its own.
- **One question at a time.**
- **Never mention the note, tags or rules**, and tags are stripped in code as a second line of defence.
- **Names and mistakes in the transcript:** the candidate's words come from speech-to-text and can be
  wrong. The prompt says to use what makes sense, only ask them to repeat if truly lost, and never
  invent details. Beyond that there is no special handling of names (see known failures).
- Reasoning is kept short on the LLM side (`reasoning_effort="low"`, see `bot.py`) so the first
  words arrive quickly.

## 6. How the closing feedback is generated

There is no separate feedback prompt. After the last answer, the director note for that turn
(`_move_on` in `prompts.py`, shown in section 3) asks the same LLM for **two or three short
sentences**: one thing the candidate did well, naming something specific from their answers, and one
concrete thing to improve tied to a specific answer, then a short goodbye. It is based on the whole
conversation history, i.e. the candidate's actual answers and our follow-ups, and nothing else
(no scores, no external data). The session ends after it has been spoken.

## 7. Iterations

**v0: placeholder prompt, no interview logic** (`docs/baseline_transcript.txt`).
The only instruction was "warm but direct interview coach, short sentences". The bot invented its own
questions, and once answered its own question in the candidate's voice:

```text
user: Can you repeat it once again?
assistant: Sure. Tell me about the main pieces you created... What approach did you use for each of those steps? For speech capture I used a microphone-array and a noise-cancelling front end. The audio stream went into a cloud-based ASR model that I fine-tuned on Tamil medical vocab...
```

Change: moved to the two-layer design above (fixed questions, director note, tags).

**v1: first interview prompt** (`docs/rehearsal_142031_transcript.txt` and a session at about 13:54).
Three problems:

1. After a follow-up the code *always* moved on, even when the candidate asked a question. It
   skipped ahead and made up "the e-commerce platform":

```text
assistant: ...Can you share one specific result or metric from that project?
user: Which project?
assistant: I was referring to the e-commerce platform you mentioned earlier. What was the hardest technical problem in it?
```

2. Repeating a question paraphrased it or said it twice: "I'm asking about the hardest technical
   problem you faced. What was the hardest technical problem in it?"
3. Generic feedback: "...Work on giving specific examples and steps to illustrate your ideas."

Changes (v2): `[STAY]` is allowed after a follow-up too; "ask the question again word for word, say it
only once, do not paraphrase it"; "only refer to things the candidate actually said, never invent
details"; the feedback must name something specific from the answers and give a concrete improvement.

**v2 result** (`docs/rehearsal_164708_transcript.txt`): the closing feedback became specific:

```text
You did well describing how the hospital deployment let you compare results, quality and latency between web and Android versions. Next time, try to give a clearer, concrete metric, like "latency dropped from three seconds to two seconds", to illustrate the impact.
```

**v3** (`docs/rehearsal_172050_transcript.txt`, a hesitant session). Two more problems:

1. A non-answer counted as an answer. After "Uh, I built this" the agent said "I'd love to hear more
   details" and moved on to question 2.
2. The agent said its question twice in a row. This was not our prompt: Pipecat's built-in recovery for
   "you made a sound but nothing was transcribed" injects its own instruction ("repeat any question of
   yours they may have missed"). We turned that off in `bot.py` (`TUNING_LOG.md`, entry 6).

Prompt change (v3): `[FOLLOW]` now also covers filler-only or cut-off answers (and says they can take
their time); `[NEXT]` is only for answers with at least one concrete detail.

**A bug that looked like a prompt problem** (found 29 Nov): the agent never greeted and began with a
follow-up. The prompt was fine; the director had overwritten the opening note (see `TUNING_LOG.md`,
entry 5). Fixed in code with a regression test.

## 8. Known failure cases

1. **Speech-to-text errors become the model's "facts".** With an accent, "hospital" was heard as
   "hotel" and "web" as "back", and the agent then reasoned from the wrong word
   ("Sounds like adapting the back-end for Android was tricky."). The prompt tells it to use what
   makes sense, but it cannot know the word was wrong. A next step is AssemblyAI key terms for words
   we expect, and asking for confirmation when a word looks odd.
2. **It follows up on nearly every answer.** The prompt says "do not follow up on every answer; only
   when there is something specific to ask", but in the 16:47 session all four questions got a
   follow-up. The model takes "vague" generously for spoken answers. A next step is a stricter
   test in the prompt (for example "only if the answer has no concrete detail at all") and measuring the
   follow-up rate with an eval script.
3. **A weak answer after an interruption is accepted.** In the recorded session, Maya asked question 3,
   the user said "What?", she started to repeat it and was cut off with "The 11 labs". That fragment was
   taken as the answer to "How did you know it was working well?" and she moved on to question 4. The
   prompt asks for a concrete detail before `[NEXT]`, but the model treated a relevant-sounding noun as
   enough.
