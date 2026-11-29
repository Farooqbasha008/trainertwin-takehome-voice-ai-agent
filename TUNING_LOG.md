# Tuning log

What I changed, why, and what the numbers said. Newest entry last. Raw evidence lives in `docs/`.
Numbers marked "estimate" are not yet measured with `latency.jsonl`.

## 1. LLM: Gemini free tier -> Groq (done)

- **Problem:** Gemini first-chunk latency was 1.5-2.5 s at best. Most other calls timed out or returned 503
  "high demand" or 429 quota. In the first live run the 4-6 s stall made me talk again, which cancelled the
  pending reply and looped. Default thinking was worse (12 s+ or no answer). Evidence: `docs/llm_probe_gemini.txt`.
- **Change:** default LLM is Groq `openai/gpt-oss-120b` with `reasoning_effort="low"`. Gemini stays selectable
  with `LLM_PROVIDER=google`.
- **Result:** probe median first chunk 0.39 s, 0 of 5 failed (`docs/llm_probe_groq.txt`). In the live pipeline
  LLM TTFB was 0.40-0.49 s and time to the first full sentence 0.47-0.60 s, with 0.07-0.14 s thinking.
  One outlier: 1.53 s TTFB on a turn with a 1,454-token prompt.

## 2. Baseline with Pipecat defaults, before any turn-taking tuning

Setup: Silero VAD (`stop_secs` 0.2), Smart Turn v3 as the end-of-turn strategy, AssemblyAI told to finalise
on VAD stop (`vad_force_turn_endpoint=True`), Groq `openai/gpt-oss-120b`, Deepgram `aura-2-helena-en`,
placeholder prompt. About one minute of Pipecat metrics, plus the full transcript (`docs/baseline_transcript.txt`).

**Where the time goes (Pipecat's own metrics, not yet `latency.jsonl`):**

| Stage | Observed |
|---|---|
| VAD silence wait | 0.2 s (setting) |
| STT final after VAD stop | 0.28-0.69 s (mostly 0.6-0.7 s) |
| LLM time to first full sentence | 0.47-0.60 s (one 1.67 s outlier) |
| TTS first byte | about 0.34 s |
| TTS first audible sample | 0.46-0.70 s, of which 0.12-0.36 s is leading silence Deepgram adds |
| Server-side gap, "user stopped" event to "bot started speaking" | 0.81-0.95 s typical (one 2.07 s) |

Estimate of what the user hears: about 1.5-2 s from going quiet to the agent's first audio (0.2 s VAD +
STT 0.3-0.7 s + LLM sentence ~0.5 s + TTS first audio 0.5-0.7 s). The brief's example log shows about 1.2 s.
STT and TTS are each as big as the LLM now.

**What went wrong (turn-taking):** the agent replied to unfinished sentences. Every one of these ended on
a filler or a dangling word:

| User said (then paused) | Agent did |
|---|---|
| "The rubber spot was making the kiosk speak in" | replied "Sorry, I didn't catch that." |
| "Yeah, so I added a bit of" | replied "Okay, what technique did you add..." |
| "Uh, basically added a bit of uh," | replied "Please share the specific method..." |

In the last minute of the log, the "End of Turn" lines were all `COMPLETE` (no `INCOMPLETE`), so Smart Turn did
not hold any of these pauses. Because AssemblyAI finalises on every VAD stop (0.2 s of silence), the
transcript also arrives in pieces ("uh," / "missing"; "my own vocabularies to it." / "Uh," / "a better data
augmentation."), so the context ends up with several consecutive user messages for one answer.

**Other things seen:**
- STT misheard "Voice AI engineer" as "YCA engineer" and "main problem" as "rubber spot". Candidate fix: key
  terms boosting in AssemblyAI.
- With the placeholder prompt the bot answered its own question in the user's voice (8:01:50 PM). Pipecat had
  injected its "user may have said something that was not recognized" note after an unrecognised interruption.
  A real prompt should stop this.
- Interrupting the bot works: it stops within a fraction of a second, and the log shows its remaining audio
  being dropped (`unable to append audio to context`, harmless debug lines).

**Planned fixes (not done yet):** a hold rule for a final transcript that ends in a filler or dangling word,
a shorter Smart Turn fallback than the 3 s default, and checking AssemblyAI's own turn detection
(`vad_force_turn_endpoint=False`) against Pipecat's. Each will get its own entry here with before/after numbers.

## 3. First run with the interview logic (29 Nov, 14:20 session, 7 turns, ~100 s)

Evidence: `docs/rehearsal_142031_latency.jsonl`, `docs/rehearsal_142031_transcript.txt`.
No interruption in this session, so `interrupted` is 0 everywhere.

What worked: all four questions in order, one follow-up or nudge here and there,
spoken feedback, session ended by itself. Answers that came in pieces
("Make it sound, uh," / "local Tamil.") were waited for and answered once.

User stopped -> first audio (`scripts/report.py`): p50 1535 ms, p95 4334 ms
(7 turns, so p95 is simply the slowest turn). Average stages: speech-to-text 509 ms,
LLM first token 1107 ms, text-to-speech 368 ms. Without turn 1 the LLM average is
~0.7 s.

**Problem: turn 1 took 4334 ms.** The LLM column says 3385 ms, but the LLM was not
slow: the user's last words were "Uh, yeah.", Smart Turn judged the turn unfinished
and Pipecat waited out its default 3.0 s fallback before handing the turn to the LLM
(transcript shows that line closing at 14.6 s, 3.2 s after the user went quiet at 11.4 s).
This is the "waits awkwardly long" failure the brief warns about.
Change: `SMART_TURN_STOP_SECS` 3.0 -> 1.5 in `config.py`. Reasoning: finished
sentences are already decided in ~0 s by the model; the number only matters when it
says "not done", and 1.5 s still covers a normal thinking pause. Fillers ("um,", "uh,")
and dangling words get extra time from the hold rule (2.5 s). Result to be measured
in the recorded session.

Other findings from the transcript and the fixes made:
- "Make it sound, uh, local Tamil." got a bare repeat of question 2 (STAY). Fine in
  principle, abrupt in tone: STAY replies now open with a few natural words.
- Final feedback was generic ("give specific examples"). The prompt now requires naming
  something specific from the candidate's answers.
- Earlier run (14:00): "Which project?" after a follow-up skipped to question 2. Fixed
  (STAY is allowed after a follow-up), with a regression test.

## 4. Restarted with the new settings (29 Nov, 16:47 session, 7 turns, 140 s)

Evidence: `docs/rehearsal_164708_*`. (The 14:44 session in between ran on stale code:
the log still said `Silence in ms: 3000.0`, because editing files does not reload a
running `uv run bot.py`; it needs a restart.)

User stopped -> first audio: p50 1706 ms, p95 2811 ms (n=7). Slowest turn 3990 ms
(14:44, old 3.0 s setting) -> 2811 ms (1.5 s setting), roughly the 1.2 s the
setting should save. The three slowest turns here (2639, 2568, 2811 ms) all follow
answers with hesitations; the extra ~1-1.5 s sits in the "LLM" column because
Pipecat was still waiting for Smart Turn / the hold rule before sending the turn on.
Average stages: speech-to-text 497 ms, LLM 1145 ms, text-to-speech 341 ms.

Answers split into 5-6 fragments ("I built it for the back so when I wanted to" /
"convert it into..." / "so I have to like" / "bit" / ...) were stitched into one
reply each time. Feedback is now specific and cites the candidate's own details.
Speech-to-text still mishears accented speech ("hospital" -> "hotel", "web" -> "back"),
and the agent then reasons from the wrong word.

**Flaw found by reading this run and fixed:** the interview step used to change only
after the bot finished speaking. If the user interrupted the "reaction + next
question" reply (scenario C), the step was thrown away, so "sorry, repeat that"
made the agent repeat the PREVIOUS question the user had already answered. Now the
step changes when the bot starts speaking (the user has heard it begin); a reply
cancelled before any sound still changes nothing, and the final feedback only counts
as done once it has been spoken in full. Four tests cover these cases.

## 5. Bug: the agent never greeted or asked question 1 (found 29 Nov, ~17:10)

Symptom: every session started with a follow-up ("What part of the app did you work
on?", "That's great. Can you share one specific result?") instead of a greeting and
question 1. Every transcript since the interview logic was added shows it (first
line is a follow-up); I read them as normal and missed it.

Cause: at connect, bot.py adds the opening note and asks the LLM to speak. Pipecat's
user aggregator turns that request into the same "context ready" frame it sends after
a user turn, so the InterviewDirector treated it as a user turn and replaced the
opening note with "the candidate just answered question 1", with no user message in the
history. The LLM invented the answer. The interview then also started one step ahead
(the first real answer counted as an answer to a follow-up).

Fix: the director now only acts when the newest message in the history is from the
user. Regression test: `test_opening_note_is_left_alone_at_the_start_of_the_call`
(reproduced the bug first, then the fix). Earlier sessions in `docs/rehearsal_*` were
recorded with this bug; their latency numbers are still valid, but they are not what
a first-time user would hear.

## 6. Duplicate replies and a non-answer treated as an answer (17:20 session, 10 turns)

Evidence: `docs/rehearsal_172050_*`. This was a deliberately hesitant session (long pauses,
"uh," on its own), so it is a hard case; the greeting and question 1 now work.

Problems seen in `transcript.txt`:
1. **The agent said its question twice in a row** (e.g. "...Can you share one specific
   technique you used to reduce latency?" at 64.8 s, then the same question alone at 75.0 s),
   with no user line in between, and the latency file has turns with `stt_final_ms: null`
   (no transcript, yet a reply). Cause: when the user starts to make a sound while the bot
   talks and the speech-to-text returns nothing, Pipecat's default "empty user turn"
   recovery adds its own instruction ("Briefly ask them to repeat what they said, and repeat
   any question of yours they may have missed") and runs the LLM. Found by reading
   `pipecat/turns/empty_user_turn.py` in 1.17.0.
   Fix: `EmptyUserTurnConfig(interrupted_prompt=None)` in `bot.py`. Trade-off: if a real
   interruption is not recognised, the agent stays quiet and the person has to repeat it,
   which is better than saying every question twice.
2. **"So I built this, uh," / "Uh, I built this" counted as an answer**: after "Uh, I built
   this" the agent said "I'd love to hear more details" and asked question 2. Fix in the
   prompt: FOLLOW also covers filler-only or cut-off answers (with "take your time"), and NEXT
   needs at least one concrete detail. Test added; effect to be checked in the final session.
3. **Numbers from this session are not representative**: p50 2637 ms / p95 6324 ms over
   10 turns, but the slow turns are the hold rule and Smart Turn waiting for a hesitant
   speaker, and the three `stt_final_ms: null` turns are the duplicate replies above, not
   agent latency. The "LLM first token" column also includes that waiting, because it is
   measured from the transcript to the first token, and the turn is only passed to the LLM
   after the end-of-turn decision (and the hold, up to 2.5 s). On clean turns in the same
   session the LLM stage is 0.43-0.69 s.

## 7. Recorded session (29 Nov, 19:54, 8 turns, video 3:42)

Evidence: `latency.jsonl`, `transcript.txt` (repo root), `recording/`.
Greeting and question 1 work; all four questions in order; feedback names specifics
("explained your end-to-end role", "why you chose ElevenLabs over alternatives").
No duplicate replies and no turns without a transcript (`stt_final_ms` never null).
A 20-second halting answer to question 2 was waited for and answered once.
Two real interruptions (`interrupted: true` on turns 5 and 7).

User stopped -> first audio: p50 1725 ms, p95 3021 ms (n=8).
Averages: speech-to-text 507 ms, LLM first token 1137 ms, text-to-speech 404 ms.
The LLM column is 642-817 ms on fluent turns and ~2 s on the two hesitant ones (turns 3, 4),
where it includes the end-of-turn wait (Smart Turn up to 1.5 s, hold up to 2.5 s).

Still wrong: "The 11 labs", said while interrupting, was accepted as the answer to question 3.
