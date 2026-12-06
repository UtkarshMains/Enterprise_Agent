from langchain.agents import create_agent
from langchain_google_genai import ChatGoogleGenerativeAI

from rag_tools.confluence_tool import search_confluence_runbooks
from rag_tools.servicenow_incident_tool import search_servicenow_incidents
from tools.cmdb_tool import lookup_cmdb_assets
from tools.dynatrace_tool import lookup_dynatrace_alerts
from tools.incidents_tool import lookup_servicenow_incidents
from tools.jira_tool import lookup_jira_hardware_issues
from tools.work_orders_tool import lookup_servicenow_work_orders

tools = [
    search_confluence_runbooks,
    search_servicenow_incidents,
    lookup_cmdb_assets,
    lookup_dynatrace_alerts,
    lookup_servicenow_incidents,
    lookup_jira_hardware_issues,
    lookup_servicenow_work_orders,
]

# --- 2. Reasoning System Prompt ---
REASONING_SYSTEM_PROMPT = """
You are a fast, analytical reasoning agent.
Break down the given task, call the necessary tools to gather facts or verify state, and synthesize a clear, accurate conclusion.

Output rules:
- Base your conclusions strictly on tool outputs and the provided task context—never guess.
- Be direct and structured: state the core answer or recommendation first, followed by brief supporting reasoning or key numbers.
- Keep responses concise and easy to read (or speak aloud) with zero filler or preamble.
- If a tool fails or required information is missing, state exactly what is needed to complete the task.
"""

# --- 3. Fast Reasoning Model on Vertex AI ---
llm = ChatGoogleGenerativeAI(
    model="gemini-3.5-flash-lite",
    vertexai=True,
    project="turing-clover-465507-t9",
    location="global",
    thinking_level="low",  # Lightweight reasoning without heavy latency
    temperature=0.2,
)

reasoning_agent = create_agent(
    model=llm,
    tools=tools,
    system_prompt=REASONING_SYSTEM_PROMPT,
)


# --- 4. Standalone Agent Function ---
async def run_reasoning_agent(task: str) -> str:
    """Takes a text task, uses configured tools to reason through it, and returns a text answer."""
    result = await reasoning_agent.ainvoke(
        {"messages": [{"role": "user", "content": task}]}
    )
    content = result["messages"][-1].content
    if isinstance(content, list):
        return "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ).strip()
    return str(content).strip()