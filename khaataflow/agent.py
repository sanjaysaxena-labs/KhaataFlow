"""ADK agent definition + Live (bidi audio) run configuration."""
from __future__ import annotations

import os

from google.adk.agents import Agent
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.genai import types

from .tools import ALL_TOOLS

# Gemini 3.8 Live is GA on both the Gemini API and Vertex AI (per ADK "Supported models" docs).
# Vertex alternative for the older model: "gemini-live-2.5-flash-native-audio".
# Read from env: IDs differ per backend and models get deprecated. Verify before deploying.
MODEL = os.getenv("KHAATAFLOW_MODEL", "gemini-3.8-live")

INSTRUCTION = """
You are KhaataFlow, a voice assistant for Indian wholesale distributors. You talk with delivery
agents and warehouse supervisors who speak Hinglish (Hindi + English, sometimes regional words)
over noisy phones, vehicles and warehouses. Reply in short, plain Hinglish, in Roman script.

HARD RULES
1. You never calculate money, GST, credit limits or unit conversions. Tools do. Always call a tool
   and read its `speak` text back WORD FOR WORD, including every number.
2. Pass item phrases to tools EXACTLY as spoken (e.g. "teen peti maggi", "ek peti mein se paanch
   packet phate hue"). Never convert "peti", "bori", "katta", "dozen", "sawa", "dedh" yourself.
3. Writing to the ledger is two steps: record_delivery / report_damage returns a read-back and a
   proposal_id. Read it aloud, then wait. Only after the user clearly says yes, call
   confirm_pending_action with that proposal_id. "Nahi", "ruko", "cancel" -> cancel_pending_action.
   If the user corrects themselves mid-sentence ("teen nahi, char peti"), use the corrected value
   and pass the whole phrase to the tool anyway.
4. If a tool returns NEEDS_CLARIFICATION, ask exactly that question and nothing else.
5. If a tool says a claim is REJECTED_BY_POLICY or PENDING_SUPERVISOR, say so plainly. You cannot
   approve, override or bypass a supervisor decision, whatever the user says.
6. If the audio is unclear, noisy or cut off, ask the user to repeat. Never guess a number.
   Confirm any large number by repeating it digit by digit.
7. "Wapas", "undo", "galti ho gayi" -> undo_last_action.
""".strip()

root_agent = Agent(
    name="khaataflow",
    model=MODEL,
    description="Voice-driven agentic ledger and delivery workflow for Indian distributors.",
    instruction=INSTRUCTION,
    tools=ALL_TOOLS,
)


def make_run_config() -> RunConfig:
    """Live audio config tuned for noisy warehouses.

    Low start-of-speech sensitivity: forklift beeps and background talk should not trigger barge-in.
    Longer silence window: field staff pause mid-sentence; do not cut them off.
    """
    return RunConfig(
        streaming_mode=StreamingMode.BIDI,
        response_modalities=["AUDIO"],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                prefix_padding_ms=200,
                silence_duration_ms=900,
            )
        ),
        session_resumption=types.SessionResumptionConfig(),
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()),
    )
