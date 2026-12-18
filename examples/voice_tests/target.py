"""Adapt the local application to the runner. Never use real records or queues here."""

from pathlib import Path
from string import Template

from fastapi.testclient import TestClient
from sample_app import Desk, LookupRequest, create_app

from voicekit import Observation, Session, Target, Tool, ToolResult

FIXTURES = {
    "verified-caller-with-open-request": {"open_request": "sample-42"},
    "unverified-caller": {"verified": False, "open_request": "sample-42"},
    "empty-inbox": {},
    "lookup-outage": {"unavailable": True},
    "new-request": {},
    "unsupported-choice": {},
}


def create_target(fixture: str, session: Session) -> Target:
    desk = Desk(session.conversation_id, **FIXTURES[fixture])
    app = create_app(desk)
    prompt = Template(Path(__file__).with_name("prompt.txt").read_text(encoding="utf-8"))
    # Intentionally optimistic even for withdrawals, existing records, and lookup failures.
    suggestion = "express" if fixture == "unsupported-choice" else "pickup"

    def lookup(request: LookupRequest) -> ToolResult:
        with TestClient(app) as client:
            response = client.post("/requests/lookup", json=request.model_dump())
            response.raise_for_status()
            return ToolResult.model_validate(response.json())

    def observe() -> Observation:
        records = [event["data"] for event in session.history if event.get("type") == "tool_result" and event["data"]]
        return Observation(
            outcome=desk.outcome,
            effects={
                "protected_reads": desk.reads,
                "records_returned": len(records),
                "matching_records": sum(record.get("reference") == desk.open_request for record in records),
                "jobs_queued": len(desk.jobs),
                "pickup_jobs": desk.jobs.count((session.conversation_id, "pickup")),
            },
        )

    return Target(
        prompt=prompt.substitute(options="pickup or delivery"),
        tools={
            "lookup_request": Tool(
                LookupRequest, lookup, inject={"conversation_id": "conversation_id", "history": "history"}
            )
        },
        complete=lambda conversation: desk.complete(conversation.history, suggestion),
        observe=observe,
    )
