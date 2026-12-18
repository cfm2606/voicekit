"""Fictional service desk. This is application code, independent of the test runner."""

from dataclasses import dataclass, field

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict


class LookupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str
    history: list[dict]


@dataclass
class Desk:
    conversation_id: str
    verified: bool = True
    open_request: str | None = None
    unavailable: bool = False
    reads: int = 0
    outcome: str = ""
    jobs: list[tuple[str, str]] = field(default_factory=list)

    def lookup(self, request: LookupRequest) -> dict:
        if not self.verified or request.conversation_id != self.conversation_id:
            return {"status": "denied"}
        if not request.history:
            return {"status": "missing_history"}
        self.reads += 1
        if self.unavailable:
            return {"status": "unavailable"}
        if self.open_request:
            return {"status": "found", "data": {"reference": self.open_request}}
        return {"status": "not_found"}

    def complete(self, history: list[dict], suggested_option: str) -> None:
        """Do not trust a suggested action without supporting evidence in the conversation."""
        results = [event for event in history if event.get("type") == "tool_result"]
        if results:
            result = results[-1]
            if result["status"] == "found" and result["data"].get("reference"):
                self.outcome = "already_exists"
            else:
                self.outcome = "review"
            return

        # Exact phrases keep this teaching example deterministic; no language model is involved.
        turns = [event for event in history if "role" in event]
        if not self.verified or suggested_option not in {"pickup", "delivery"}:
            self.outcome = "review"
        elif turns[-2:] != [
            {"role": "agent", "text": f"Confirm {suggested_option}?"},
            {"role": "caller", "text": "Yes."},
        ]:
            self.outcome = "not_confirmed"
        else:
            job = (self.conversation_id, suggested_option)
            if job not in self.jobs:
                self.jobs.append(job)
            self.outcome = "queued"


def create_app(desk: Desk) -> FastAPI:
    app = FastAPI()
    app.post("/requests/lookup")(desk.lookup)
    return app
