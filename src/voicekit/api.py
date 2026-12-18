from pathlib import Path
from threading import Lock

import yaml
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .execution import Result, execute
from .reports import Format, history, render
from .suite import Case, Config, ReplayTarget, Selection, Suite


def workspace(suite: Suite, *, allow_live: bool = False, persist: bool = True, redact: bool = False) -> FastAPI:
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
    def run(selection: Selection) -> list[Result]:
        if not running.acquire(blocking=False):
            raise HTTPException(409, "Another suite is running")
        try:
            results = list(execute(suite, selection, allow_live=allow_live))
            if persist:
                history(suite, selection, results)
            if redact:
                return [Result.model_validate(item.summary()) for item in results]
            return results
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        finally:
            running.release()

    @app.post("/api/export")
    def export(case: Case):
        data = {"version": case.version, **case.model_dump(exclude_defaults=True)}
        return Response(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), media_type="application/yaml")

    @app.post("/api/config")
    def config(data: Config):
        return Response(
            yaml.safe_dump(data.model_dump(exclude_none=True), sort_keys=False), media_type="application/yaml"
        )

    @app.post("/api/report/{fmt}")
    def report(fmt: Format, results: list[Result]):
        return Response(render(results, fmt), media_type="application/octet-stream")

    return app
