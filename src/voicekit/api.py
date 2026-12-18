from pathlib import Path
from threading import Lock

import yaml
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .execution import Result, execute
from .models import Name, Report, ScenarioId
from .project import Project
from .suite import Case, HostedTarget, Selection, Suite


def workspace(suite: Suite, *, allow_live: bool = False) -> FastAPI:
    """A local, read-only suite snapshot. No arbitrary paths, credentials or URLs from the browser."""
    app = FastAPI(title="VoiceKit", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    assets = Path(__file__).with_name("web")
    app.mount("/assets", StaticFiles(directory=assets))
    running = Lock()

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if request.method == "POST" and (
            request.headers.get("x-voicekit") != "workspace"
            or request.headers.get("origin", str(request.base_url).rstrip("/")) != str(request.base_url).rstrip("/")
        ):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response

    @app.get("/")
    def home():
        return FileResponse(assets / "index.html")

    @app.get("/api/suite")
    def catalog():
        return {
            "name": suite.config.name,
            "live": allow_live,
            "repetitions": suite.config.defaults.repetitions,
            "environments": {
                name: {
                    "provider": target.provider,
                    "routes": list(target.client_routes) if isinstance(target, HostedTarget) else [],
                }
                for name, target in suite.config.environments.items()
            },
            "scenarios": {
                name: case.model_dump(exclude={"tools", "dynamic_variables"}) for name, case in suite.cases.items()
            },
        }

    @app.post("/api/runs")
    def run(selection: Selection) -> list[Result]:
        if not running.acquire(blocking=False):
            raise HTTPException(409, "Another suite is running")
        try:
            return list(execute(suite, selection, allow_live=allow_live))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        finally:
            running.release()

    @app.post("/api/export")
    def export(case: Case):
        data = case.model_dump(exclude_defaults=True)
        return Response(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), media_type="application/yaml")

    return app


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    scenario_id: ScenarioId


def create_app(directory: str | Path = "voice_tests") -> FastAPI:
    project = Project(directory)
    app = FastAPI(title="VoiceKit · Offline replay")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"detail": "Expected only a valid scenario_id"})

    @app.get("/scenarios")
    def scenarios(agent: Name | None = None) -> list[str]:
        return list(project.for_agent(agent) if agent else project.scenarios)

    @app.post("/agents/{agent}/runs", responses={500: {"model": list[Report]}})
    def run_agent(agent: Name, response: Response) -> list[Report]:
        """Replay an agent's cases in order. Each case has its own isolated worker."""
        names = project.for_agent(agent)
        if not names:
            raise HTTPException(status_code=404, detail="Unknown agent")
        reports = [project.run(name) for name in names]
        if any(report.status == "error" for report in reports):
            response.status_code = 500
        return reports

    @app.post("/runs", responses={500: {"model": Report}})
    def run_case(body: RunRequest, response: Response) -> Report:
        """Run one registered case. A completed run can pass or fail; check status."""
        if body.scenario_id not in project.scenarios:
            raise HTTPException(status_code=404, detail="Unknown scenario")
        report = project.run(body.scenario_id)
        if report.status == "error":
            response.status_code = 500
        return report

    return app
