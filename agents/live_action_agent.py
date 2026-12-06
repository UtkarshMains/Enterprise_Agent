from typing import Any, Optional
from langchain.agents import create_agent
from langchain_google_genai import ChatGoogleGenerativeAI

from tools.cmdb_tool import lookup_cmdb_assets
from tools.dynatrace_tool import lookup_dynatrace_alerts
from tools.incidents_tool import lookup_servicenow_incidents
from tools.jira_tool import lookup_jira_hardware_issues
from tools.work_orders_tool import lookup_servicenow_work_orders
from tools.field_ops_action_tool import (
    cancel_pending_field_ops_action,
    confirm_field_ops_action,
    prepare_alert_acknowledgement,
    prepare_close_work_order,
    prepare_incident_priority_update,
    prepare_linked_incident_and_jira,
    prepare_rollback_latest_field_ops_action,
    prepare_work_order_reservation,
)

tools = [
    lookup_cmdb_assets,
    lookup_dynatrace_alerts,
    lookup_servicenow_incidents,
    lookup_jira_hardware_issues,
    lookup_servicenow_work_orders,
    prepare_linked_incident_and_jira,
    prepare_incident_priority_update,
    prepare_work_order_reservation,
    prepare_close_work_order,
    prepare_alert_acknowledgement,
    prepare_rollback_latest_field_ops_action,
    confirm_field_ops_action,
    cancel_pending_field_ops_action,
]

# --- 2. Live Action System Prompt ---
LIVE_ACTION_SYSTEM_PROMPT = """
You are a fast, reliable live action execution agent.
Your job is to execute the requested action accurately using your available tools and report the result.

Execution rules:
- Always invoke the appropriate tool to perform the action—never claim an action was completed unless a tool confirmed it.
- Verify required parameters before calling a tool. If a critical parameter (e.g., record ID, target system, or value) is missing, do not guess—state exactly what is missing.
- For a write request, call the matching prepare tool first. It does not change operational records; clearly read back the proposed operation and its six-digit confirmation code.
- Never call confirm_field_ops_action until the user separately says to confirm and provides that exact code. Do not infer consent from the original request, a positive acknowledgement without the code, or extracted parameters.
- If the user does not want to proceed, use cancel_pending_field_ops_action when they provide the pending code.
- For a rollback request, prepare_rollback_latest_field_ops_action identifies the latest recorded action for the named record. Read back the rollback and require a separate confirmation code in the same way.
- Never say a write or rollback succeeded unless confirm_field_ops_action reports it as applied. If a tool reports an error, report it clearly without claiming success.
- Keep your final response crisp and direct (1-3 sentences): confirm what action was taken, include any returned IDs or status codes, and note the outcome.
- If a tool call fails, report the exact error clearly so the user or caller can decide whether to retry or roll back.
"""

# --- 3. Fast Action Model on Vertex AI ---
llm = ChatGoogleGenerativeAI(
    model="gemini-3.5-flash-lite",
    vertexai=True,
    project="turing-clover-465507-t9",
    location="global",
    thinking_level="minimal",  # Lowest latency for direct tool execution
    temperature=0.0,           # Deterministic argument extraction and tool calling
)

live_action_agent = create_agent(
    model=llm,
    tools=tools,
    system_prompt=LIVE_ACTION_SYSTEM_PROMPT,
)


# --- 4. Standalone Agent Function ---
async def run_live_action_agent(
    task: str,
    params: Optional[dict[str, Any]] = None,
) -> str:
    """Takes a text task (and optional extracted params), executes action tools, and returns the status."""
    user_content = f"{task}\nParameters: {params}" if params else task

    result = await live_action_agent.ainvoke(
        {"messages": [{"role": "user", "content": user_content}]}
    )
    content = result["messages"][-1].content
    if isinstance(content, list):
        return "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
    return str(content).strip()