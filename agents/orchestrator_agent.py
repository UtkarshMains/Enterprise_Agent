import json
from typing import Any, Awaitable, Callable, Literal, Optional
from google import genai
from google.genai import types

# --- 1. Vertex AI Client ---
gemini_client = genai.Client(
    vertexai=True,
    project="turing-clover-465507-t9",
    location="us-central1",
)

MODEL_ID = "gemini-3.8-live"

# --- 2. Non-Blocking Routing Tool ---
# NON_BLOCKING lets Gemini emit the routing decision AND speak immediately.
ROUTE_TO_AGENT_TOOL = types.FunctionDeclaration(
    name="route_to_agent",
    description=(
        "Routes the user's request to a specialized downstream agent. "
        "Do NOT call this for simple greetings, small talk, or clarifications."
    ),
    behavior=types.Behavior.NON_BLOCKING,
    parameters=types.Schema(
        type=types.Type.OBJECT,
        properties={
            "target_agent": types.Schema(
                type=types.Type.STRING,
                enum=["reasoning_agent", "live_action_agent"],
                description=(
                    "Use 'reasoning_agent' for analysis, complex Q&A, planning, "
                    "troubleshooting, or knowledge lookups. "
                    "Use 'live_action_agent' for executing actions, calling external "
                    "APIs, updating records, or triggering live workflows."
                ),
            ),
            "task_summary": types.Schema(
                type=types.Type.STRING,
                description="Concise summary of what the target agent must do.",
            ),
            "extracted_params": types.Schema(
                type=types.Type.STRING,
                description="Optional JSON string of key entities or IDs mentioned.",
            ),
        },
        required=["target_agent", "task_summary"],
    ),
)

ORCHESTRATOR_SYSTEM_PROMPT = """
You are a fast, engaging real-time voice orchestrator.
Listen to the user's audio and do two things immediately:

1. Decide whether a specialized agent is needed:
   - Simple greeting, chitchat, or unclear request: reply warmly in 1 short sentence. Do NOT call `route_to_agent`.
   - Deep analysis, knowledge lookup, or multi-step reasoning: call `route_to_agent` with `target_agent="reasoning_agent"`.
   - Real-time action, API update, or live task execution do not use it for look ups: call `route_to_agent` with `target_agent="live_action_agent"`.

2. Speak immediately to keep the user engaged:
   - Keep spoken acknowledgments under 1-2 short sentences (e.g., "Got it, let me check that for you right now" or "On it—running that action now, give me a second").
   - Never wait silently; always speak naturally right away.
"""


# --- 3. Standalone Orchestrator Agent Function ---
async def run_orchestrator_agent(
    raw_audio: bytes,
    sample_rate: int = 16000,
    on_audio_chunk: Optional[Callable[[bytes], Awaitable[None]]] = None,
    on_event: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
) -> dict[str, Any]:
    """
    Streams raw 16-bit PCM audio to Gemini 3.8 Live on Vertex AI,
    streams back immediate spoken engagement via `on_audio_chunk`,
    and returns the routing decision + transcripts.
    """
    if not raw_audio:
        raise ValueError("raw_audio cannot be empty.")

    live_config = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        output_audio_transcription=types.AudioTranscriptionConfig(),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        system_instruction=ORCHESTRATOR_SYSTEM_PROMPT,
        tools=[types.Tool(function_declarations=[ROUTE_TO_AGENT_TOOL])],
    )

    next_agent: Literal["reasoning_agent", "live_action_agent", "none"] = "none"
    task_summary = ""
    extracted_params: dict[str, Any] = {}
    user_transcript_parts: list[str] = []
    model_transcript_parts: list[str] = []
    audio_chunks: list[bytes] = []

    async with gemini_client.aio.live.connect(
        model=MODEL_ID,
        config=live_config,
    ) as session:
        # Stream raw audio in ~100 ms chunks (16 kHz * 2 bytes * 0.1s = 3200 bytes)
        chunk_size = int(sample_rate * 2 * 0.1)
        for i in range(0, len(raw_audio), chunk_size):
            await session.send_realtime_input(
                audio=types.Blob(
                    data=raw_audio[i : i + chunk_size],
                    mime_type=f"audio/pcm;rate={sample_rate}",
                )
            )

        # Signal end-of-speech immediately to skip server-side silence wait
        await session.send_realtime_input(audio_stream_end=True)

        async for response in session.receive():
            # A) Capture non-blocking routing decision
            if response.tool_call and response.tool_call.function_calls:
                tool_responses = []
                for fc in response.tool_call.function_calls:
                    if fc.name == "route_to_agent":
                        args = fc.args or {}
                        next_agent = args.get("target_agent", "none")
                        task_summary = args.get("task_summary", "")

                        raw_params = args.get("extracted_params")
                        if raw_params:
                            try:
                                parsed = json.loads(raw_params)
                                extracted_params = (
                                    parsed if isinstance(parsed, dict) else {"value": parsed}
                                )
                            except json.JSONDecodeError:
                                extracted_params = {"raw": raw_params}

                        tool_responses.append(
                            types.FunctionResponse(
                                id=fc.id,
                                name=fc.name,
                                response={"status": "dispatched"},
                                scheduling=types.FunctionResponseScheduling.SILENT,
                            )
                        )

                if tool_responses:
                    await session.send_tool_response(function_responses=tool_responses)

            # B) Capture speech output + live transcripts
            server_content = response.server_content
            if not server_content:
                continue

            if server_content.input_transcription and server_content.input_transcription.text:
                transcript = server_content.input_transcription.text
                user_transcript_parts.append(transcript)
                if on_event:
                    await on_event(
                        {
                            "type": "user_transcript",
                            "stage": "router",
                            "text": transcript,
                        }
                    )

            if server_content.output_transcription and server_content.output_transcription.text:
                transcript = server_content.output_transcription.text
                model_transcript_parts.append(transcript)
                if on_event:
                    await on_event(
                        {
                            "type": "orchestrator_transcript",
                            "stage": "router",
                            "text": transcript,
                        }
                    )

            model_turn = server_content.model_turn
            if model_turn and model_turn.parts:
                for part in model_turn.parts:
                    if part.inline_data and part.inline_data.data:
                        pcm_chunk = part.inline_data.data
                        audio_chunks.append(pcm_chunk)
                        if on_audio_chunk:
                            await on_audio_chunk(pcm_chunk)
                        if on_event:
                            await on_event(
                                {
                                    "type": "orchestrator_audio",
                                    "stage": "router",
                                    "audio": pcm_chunk,
                                    "mime_type": part.inline_data.mime_type,
                                }
                            )

            if server_content.turn_complete:
                break

    return {
        "user_transcript": "".join(user_transcript_parts).strip(),
        "next_agent": next_agent,
        "task_summary": task_summary,
        "extracted_params": extracted_params,
        "orchestrator_audio": b"".join(audio_chunks),
        "orchestrator_transcript": "".join(model_transcript_parts).strip(),
    }


FINAL_RESPONSE_SYSTEM_PROMPT = """
You are the voice response stage for a field operations assistant.
Turn the specialist agent's result into a concise spoken response.
Use only the supplied result; do not invent facts or claim unperformed actions.
Do not route to another agent.
"""


async def run_orchestrator_followup(
    agent_output: str,
    on_event: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
) -> dict[str, Any]:
    """Speak a specialist agent's result and stream its transcript and audio."""
    live_config = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        output_audio_transcription=types.AudioTranscriptionConfig(),
        system_instruction=FINAL_RESPONSE_SYSTEM_PROMPT,
    )
    transcript_parts: list[str] = []
    audio_chunks: list[bytes] = []

    async with gemini_client.aio.live.connect(
        model=MODEL_ID,
        config=live_config,
    ) as session:
        await session.send_client_content(
            turns=types.Content(
                role="user",
                parts=[types.Part(text=f"Specialist result:\n{agent_output}")],
            )
        )

        async for response in session.receive():
            server_content = response.server_content
            if not server_content:
                continue

            if server_content.output_transcription and server_content.output_transcription.text:
                transcript = server_content.output_transcription.text
                transcript_parts.append(transcript)
                if on_event:
                    await on_event(
                        {
                            "type": "orchestrator_transcript",
                            "stage": "final",
                            "text": transcript,
                        }
                    )

            model_turn = server_content.model_turn
            if model_turn and model_turn.parts:
                for part in model_turn.parts:
                    if part.inline_data and part.inline_data.data:
                        pcm_chunk = part.inline_data.data
                        audio_chunks.append(pcm_chunk)
                        if on_event:
                            await on_event(
                                {
                                    "type": "orchestrator_audio",
                                    "stage": "final",
                                    "audio": pcm_chunk,
                                    "mime_type": part.inline_data.mime_type,
                                }
                            )

            if server_content.turn_complete:
                break

    return {
        "orchestrator_audio": b"".join(audio_chunks),
        "orchestrator_transcript": "".join(transcript_parts).strip(),
    }