from contextlib import contextmanager
from pathlib import Path
from threading import Lock

import yaml
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .execution import Result, execute
from .projects import NewAgent, Project, Projects, ScenarioImport, case_data, revision
from .reports import Format, history, render
from .suite import Case, Config, ReplayTarget, Selection, Suite


def workspace(
    source: Suite | Projects, *, allow_live: bool = False, persist: bool = True, redact: bool = False
) -> FastAPI:
    """Serve one read-only suite, or an explicitly opened local project library."""
    app = FastAPI(title="VoiceKit", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    assets = Path(__file__).with_name("web")
    app.mount("/assets", StaticFiles(directory=assets))
    running = Lock()

    @contextmanager
    def exclusive():
        if not running.acquire(blocking=False):
            raise HTTPException(409, "A run or edit is in progress. Try again shortly.")
        try:
            yield
        except FileExistsError:
            raise HTTPException(409, "That name is already in use. Choose another name.") from None
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except OSError:
            raise HTTPException(400, "Check the agent folder and its permissions.") from None
        finally:
            running.release()

    def selected(request: Request, *, check_revision: bool = True) -> Suite:
        params = request.query_params
        if isinstance(source, Suite):
            if "project" in params or "agent" in params:
                raise HTTPException(400, "This server is running a single suite")
            return source
        suite = source.load(params.get("project", ""), params.get("agent", ""))
        if check_revision and params.get("revision") != revision(suite):
            raise HTTPException(409, "Agent settings or scenarios changed. Refresh before continuing.")
        return suite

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

    @app.get("/api/projects")
    def projects():
        return source.catalog() if isinstance(source, Projects) else None

    if isinstance(source, Projects):
        library = source

        @app.post("/api/projects")
        def create_project(project: Project):
            with exclusive():
                return {"project": library.create_project(project)}

        @app.post("/api/agents")
        def create_agent(project: str, spec: NewAgent):
            with exclusive():
                return {"project": project, "agent": library.create_agent(project, spec)}

        @app.post("/api/scenario")
        def save_case(request: Request, case: Case, scenario: str | None = None):
            with exclusive():
                return {"scenario": library.save_case(selected(request), case, scenario)}

        @app.post("/api/scenarios/import")
        def import_scenarios(request: Request, batch: ScenarioImport):
            with exclusive():
                return library.import_scenarios(selected(request), batch)

        @app.post("/api/settings")
        def save_settings(request: Request, data: Config):
            with exclusive():
                library.save_config(selected(request), data)
                return {"saved": True}

    @app.get("/api/suite")
    def catalog(request: Request):
        with exclusive():
            suite = selected(request, check_revision=False)
        return {
            "revision": revision(suite) if suite.managed else None,
            "name": suite.config.name,
            "live": allow_live,
            "repetitions": suite.config.defaults.repetitions,
            "environments": {
                name: {
                    "provider": target.provider,
                    "routes": [] if isinstance(target, ReplayTarget) else list(target.client_routes),
                }
                for name, target in suite.config.environments.items()
            },
            "scenarios": {name: case.model_dump() for name, case in suite.cases.items()},
            "config": suite.config.model_dump(exclude_none=True),
            "history": history(suite) if persist else [],
            "redact": redact,
        }

    @app.post("/api/runs")
    def run(request: Request, selection: Selection) -> list[Result]:
        with exclusive():
            suite = selected(request)
            results = list(execute(suite, selection, allow_live=allow_live))
            if persist:
                history(suite, selection, results)
            if redact:
                return [Result.model_validate(item.summary()) for item in results]
            return results

    @app.post("/api/export")
    def export(case: Case):
        return Response(
            yaml.safe_dump(case_data(case), allow_unicode=True, sort_keys=False), media_type="application/yaml"
        )

    @app.post("/api/config")
    def config(data: Config):
        return Response(
            yaml.safe_dump(data.model_dump(exclude_none=True), sort_keys=False), media_type="application/yaml"
        )

    @app.post("/api/report/{fmt}")
    def report(fmt: Format, results: list[Result]):
        return Response(render(results, fmt), media_type="application/octet-stream")

    return app
