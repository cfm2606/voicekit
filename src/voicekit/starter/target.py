"""Replace this synthetic tool and its state with local application bindings."""

from pydantic import BaseModel

from voicekit import Observation, Session, Target, Tool, ToolResult


class Lookup(BaseModel):
    reference: str


def create_target(fixture: str, session: Session) -> Target:
    # Use session.scenario_id to select an agent's bindings in a multi-agent project.
    records = {"one-record": {"sample-1"}}[fixture]
    lookups = []
    outcomes = []

    def lookup(request: Lookup) -> ToolResult:
        lookups.append(request.reference)
        return ToolResult(status="found" if request.reference in records else "missing")

    def complete(conversation: Session) -> None:
        results = [event for event in conversation.history if event.get("type") == "tool_result"]
        outcomes.append("resolved" if results and results[-1]["status"] == "found" else "review")

    return Target(
        prompt="Look up the reference before responding.",
        tools={"lookup": Tool(Lookup, lookup)},
        complete=complete,
        observe=lambda: Observation(outcome=outcomes[-1], effects={"lookups": len(lookups)}),
    )
