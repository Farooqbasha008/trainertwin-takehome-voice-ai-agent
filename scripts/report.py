"""Summarise a latency.jsonl: p50 / p95 and where the time goes.

Usage:  python scripts/report.py latency.jsonl
"""

import json
import math
import sys


def percentile(values, p):
    """Nearest-rank percentile (simple, and honest for small samples)."""
    values = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(values)))
    return values[rank - 1]


def main(path):
    turns = [json.loads(line) for line in open(path) if line.strip()]
    if not turns:
        sys.exit("no turns in file")

    totals = [t["tts_first_audio_ms"] - t["user_stopped_ms"] for t in turns]
    print(f"turns: {len(turns)}  (interrupted: {sum(t['interrupted'] for t in turns)})")
    print(f"user stopped -> first audio:  p50 {percentile(totals, 50)} ms   p95 {percentile(totals, 95)} ms")
    print(f"                              min {min(totals)} ms   max {max(totals)} ms\n")

    # Where the time goes (average per stage). A stage can come out slightly
    # negative when a transcript is finalised before the VAD decides the user
    # stopped; we clamp those to 0.
    stages = {
        "speech-to-text (user stopped -> final transcript)": ("user_stopped_ms", "stt_final_ms"),
        "LLM first token (final transcript -> first token)": ("stt_final_ms", "llm_first_token_ms"),
        "text-to-speech (first token -> first audio)": ("llm_first_token_ms", "tts_first_audio_ms"),
    }
    for label, (a, b) in stages.items():
        vals = [max(0, t[b] - t[a]) for t in turns if t[a] is not None and t[b] is not None]
        if vals:
            print(f"{label:55s} avg {sum(vals) / len(vals):6.0f} ms  (n={len(vals)})")

    print("\nper turn (ms):  total | stt | llm | tts")
    for t in turns:
        s, f, l, a = t["user_stopped_ms"], t["stt_final_ms"], t["llm_first_token_ms"], t["tts_first_audio_ms"]
        parts = [max(0, y - x) if x is not None and y is not None else None for x, y in ((s, f), (f, l), (l, a))]
        print(f"  turn {t['turn']:2d}  {a - s:5d} | {parts[0]} | {parts[1]} | {parts[2]}" + ("  (interrupted)" if t["interrupted"] else ""))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "latency.jsonl")
