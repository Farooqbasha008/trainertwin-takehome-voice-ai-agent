"""Time Groq's first streamed chunk, outside Pipecat (same idea as probe_llm.py).

First it asks Groq which models this API key can really use (the docs list
models that a given account may not have), then times the ones we care about.

Run:  uv run python scripts/probe_groq.py
      uv run python scripts/probe_groq.py llama-3.1-8b-instant   (one model only)
"""

import asyncio
import os
import statistics
import sys
import time

from dotenv import load_dotenv
from openai import AsyncOpenAI

load_dotenv(override=True)

# Chat models worth trying for a voice agent, best guess first.
CANDIDATES = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
]
RUNS = 5
TIMEOUT_SECS = 15  # a voice reply that takes longer than this is a failure anyway
PROMPT = "I built a payments service for a small bank."
SYSTEM = "You are a warm, direct interview coach. Reply in one short spoken sentence."

# Groq speaks the OpenAI API, so the OpenAI client works with a different base URL.
client = AsyncOpenAI(
    api_key=os.environ["GROQ_API_KEY"],
    base_url="https://api.groq.com/openai/v1",
)


async def time_one_call(model):
    """Return seconds until the first text chunk arrives (None if no text came)."""
    # gpt-oss models think before answering; keep that short.
    extra = {"reasoning_effort": "low"} if "gpt-oss" in model else {}
    start = time.perf_counter()
    stream = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": PROMPT},
        ],
        max_tokens=200,
        stream=True,
        extra_body=extra,
    )
    first = None
    async for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            first = time.perf_counter() - start
            break
    await stream.close()
    return first


async def main():
    page = await client.models.list()
    available = sorted(m.id for m in page.data)
    print("Models this key can use:")
    for model_id in available:
        print("  ", model_id)
    print()

    models = sys.argv[1:] or [m for m in CANDIDATES if m in available]
    if not models:
        print("None of our candidate models are available to this key.")
        return

    for model in models:
        times = []
        failures = 0
        for run in range(1, RUNS + 1):
            name = f"{model:26} run {run}:"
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
