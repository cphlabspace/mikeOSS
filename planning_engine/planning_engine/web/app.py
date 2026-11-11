"""FastAPI application: JSON API under /api, single-page UI at /.

Security posture
- Optional HTTP Basic auth (users passed in by `plan serve`, from the
  PLAN_WEB_USERS environment variable). Every request is checked,
  including static files.
- State-changing requests must carry the X-Requested-With header, which
  a cross-site form or image tag cannot send — this blocks CSRF against
  browser-cached Basic credentials.
- Strict Content-Security-Policy; the UI builds DOM nodes and never
  injects HTML strings.
"""

from __future__ import annotations

import base64
import binascii
import logging
import secrets
from pathlib import Path
from typing import Optional

from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from ..ingest import IngestError
from .service import (ENUM_FILTERS, TEXT_FILTERS, NotFound, PlanningService,
                      UserError, save_settings, settings_payload)
from .store import Store

log = logging.getLogger("planning_engine.web")

STATIC_DIR = Path(__file__).parent / "static"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
CSRF_HEADER = "x-requested-with"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' "
        "'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def _basic_user(header: str, users: dict[str, str]) -> Optional[str]:
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != "basic" or not encoded:
        return None
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return None
    name, sep, password = decoded.partition(":")
    if not sep:
        return None
    expected = users.get(name)
    # Compare against a dummy when the user is unknown so timing does not
    # reveal which usernames exist.
    ok = secrets.compare_digest(password.encode(),
                                (expected or "\0invalid\0").encode())
    return name if ok and expected is not None else None


def _download(data: bytes, filename: str, media_type: str) -> Response:
    safe = "".join(c for c in filename if c.isalnum() or c in "._-") or "export"
    return Response(content=data, media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="{safe}"'})


def create_app(data_dir: Path,
               users: Optional[dict[str, str]] = None) -> FastAPI:
    app = FastAPI(title="Reorder Planner", docs_url=None, redoc_url=None,
                  openapi_url=None)
    store = Store(Path(data_dir))
    service = PlanningService(store)
    app.state.store = store
    app.state.service = service
    app.state.users = dict(users or {})

    # -- cross-cutting: auth, CSRF, headers ---------------------------------

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if app.state.users:
            user = _basic_user(request.headers.get("authorization", ""),
                               app.state.users)
            if user is None:
                return Response(
                    "Sign in to use the reorder planner.", status_code=401,
                    headers={"WWW-Authenticate":
                             'Basic realm="Reorder Planner", charset="UTF-8"',
                             **SECURITY_HEADERS})
        else:
            user = "local"
        request.state.user = user

        if (request.method not in ("GET", "HEAD", "OPTIONS")
                and CSRF_HEADER not in request.headers):
            return JSONResponse(
                {"error": "This request did not come from the planner."},
                status_code=403, headers=SECURITY_HEADERS)

        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        return response

    # -- errors as human sentences -------------------------------------------

    @app.exception_handler(IngestError)
    async def ingest_error(_: Request, exc: IngestError):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(UserError)
    async def user_error(_: Request, exc: UserError):
        return JSONResponse({"error": str(exc)}, status_code=422)

    @app.exception_handler(NotFound)
    async def not_found(_: Request, exc: NotFound):
        return JSONResponse({"error": str(exc)}, status_code=404)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception):
        log.exception("Unhandled error")
        return JSONResponse(
            {"error": "Something unexpected went wrong. Nothing was changed. "
                      "If it keeps happening, send the file and the time of "
                      "the error to IT."},
            status_code=500)

    def user(request: Request) -> str:
        return request.state.user

    def filters_from(request: Request) -> dict:
        keys = ("view", "q", "flag", "sort", "dir",
                *ENUM_FILTERS, *TEXT_FILTERS)
        return {k: request.query_params[k] for k in keys
                if request.query_params.get(k)}

    # -- session / settings ----------------------------------------------------

    @app.get("/api/me")
    def me(request: Request):
        return {"user": user(request),
                "auth": bool(app.state.users)}

    @app.get("/api/settings")
    def get_settings():
        return settings_payload(store)

    @app.put("/api/settings")
    def put_settings(request: Request, payload: dict = Body(...)):
        result = save_settings(store, payload)
        store.audit(user(request), "settings.saved",
                    ", ".join(f"{k}={result[k]}" for k in
                              ("target_stock_days", "order_frequency_days",
                               "default_lead_time", "model_profile",
                               "lead_time_cv")))
        return result

    @app.get("/api/audit")
    def audit():
        return {"rows": store.audit_log()}

    # -- runs --------------------------------------------------------------------

    @app.get("/api/runs")
    def list_runs():
        return {"runs": [
            {k: r[k] for k in ("id", "created_at", "created_by", "filename",
                               "label", "summary")}
            | {"params": {k: r["config"].get(k) for k in (
                "target_stock_days", "order_frequency_days",
                "default_lead_time", "model_profile", "lead_time_cv")}}
            for r in store.list_runs()]}

    @app.post("/api/runs")
    def create_run(
            request: Request,
            file: UploadFile = File(...),
            label: str = Form(""),
            target_stock_days: Optional[int] = Form(None),
            order_frequency_days: Optional[int] = Form(None),
            default_lead_time: Optional[int] = Form(None)):
        data = file.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise UserError("That file is larger than 50 MB — a 16-week "
                            "sales export should be far smaller. Check you "
                            "picked the right file.")
        params = {"target_stock_days": target_stock_days,
                  "order_frequency_days": order_frequency_days,
                  "default_lead_time": default_lead_time}
        run = service.create_run(data, file.filename or "export.txt",
                                 user(request), params, label)
        return {"id": run["id"]}

    @app.post("/api/runs/{run_id}/recalculate")
    def recalculate(run_id: str, request: Request,
                    payload: dict = Body(...)):
        params = {k: payload.get(k) for k in (
            "target_stock_days", "order_frequency_days", "default_lead_time",
            "max_erp_lead_time", "outlier_cap_multiple", "lead_time_cv",
            "model_profile")}
        run = service.recalculate(run_id, user(request), params,
                                  str(payload.get("label") or ""))
        return {"id": run["id"]}

    @app.delete("/api/runs/{run_id}")
    def delete_run(run_id: str, request: Request):
        service.delete_run(run_id, user(request))
        return {"deleted": run_id}

    @app.get("/api/runs/{run_id}")
    def run_summary(run_id: str):
        return service.summary(run_id)

    @app.get("/api/runs/{run_id}/facets")
    def facets(run_id: str):
        return service.facets(run_id)

    @app.get("/api/runs/{run_id}/items")
    def items(run_id: str, request: Request, page: int = 1, size: int = 50):
        return service.items_page(run_id, filters_from(request), page, size)

    @app.get("/api/runs/{run_id}/item")
    def item(run_id: str, item_no: str):
        return service.item_detail(run_id, item_no)

    @app.put("/api/runs/{run_id}/override")
    def set_override(run_id: str, request: Request,
                     payload: dict = Body(...)):
        return service.set_override(
            run_id, str(payload.get("item_no") or ""), payload.get("rop"),
            payload.get("roq"), str(payload.get("note") or ""),
            user(request))

    @app.delete("/api/runs/{run_id}/override")
    def clear_override(run_id: str, item_no: str, request: Request):
        return service.clear_override(run_id, item_no, user(request))

    @app.get("/api/runs/{run_id}/exceptions")
    def exceptions(run_id: str):
        return service.exceptions(run_id)

    @app.get("/api/runs/{run_id}/problems")
    def problems(run_id: str, brand: str = "", item_group: str = ""):
        return service.problems(run_id, brand, item_group)

    # -- exports ---------------------------------------------------------------------

    @app.get("/api/runs/{run_id}/export/workbook")
    def export_workbook(run_id: str, request: Request):
        name, data = service.export_workbook(run_id)
        store.audit(user(request), "export.workbook", name)
        return _download(data, name, XLSX)

    @app.get("/api/runs/{run_id}/export/problems")
    def export_problems(run_id: str, request: Request):
        name, data = service.export_problem_workbook(run_id)
        store.audit(user(request), "export.problems", name)
        return _download(data, name, XLSX)

    @app.get("/api/runs/{run_id}/export/erp-upload.csv")
    def export_erp(run_id: str, request: Request):
        data = service.export_erp_csv(run_id)
        store.audit(user(request), "export.erp_upload",
                    f"{len(service.erp_rows(run_id))} items")
        return _download(data, f"erp_upload_{run_id}.csv",
                         "text/csv; charset=utf-8")

    @app.get("/api/runs/{run_id}/export/items.csv")
    def export_items(run_id: str, request: Request):
        data = service.export_items_csv(run_id, filters_from(request))
        return _download(data, f"items_{run_id}.csv",
                         "text/csv; charset=utf-8")

    # -- UI ----------------------------------------------------------------------------

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
