"""Time Gemini's first streamed chunk, outside Pipecat.

Why this exists: in the first live run Gemini took 4-6 s to start answering
(and once timed out). That made the user talk again, which cancelled the reply.
This script checks whether the slowness is the model/API itself, and which
model is fastest and most reliable with thinking turned down.

Run:  uv run python scripts/probe_llm.py
      uv run python scripts/probe_llm.py gemini-2.5-flash   (one model only)
"""

import asyncio
import os
import statistics
import sys
import time

from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv(override=True)

MODELS = sys.argv[1:] or [
    "gemini-3.6-flash",  # baseline: the model from the first run
    "gemini-3.7-flash",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]
RUNS = 3  # per model; kept small so we don't burn the free daily quota
TIMEOUT_SECS = 15  # a voice reply that takes longer than this is a failure anyway
PROMPT = "I built a payments service for a small bank."
SYSTEM = "You are a warm, direct interview coach. Reply in one short spoken sentence."

client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])


def thinking_off(model):
    """Gemini 2.5 turns thinking off with a token budget of 0; Gemini 3.x uses a level."""
    if "2.5" in model:
        return types.ThinkingConfig(thinking_budget=0)
    return types.ThinkingConfig(thinking_level="minimal")


async def time_one_call(model):
    """Return seconds until the first text chunk arrives (None if no text came)."""
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM,
        max_output_tokens=80,
        thinking_config=thinking_off(model),
    )
    start = time.perf_counter()
    stream = await client.aio.models.generate_content_stream(
        model=model, contents=PROMPT, config=config
    )
    async for chunk in stream:
        if chunk.text:
            return time.perf_counter() - start
    return None


async def main():
    for model in MODELS:
        times = []
        failures = 0
        for run in range(1, RUNS + 1):
            name = f"{model:24} run {run}:"
            try:
                first = await asyncio.wait_for(time_one_call(model), timeout=TIMEOUT_SECS)
                if first is None:
                    failures += 1
                    print(f"{name} no text came back")
                else:
                    times.append(first)
                    print(f"{name} first chunk {first:.2f}s")
            except asyncio.TimeoutError:
                failures += 1
                print(f"{name} NO ANSWER within {TIMEOUT_SECS}s")
            except Exception as error:
                failures += 1
                print(f"{name} FAILED {type(error).__name__}: {str(error)[:150]}")
            await asyncio.sleep(1)
        median = f"{statistics.median(times):.2f}s" if times else "n/a"
        print(f"  -> {model}: median {median}, {failures} of {RUNS} runs failed\n")


asyncio.run(main())
