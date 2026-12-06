from typing import Any, Awaitable, Callable, Literal, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph

from agents.live_action_agent import run_live_action_agent
from agents.orchestrator_agent import (
    run_orchestrator_agent,
    run_orchestrator_followup,
)
from agents.reasoning_agent import run_reasoning_agent

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]


class AudioGraphState(TypedDict):
    raw_audio: bytes
    sample_rate: int
    event_callback: EventCallback | None
    user_transcript: NotRequired[str]
    next_agent: NotRequired[Literal["reasoning_agent", "live_action_agent", "none"]]
    task_summary: NotRequired[str]
    extracted_params: NotRequired[dict[str, Any]]
    orchestrator_audio: NotRequired[bytes]
    orchestrator_transcript: NotRequired[str]
    agent_output: NotRequired[str]
    final_orchestrator_audio: NotRequired[bytes]
    final_orchestrator_transcript: NotRequired[str]


async def orchestrator_node(state: AudioGraphState) -> dict[str, Any]:
    return await run_orchestrator_agent(
        raw_audio=state["raw_audio"],
        sample_rate=state.get("sample_rate", 16000),
        on_event=state.get("event_callback"),
    )


def route_after_orchestrator(
    state: AudioGraphState,
) -> Literal["reasoning_agent", "live_action_agent", "none"]:
    next_agent = state.get("next_agent", "none")
    if next_agent not in {"reasoning_agent", "live_action_agent", "none"}:
        raise ValueError(f"Unsupported orchestrator route: {next_agent}")
    return next_agent


async def reasoning_node(state: AudioGraphState) -> dict[str, str]:
    task = state.get("task_summary", "").strip()
    if not task:
        raise ValueError("The orchestrator selected reasoning_agent without a task_summary.")
    return {"agent_output": await run_reasoning_agent(task)}


async def live_action_node(state: AudioGraphState) -> dict[str, str]:
    task = state.get("task_summary", "").strip()
    if not task:
        raise ValueError("The orchestrator selected live_action_agent without a task_summary.")
    return {
        "agent_output": await run_live_action_agent(
            task,
            params=state.get("extracted_params"),
        )
    }


async def final_response_node(state: AudioGraphState) -> dict[str, Any]:
    agent_output = state.get("agent_output", "").strip()
    if not agent_output:
        raise ValueError("The downstream agent returned no output to present.")

    final_response = await run_orchestrator_followup(
        agent_output,
        on_event=state.get("event_callback"),
    )
    initial_transcript = state.get("orchestrator_transcript", "")
    final_transcript = final_response["orchestrator_transcript"]
    transcripts = [text for text in (initial_transcript, final_transcript) if text]

    return {
        "final_orchestrator_audio": final_response["orchestrator_audio"],
        "final_orchestrator_transcript": final_transcript,
        "orchestrator_audio": (
            state.get("orchestrator_audio", b"")
            + final_response["orchestrator_audio"]
        ),
        "orchestrator_transcript": " ".join(transcripts),
    }


workflow = StateGraph(AudioGraphState)
workflow.add_node("orchestrator", orchestrator_node)
workflow.add_node("reasoning_agent", reasoning_node)
workflow.add_node("live_action_agent", live_action_node)
workflow.add_node("final_response", final_response_node)
workflow.add_edge(START, "orchestrator")
workflow.add_conditional_edges(
    "orchestrator",
    route_after_orchestrator,
    {
        "reasoning_agent": "reasoning_agent",
        "live_action_agent": "live_action_agent",
        "none": END,
    },
)
workflow.add_edge("reasoning_agent", "final_response")
workflow.add_edge("live_action_agent", "final_response")

audio_graph = workflow.compile()


async def run_audio_graph(
    raw_audio: bytes,
    sample_rate: int = 16000,
    on_event: EventCallback | None = None,
) -> dict[str, Any]:
    """Run orchestration, optional specialist routing, and final voice response."""
    if not raw_audio:
        raise ValueError("raw_audio cannot be empty.")
    if sample_rate <= 0:
        raise ValueError("sample_rate must be a positive integer.")

    return await audio_graph.ainvoke(
        {
            "raw_audio": raw_audio,
            "sample_rate": sample_rate,
            "event_callback": on_event,
        }
    )