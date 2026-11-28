# TrainerTwin take-home: voice AI interview coach

A cascaded voice agent (speech-to-text -> LLM -> text-to-speech) built with
[Pipecat](https://github.com/pipecat-ai/pipecat) that runs a short mock-interview
practice session.

> Work in progress. Full sections (architecture, providers, turn-taking,
> latency, weaknesses, AI tools, time spent) are added as the build goes.

## How to run it

Python 3.14 (any 3.12-3.14 works), with [uv](https://docs.astral.sh/uv/) for dependencies.

1. Get API keys for AssemblyAI (STT), Google AI Studio (Gemini) and Deepgram (TTS).
2. `cp .env.example .env` and fill in the keys.
3. `uv run bot.py`
4. Open http://localhost:7860/client, allow the microphone, and click Connect.
