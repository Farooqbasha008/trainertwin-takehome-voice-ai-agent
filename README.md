# TrainerTwin take-home: Maya, a voice mock-interview coach

A cascaded voice agent (speech-to-text → LLM → text-to-speech) built with
[Pipecat](https://github.com/pipecat-ai/pipecat) 1.17.0. **Maya** greets you, asks the four
fixed questions in order, reacts to what you actually said with at most one follow-up or nudge
per question, and ends with two or three sentences of spoken feedback. Then the session ends by itself.

**Submission files:** code (this repo) · [`.env.example`](.env.example) · [`PROMPTS.md`](PROMPTS.md) ·
recording [`recording/TrainerTwin_voice_agent_demo.mp4`](recording/TrainerTwin_voice_agent_demo.mp4) ·
[`latency.jsonl`](latency.jsonl) · [`transcript.txt`](transcript.txt) (both from the recorded session) ·
tuning history in [`TUNING_LOG.md`](TUNING_LOG.md).

## How to run it

**Python 3.14.10** (anything from 3.12 to 3.14 works), with [uv](https://docs.astral.sh/uv/).

1. Sign up (free tiers are enough) and create API keys:
   - **AssemblyAI** (speech-to-text): https://www.assemblyai.com/dashboard
   - **Groq** (LLM): https://console.groq.com/keys
   - **Deepgram** (text-to-speech): https://console.deepgram.com
   - Google AI Studio is optional (only if you set `LLM_PROVIDER=google`).
2. `cp .env.example .env` and fill in the keys.
3. **Run:** `uv run bot.py`
4. Open **http://localhost:7860/client**, allow the microphone, click **Connect**. Headphones are best;
   the browser's echo cancellation copes with speakers.

Each run writes `sessions/<time>/latency.jsonl` and `sessions/<time>/transcript.txt`.
Latency summary: `uv run python scripts/report.py sessions/<time>/latency.jsonl`.
Tests (no API keys needed): `uv run python tests/test_interview.py`,
`uv run python tests/test_processors.py`, `uv run python tests/test_session_log.py`.

*Windows note:* I ran it in **WSL2 (Ubuntu 22.04)** with the project folder on the Windows side.
On my Windows 11 machine, Smart App Control blocked the unsigned native libraries that some
dependencies load, so native Windows did not work there.

## Architecture

```
 browser mic ──WebRTC──► transport.input()
                               │ audio
                      AssemblyAI STT (streaming)            speech → text
                               │ transcripts
                      LLMUserAggregator                     Silero VAD + Smart Turn v3:
                               │                            "has the user finished?"
                    ┌─ InterviewDirector  (ours) ─────────── holds half-finished sentences;
                    │          │                            adds the "director note" for this turn
                    │  Groq LLM (gpt-oss-120b, streaming)   history → reply text, starting with a tag
                    │          │
                    └─ TagStripper        (ours) ─────────── removes [FOLLOW]/[NEXT]/[STAY], reports the
                               │                            decision to Interview, ends the session
                      Deepgram TTS (Aura-2, WebSocket)      text → audio
                               │
 browser speaker ◄──WebRTC── transport.output()
                      LLMAssistantAggregator                records what was actually spoken
         observer:    LatencyObserver     (ours) ─────────── latency.jsonl + transcript.txt
```

| File | What it is |
|---|---|
| `bot.py` | Builds the pipeline and the services. Start here. |
| `interview.py` | The interview rules in plain Python (no Pipecat): which question we are on, follow-ups used, when it ends. Unit-tested. |
| `processors.py` | The two custom processors: `InterviewDirector` (before the LLM) and `TagStripper` (after it). |
| `prompts.py` | All prompt text. Shown in full in `PROMPTS.md`. |
| `config.py` | The questions, the persona name and every tuning value, each with the reason for it. |
| `session_log.py` | `LatencyObserver` (writes `latency.jsonl`) and the transcript writer. |
| `scripts/report.py` | p50/p95 and per-stage averages from a `latency.jsonl`. |
| `scripts/probe_*.py`, `docs/` | LLM speed probes and earlier sessions, used as evidence below. |

**The key design choice: code keeps the score, the LLM only talks.** An LLM can lose count of which
question it is on, so `Interview` (plain Python) owns the state. Before every reply the director
writes a short note: what to do now, with the exact wording of the next question. The LLM makes one
small decision after an answer (follow up, move on, or stay) and starts its reply with a tag;
`TagStripper` removes the tag before it is spoken. The interview step is applied when the bot starts
speaking, so an interrupted reply does not lose or repeat a step. Details in `PROMPTS.md`.

## Providers and why

| Stage | Choice | Why | Trade-off |
|---|---|---|---|
| Speech-to-text | **AssemblyAI** streaming (`assemblyai-stt-3-7-realtime-agent`, Pipecat's default), `vad_force_turn_endpoint=True` | Good accuracy on conversational English (recommended by a colleague); Pipecat tells it to finalise as soon as the VAD hears silence, so final transcripts arrive about 0.5 s after the user stops. Free tier. | Mishears Indian-accented English and names ("ElevenLabs" → "11 labs", "hospital" → "hotel"). Free tier allows 5 new streams per minute. |
| LLM | **Groq**, `openai/gpt-oss-120b`, `reasoning_effort="low"` | Fastest reliable option I measured: first chunk median **0.39 s**, 0 of 5 calls failed (`docs/llm_probe_groq.txt`). I started with **Gemini** (my first choice), but its free tier took 1.5–2.5 s at best and many calls returned 503/429 or timed out (`docs/llm_probe_gemini.txt`). Gemini is still selectable with `LLM_PROVIDER=google`. | Free-tier rate limits (per minute and per day). It is a reasoning model, so it "thinks" briefly (0.1–0.5 s) before the first word. |
| Text-to-speech | **Deepgram** Aura-2 (`aura-2-helena-en`) over WebSocket | First audio about **0.35 s** after the text arrives; a calm, clear voice that fits a warm-but-direct coach; generous free credit. | Adds 0.1–0.37 s of leading silence to each reply (Pipecat's TTFA metric). English voices only. |
| Transport | Pipecat **SmallWebRTC** in the browser | Runs locally; the browser provides echo cancellation, so the agent doesn't hear itself. | — |

## Turn-taking and interruptions

| Setting | Value | Why / what went wrong before |
|---|---|---|
| Silero VAD | Pipecat defaults: `start_secs` 0.2, `stop_secs` 0.2, confidence 0.7 | Short, so the system notices silence quickly. It only *suggests* the end of a turn; the decision is below. |
| Smart Turn v3.2 (local audio model that judges "is this sentence finished?") | `stop_secs` **3.0 → 1.5 s** (`config.SMART_TURN_STOP_SECS`) | When the model says "not finished", Pipecat waits this long before answering anyway. With the default 3.0 s, a turn ending "Uh, yeah." waited 3.2 s and the reply came 4.3 s after the user stopped. With 1.5 s, the slowest turn in comparable sessions dropped to 2.8–3.0 s (`TUNING_LOG.md`, entries 3–4). |
| **Hold rule** (ours, `InterviewDirector`) | If the transcript ends on a filler or a word that cannot end a sentence ("um", "uh", "of", "the", "and"...; list in `config.py`), hold the reply up to **2.5 s** | Baseline with Pipecat defaults: the agent replied to "...making the kiosk speak **in**", "...I added a bit **of**" and "...a bit of **uh,**" (`docs/baseline_transcript.txt`). Smart Turn judged those complete. The hold catches all three. If the user carries on, the hold is cancelled and the full sentence is answered once. |
| Empty-turn recovery | `EmptyUserTurnConfig(interrupted_prompt=None)` | Pipecat's default re-runs the LLM with "ask them to repeat... repeat any question they missed" when a sound during the bot's speech is not transcribed. This made Maya say her question twice in a row. Trade-off: an unrecognised interruption now gets no reply, so the user has to repeat it. |
| Interruptions | Pipecat default: voice detected (0.2 s of speech) → `InterruptionFrame`, audio stops, the user's words become the next turn | In the recording Maya stops as soon as I start talking (2:30 and 2:58) and replies to what I said. I did not measure the stop time separately. The interview step logic is interruption-safe (applied when she starts speaking; the final feedback only counts when fully spoken). |

## Latency

From the recorded session ([`latency.jsonl`](latency.jsonl), 8 turns, 2 of them interrupted),
computed with `scripts/report.py` (nearest-rank percentiles):

| User stopped → agent's first audio | |
|---|---|
| **p50** | **1725 ms** |
| **p95** | **3021 ms** (with 8 turns, this is the slowest turn) |
| min / max | 1603 / 3021 ms |

| Stage (average over 8 turns) | |
|---|---|
| Speech-to-text (user stopped → final transcript) | **507 ms** |
| LLM first token (final transcript → first token) | **1137 ms** |
| Text-to-speech first audio (first token → first audio) | **404 ms** |

**Where the time goes.** Speech-to-text and text-to-speech are steady (about 0.5 s and 0.4 s on every
turn). The "LLM" column varies: 642–817 ms on fluent answers (turns 1, 2, 5, 7, 8), but 1937 and 2138 ms
on turns 3 and 4. Those were hesitant answers, and the extra time is **end-of-turn waiting, not the
LLM**: the turn is only handed to the LLM after Smart Turn (up to 1.5 s) and the hold rule (up to 2.5 s)
decide the user is done, and that wait is counted from the final transcript onwards. Pipecat's own
metrics in my session logs put Groq's time to first byte at 0.3–0.55 s. About 0.1–0.37 s of the TTS figure is
leading silence in Deepgram's audio.

**How each field is measured** (one clock, `time.time()`, ms since the pipeline started; see `session_log.py`):

- `user_stopped_ms`: when the VAD decided the user stopped, minus the VAD's 0.2 s silence window. That is when the voice actually went quiet, not when end-of-turn fired. If the user pauses and carries on, the last stop before the reply counts.
- `stt_final_ms`: the last final transcript from AssemblyAI before the LLM started.
- `llm_first_token_ms`: first text chunk out of the LLM service (this includes the tag, which is stripped later).
- `tts_first_audio_ms`: **approximation.** It is the moment the server starts sending the first audio to WebRTC (`BotStartedSpeakingFrame`). Network and the browser's jitter buffer add a little more, which I did not measure.
- `interrupted`: true if the user talked over that reply.
- The greeting is not a user turn, so it is not logged.

## Recording

[`recording/TrainerTwin_voice_agent_demo.mp4`](recording/TrainerTwin_voice_agent_demo.mp4) (3:42; recorded with
the Windows Snipping Tool, then compressed from 246 MB to 6.5 MB). Times are video times, ±1 s.

| Time | What happens |
|---|---|
| 0:29 | Maya greets and asks question 1 |
| **A** 0:39–0:57 | A normal answer (the Tamil Health Kiosk project); Maya replies with a follow-up about my role |
| **B** 1:29–1:50 | A halting answer with several pauses: "Uh, the hardest technical problem... in it... was, uh... in the... and it was choosing the right technical stacks". Maya waits through it and replies once at 1:50 |
| **C** 2:30 | Maya starts repeating question 3; I talk over her and she stops |
| **C** 2:54–2:58 | Maya asks about Tamil TTS providers; I cut in with "Yeah, Sarvam maybe", she stops and responds |
| 3:01–3:41 | Spoken feedback, then the session ends by itself |

`transcript.txt` uses seconds from the start of the session; video time ≈ transcript time + 26.5 s.

## What's weak, and what I'd do next with another day

- **Speech-to-text errors become facts.** "ElevenLabs" was heard as "11 labs", "hospital" as "hotel", and
  Maya reasons from the wrong word. Next: AssemblyAI `keyterms_prompt` with likely technical terms, and try
  AssemblyAI's Universal-3 Pro built-in turn detection against Smart Turn.
- **A weak answer can still count as an answer.** In the recording, after an interruption, "The 11 labs"
  was accepted as the answer to question 3 ("How did you know it was working well?") and Maya moved on.
  The LLM judges answer quality, and it is generous.
- **Follow-ups on nearly every question**, although the prompt says not to. Next: an eval script that
  replays transcripts through the director notes and scores follow-up rate and relevance.
- **The hold rule is a word list.** It is English-only and can wait 2.5 s for someone who really stopped on
  "like". A small text model for "is this sentence finished?" would be better.
- **Fragmented answers cost extra LLM calls.** When pieces of one answer arrive late, Pipecat starts a reply
  and cancels it; one session made about 20 requests for 7 replies. That is a risk on Groq's free-tier
  per-minute limits. Next: debounce, or Pipecat's speculative-turn features.
- **`tts_first_audio_ms` is measured on the server**, not in the browser. Next: report playback start
  from the client over RTVI.
- **Small sample.** p95 from 8 turns is just the slowest turn. Next: a scripted, repeatable set of sessions.

## AI tools

- **Claude (Anthropic)**, through the Claude app with access to my project folder: research on Pipecat 1.17
  internals and provider limits, design discussion, writing most of the code and tests, debugging from my
  logs, and drafting `README.md`, `PROMPTS.md` and `TUNING_LOG.md`. I ran every session myself, reviewed the
  code, and can explain every line.
- **Antigravity IDE**: used only as an editor and terminal, like VS Code. I did not use its AI features.

## Time spent

About **4 hours** of hands-on work, over Saturday 28 and Sunday 29 November.
