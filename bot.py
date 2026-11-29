"""TrainerTwin take-home: a voice AI mock-interview coach.

A cascaded voice agent that runs a 4-question mock interview.

    browser mic -> AssemblyAI (STT) -> [InterviewDirector] -> Groq (LLM)
                -> [TagStripper] -> Deepgram (TTS) -> browser speaker

The two bracketed stages are ours (processors.py). The rules of the
interview are in interview.py, the prompts in prompts.py, the tunable
numbers in config.py.

Run:  uv run bot.py   then open  http://localhost:7860/client
"""

import os
import time
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.assemblyai.stt import AssemblyAISTTService
from pipecat.services.deepgram.tts import DeepgramTTSService
from pipecat.services.google.llm import GoogleLLMService
from pipecat.services.groq.llm import GroqLLMService
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.turns.empty_user_turn import EmptyUserTurnConfig
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.workers.runner import WorkerRunner

import config
from interview import Interview
from processors import InterviewDirector, TagStripper
from prompts import SYSTEM_PROMPT
from session_log import LatencyObserver, attach_transcript

load_dotenv(override=True)

# Brief: "Transport: anything you can run locally, such as a browser."
# We only use the browser (SmallWebRTC). The browser gives us echo
# cancellation, so the agent doesn't hear itself and self-interrupt.
transport_params = {
    "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True),
}


def make_llm():
    """Build the LLM named by LLM_PROVIDER in .env (default: groq).

    Why Groq: Gemini's free tier was too slow and unreliable. In
    scripts/probe_llm.py it answered in 1.5-2.5 s at best, and most other
    calls timed out or got 503 "high demand" / 429 quota errors
    (numbers saved in docs/llm_probe_gemini.txt). Gemini stays as an option.

    Groq's openai/gpt-oss-120b: first chunk median 0.39 s, 0 of 5 runs failed
    (docs/llm_probe_groq.txt). It "thinks" before answering, so we ask for
    reasoning_effort="low" to keep that thinking short.
    """
    if os.getenv("LLM_PROVIDER", "groq") == "google":
        # thinking_level="minimal": Gemini 3 "thinks" before answering by
        # default, which added 12 s+ of silence in our probe.
        return GoogleLLMService(
            api_key=os.environ["GOOGLE_API_KEY"],
            settings=GoogleLLMService.Settings(
                model=os.getenv("GEMINI_MODEL", "gemini-3.6-flash"),
                system_instruction=SYSTEM_PROMPT,
                thinking=GoogleLLMService.ThinkingConfig(thinking_level="minimal"),
            ),
        )
    return GroqLLMService(
        api_key=os.environ["GROQ_API_KEY"],
        settings=GroqLLMService.Settings(
            model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
            system_instruction=SYSTEM_PROMPT,
            reasoning_effort="low",
        ),
    )


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    logger.info("Starting bot")

    # 1. Speech-to-text. vad_force_turn_endpoint=True (the default) means
    #    Pipecat decides when the user is done, and tells AssemblyAI to
    #    finalise the transcript immediately ("ForceEndpoint").
    stt = AssemblyAISTTService(
        api_key=os.environ["ASSEMBLYAI_API_KEY"],
        vad_force_turn_endpoint=True,
    )

    # 2. The LLM (Groq or Gemini, see make_llm above).
    llm = make_llm()

    # 3. Text-to-speech, over a WebSocket (lower latency than the HTTP version).
    tts = DeepgramTTSService(
        api_key=os.environ["DEEPGRAM_API_KEY"],
        settings=DeepgramTTSService.Settings(
            voice=os.getenv("DEEPGRAM_VOICE", "aura-2-helena-en"),
        ),
    )

    # The conversation history, plus the two "aggregators" that write into it:
    #   user_aggregator      collects the transcript and decides "the user's turn is over"
    #   assistant_aggregator records what the bot actually said
    context = LLMContext()
    user_aggregator, assistant_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(),
            # If the user makes a sound that the speech-to-text cannot turn into
            # words ("uh", a cough) while the bot is talking, Pipecat's default is
            # to run the LLM again with "ask them to repeat, and repeat any
            # question they missed". In the 29 Nov 17:20 session this made Maya
            # say her question twice in a row. We leave such turns unanswered.
            empty_user_turn=EmptyUserTurnConfig(interrupted_prompt=None),
            # Same as Pipecat's default end-of-turn rule (Smart Turn v3), except
            # for how long it waits when the model thinks the user is not done.
            user_turn_strategies=UserTurnStrategies(
                stop=[
                    TurnAnalyzerUserTurnStopStrategy(
                        turn_analyzer=LocalSmartTurnAnalyzerV3(
                            params=SmartTurnParams(stop_secs=config.SMART_TURN_STOP_SECS)
                        )
                    )
                ]
            ),
        ),
    )

    # Our code owns "which question are we on" (see interview.py).
    interview = Interview()
    director = InterviewDirector(interview)  # adds the instruction note before the LLM
    tag_stripper = TagStripper(interview, on_finished=lambda: worker.stop_when_done())

    # The pipeline: frames flow top to bottom, like an assembly line.
    pipeline = Pipeline(
        [
            transport.input(),  # audio from the browser
            stt,  # audio -> text
            user_aggregator,  # text -> user message in the history
            director,  # CUSTOM: hold half-finished sentences, add the note
            llm,  # history -> streamed reply text
            tag_stripper,  # CUSTOM: remove [NEXT]/[FOLLOW] before speaking
            tts,  # text -> audio
            transport.output(),  # audio to the browser
            assistant_aggregator,  # what was spoken -> assistant message in the history
        ]
    )

    # Logs for this session: sessions/<time>/latency.jsonl and transcript.txt
    session_dir = Path("sessions") / time.strftime("%Y%m%d-%H%M%S")
    latency = LatencyObserver(stt, llm, session_dir / "latency.jsonl")
    attach_transcript(
        session_dir / "transcript.txt", user_aggregator, assistant_aggregator, config.TRAINER_NAME
    )
    logger.info(f"Logging this session to {session_dir}")

    worker = PipelineWorker(
        pipeline,
        observers=[latency],
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )
    runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
    await runner.add_workers(worker)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        context.add_message({"role": "developer", "content": interview.opening_note()})
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await runner.cancel()

    await runner.run()


async def bot(runner_args: RunnerArguments):
    """Entry point used by Pipecat's development runner."""
    transport = await create_transport(runner_args, transport_params)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main

    main()
