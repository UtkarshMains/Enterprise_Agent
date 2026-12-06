import base64
import json
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from graph import run_audio_graph

app = FastAPI(title="CoMind Voice Agent")
MAX_AUDIO_BYTES = 25 * 1024 * 1024


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket("/ws/audio")
async def audio_websocket(websocket: WebSocket) -> None:
    """Receive PCM16 audio and stream transcript/audio events back over WebSocket.

    Protocol: send {"type":"start","sample_rate":16000}, binary PCM16 mono
    frames, then {"type":"end"}. Audio output chunks are base64 in JSON events.
    """
    await websocket.accept()

    try:
        start_message = json.loads(await websocket.receive_text())
    except (WebSocketDisconnect, json.JSONDecodeError):
        return

    if not isinstance(start_message, dict):
        await websocket.send_json(
            {"type": "error", "message": "The first message must be a JSON start command."}
        )
        await websocket.close(code=1008)
        return

    sample_rate = start_message.get("sample_rate", 16000)
    if (
        start_message.get("type") != "start"
        or not isinstance(sample_rate, int)
        or isinstance(sample_rate, bool)
        or sample_rate <= 0
    ):
        await websocket.send_json(
            {"type": "error", "message": "Start with JSON {type: 'start', sample_rate: 16000}."}
        )
        await websocket.close(code=1008)
        return

    audio_chunks: list[bytes] = []
    total_audio_bytes = 0
    while True:
        try:
            message = await websocket.receive()
        except WebSocketDisconnect:
            return

        if message["type"] == "websocket.disconnect":
            return

        audio_frame = message.get("bytes")
        if audio_frame is not None:
            audio_chunks.append(audio_frame)
            total_audio_bytes += len(audio_frame)
            if total_audio_bytes > MAX_AUDIO_BYTES:
                await websocket.send_json(
                    {"type": "error", "message": "Audio exceeds the 25 MiB request limit."}
                )
                await websocket.close(code=1009)
                return
            continue

        text_frame = message.get("text")
        if text_frame is None:
            continue
        try:
            command = json.loads(text_frame)
        except json.JSONDecodeError:
            await websocket.send_json(
                {"type": "error", "message": "Expected a JSON end command or binary PCM audio."}
            )
            await websocket.close(code=1003)
            return

        if isinstance(command, dict) and command.get("type") == "end":
            break
        await websocket.send_json(
            {"type": "error", "message": "Only the JSON command {type: 'end'} is valid after start."}
        )
        await websocket.close(code=1008)
        return

    if total_audio_bytes == 0:
        await websocket.send_json({"type": "error", "message": "No audio frames were received."})
        await websocket.close(code=1008)
        return
    if total_audio_bytes % 2:
        await websocket.send_json(
            {"type": "error", "message": "PCM16 audio must contain an even number of bytes."}
        )
        await websocket.close(code=1008)
        return

    async def stream_event(event: dict[str, Any]) -> None:
        event_type = event["type"]
        if event_type == "orchestrator_audio":
            await websocket.send_json(
                {
                    "type": event_type,
                    "stage": event["stage"],
                    "orchestrator_audio": base64.b64encode(event["audio"]).decode("ascii"),
                    "mime_type": event.get("mime_type"),
                }
            )
            return

        await websocket.send_json(
            {
                "type": event_type,
                "stage": event["stage"],
                event_type: event["text"],
            }
        )

    result = await run_audio_graph(
        raw_audio=b"".join(audio_chunks),
        sample_rate=sample_rate,
        on_event=stream_event,
    )
    await websocket.send_json(
        {
            "type": "complete",
            "user_transcript": result.get("user_transcript", ""),
            "next_agent": result.get("next_agent", "none"),
            "task_summary": result.get("task_summary", ""),
            "extracted_params": result.get("extracted_params", {}),
            "agent_output": result.get("agent_output"),
            "orchestrator_transcript": result.get("orchestrator_transcript", ""),
            "orchestrator_audio": {
                "streamed": True,
                "encoding": "base64",
                "total_bytes": len(result.get("orchestrator_audio", b"")),
            },
        }
    )
    await websocket.close()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000)