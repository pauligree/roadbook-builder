"""
server.py — local web app for Roadbook Builder (Phase 1a mockup, see PLAN.md).

Run from the project root:
    .venv/bin/python -m webapp.server
then open http://127.0.0.1:8000

Endpoints:
    GET  /api/files              GPX files in input/ and input-TORX/
    POST /api/upload             multipart .gpx upload -> saved into input/
    POST /api/analyze            {file, options} -> schematic preview data
    POST /api/render             {file, options} -> {job}
    POST /api/batch              {items: [{file, options}], merge} -> {job}
    GET  /api/jobs/{job}         render progress / result (incl. live tile counts)
    POST /api/jobs/{job}/cancel  abort a queued or running render
    GET  /api/output             finished roadbook PDFs
    GET  /output/{name}          serve a finished PDF
    DELETE /api/files?path=...   move a GPX to the Trash
    DELETE /api/output/{name}    move a finished PDF to the Trash
    GET  /api/logos              event-logo library (file names)
    POST /api/logos              upload a logo (png, jpg, webp, gif, svg)
    DELETE /api/logos/{name}     move a logo to the Trash
    GET  /logos/{name}           the logo file (for the browser's preview)
    GET  /api/presets            saved per-race option sets (names)
    GET  /api/presets/{name}     one preset's options
    PUT  /api/presets/{name}     save options as a preset (overwrites)
    DELETE /api/presets/{name}   move a preset to the Trash
"""
import json
import os
import re
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from roadbook import api, config, fetch_basemap, logos
from webapp import access, security

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = config.DATA_DIR  # input/, output/, logos/, presets/ (ROADBOOK_DATA_DIR, default: the project root)
STATIC_DIR = Path(__file__).resolve().parent / "static"
OUTPUT_DIR = DATA_DIR / "output"
UPLOAD_DIR = DATA_DIR / "input"
SOURCE_DIRS = [DATA_DIR / "input", DATA_DIR / "input-TORX"]
PRESET_DIR = DATA_DIR / "presets"

LISTEN_HOST = os.environ.get("ROADBOOK_HOST", "127.0.0.1")
# no interactive API docs / schema on a server: they only help someone probing it
app = FastAPI(title="Roadbook Builder", docs_url=None, redoc_url=None, openapi_url=None)
access_verifier = access.from_env(LISTEN_HOST)  # exits when the app would be open to the network
security.install(app, LISTEN_HOST, access_verifier)


class JobRequest(BaseModel):
    file: str
    options: dict = {}


class BatchRequest(BaseModel):
    items: list[JobRequest]  # in sector order; options per file (own splits, labels)
    merge: bool = True


def resolve_gpx(rel: str) -> Path:
    """Map a client-supplied relative path to a GPX inside SOURCE_DIRS only."""
    p = (DATA_DIR / rel).resolve()
    if p.suffix.lower() != ".gpx" or not p.is_file() or not any(p.is_relative_to(d) for d in SOURCE_DIRS):
        raise HTTPException(404, f"GPX not found: {rel}")
    return p


def output_file(name: str) -> Path:
    p = (OUTPUT_DIR / name).resolve()
    if p.parent != OUTPUT_DIR.resolve() or p.suffix != ".pdf" or not p.is_file():
        raise HTTPException(404)
    return p


def preset_file(name: str, must_exist=True) -> Path:
    """presets/<name>.json; names are plain text, no path parts."""
    if not re.fullmatch(r"[\w .()-]{1,80}", name) or name.strip(" .") != name:
        raise HTTPException(400, "Preset names: letters, digits, spaces and . ( ) - _ only")
    p = PRESET_DIR / f"{name}.json"
    if must_exist and not p.is_file():
        raise HTTPException(404, f"No preset {name!r}")
    return p


TRASH_DAYS = 30


def trash_dir() -> Path:
    """Where deletes go: the macOS Trash when there is one, else DATA_DIR/.trash (emptied of files
    older than TRASH_DAYS at start-up). A delete is always recoverable for a while."""
    mac = Path.home() / ".Trash"
    return mac if mac.is_dir() else DATA_DIR / ".trash"


def move_to_trash(p: Path):
    trash = trash_dir()
    trash.mkdir(parents=True, exist_ok=True)
    dest = trash / p.name
    if dest.exists():
        dest = trash / f"{p.stem} {time.strftime('%Y%m%d-%H.%M.%S')}{p.suffix}"
    shutil.move(str(p), dest)


def purge_trash():
    t = DATA_DIR / ".trash"
    if t.is_dir():
        for f in t.iterdir():
            if f.is_file() and time.time() - f.stat().st_mtime > TRASH_DAYS * 86400:
                f.unlink(missing_ok=True)


def parse_options(d) -> api.RenderOptions:
    try:
        return api.RenderOptions.from_dict(d)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/files")
def list_files():
    out = []
    for d in SOURCE_DIRS:
        for f in sorted(d.glob("*.gpx")) if d.is_dir() else []:
            out.append(dict(path=str(f.relative_to(DATA_DIR)), name=f.name, folder=d.name,
                            size=f.stat().st_size))
    return out


@app.delete("/api/files")
def delete_file(path: str):
    move_to_trash(resolve_gpx(path))
    return dict(deleted=path)


@app.get("/api/providers")
def providers():
    def has_key(k):  # never send the key itself to the browser
        try:
            return bool(fetch_basemap.resolve_api_key(k, None))
        except fetch_basemap.BasemapFetchError:
            return False
    return [dict(id=k, needs_key=v["needs_key"], default_style=v.get("default_style"),
                 has_key=v["needs_key"] and has_key(k),
                 default=k == fetch_basemap.default_provider())
            for k, v in fetch_basemap.PROVIDERS.items()]


@app.get("/api/health")
def health():
    return dict(ok=True)  # the only path open without the Access token (container health check)


@app.get("/api/fonts")
def fonts():
    return api.available_fonts()


@app.post("/api/upload")
async def upload(file: UploadFile):
    name = re.sub(r"[^\w .()-]+", "_", Path(file.filename or "track.gpx").name)
    if not name.lower().endswith(".gpx"):
        raise HTTPException(400, "Only .gpx files")
    data = await file.read(security.MAX_GPX_BYTES + 1)  # never read more than the cap
    security.check_gpx(data)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    dest = UPLOAD_DIR / name
    tmp = UPLOAD_DIR / f".upload-{uuid.uuid4().hex[:8]}"
    tmp.write_bytes(data)
    tmp.replace(dest)
    return dict(path=str(dest.relative_to(DATA_DIR)), name=name)


@app.post("/api/analyze")
def analyze(req: JobRequest):
    gpx = resolve_gpx(req.file)
    try:
        return api.analyze(gpx, parse_options(req.options))
    except ValueError as e:
        raise HTTPException(422, str(e))


# ---- render jobs ---------------------------------------------------------
# One render at a time: keeps tile-server load polite (see README §8) and
# matplotlib out of concurrent trouble. Jobs queue on the lock.
_jobs = {}
_cancels = {}  # job id -> threading.Event, set by POST /api/jobs/{id}/cancel
_render_lock = threading.Lock()


def _tile_hook(job):
    """Realtime tile counter for the status line (job["tiles"])."""
    def on_tile(page, pages, done, total, cached):
        job["tiles"] = dict(page=page, pages=pages, done=done, total=total, cached=cached)
    return on_tile


def _run_job(job_id, gpx, opts):
    job = _jobs[job_id]

    def progress(step, message):
        job.update(step=step, message=message)
        job["log"].append(message)

    cancel = _cancels[job_id]
    with _render_lock:
        if cancel.is_set():  # aborted while still queued
            job.update(status="cancelled", message="Cancelled", tiles=None)
            return
        job.update(status="running", message="Starting")
        try:
            pdf = api.render(gpx, opts, progress=progress, on_tile=_tile_hook(job), cancel=cancel)
            job.update(status="done", step=5, message="Done", pdf=pdf.name, tiles=None)
        except fetch_basemap.RenderCancelled:
            job.update(status="cancelled", message="Cancelled", tiles=None)
        except Exception as e:
            traceback.print_exc()
            job.update(status="error", message=str(e))


def check_capacity():
    """Renders are heavy and paid for in map-tile quota: refuse new ones while too many wait, and
    forget old finished jobs so the table does not grow for ever."""
    busy = sum(1 for j in _jobs.values() if j["status"] in ("queued", "running"))
    if busy >= security.MAX_PENDING_JOBS:
        raise HTTPException(429, "Too many renders waiting: try again when one has finished")
    done = [i for i, j in _jobs.items() if j["status"] not in ("queued", "running")]
    for i in done[:max(0, len(done) - security.KEEP_JOBS)]:
        _jobs.pop(i, None); _cancels.pop(i, None)


def check_key(opts):
    try:  # fail before queueing, not after the parse step
        fetch_basemap.resolve_api_key(opts.provider, opts.api_key)
    except fetch_basemap.BasemapFetchError:
        env = fetch_basemap.PROVIDERS[opts.provider]["key_env_var"]
        raise HTTPException(400, f"{opts.provider} needs an API key: enter it under Map provider, "
                                 f"or set {env} before starting the server.")


def _run_batch(job_id, items, merge):
    """Render each (gpx, opts) in order; one failing track doesn't stop the
    rest (like the CLI's directory mode). Then merge what succeeded."""
    job = _jobs[job_id]
    cancel = _cancels[job_id]
    with _render_lock:
        if cancel.is_set():
            job.update(status="cancelled", message="Cancelled", tiles=None)
            return
        job.update(status="running", message="Starting")
        ok = []
        for i, (gpx, opts) in enumerate(items, 1):
            job.update(index=i, file=gpx.name, step=0, message="Starting")

            def progress(step, message):
                job.update(step=step, message=message)
                job["log"].append(f"{gpx.name}: {message}")

            try:
                job["pdfs"].append(api.render(gpx, opts, progress=progress,
                                              on_tile=_tile_hook(job), cancel=cancel).name)
                ok.append(gpx)
            except fetch_basemap.RenderCancelled:
                job.update(status="cancelled", tiles=None,
                           message=f"Cancelled · {len(ok)} of {len(items)} rendered")
                return
            except Exception as e:
                traceback.print_exc()
                job["failed"].append(dict(file=gpx.name, error=str(e)))
        job["tiles"] = None
        if merge and len(ok) > 1:
            job.update(file="all tracks", step=4, message=f"Merging {len(ok)} roadbooks")
            try:
                job["merged"] = api.merge(ok, items[0][1].race_title).name
            except Exception as e:
                traceback.print_exc()
                job["failed"].append(dict(file="merged PDF", error=str(e)))
        n_bad = len(job["failed"])
        job.update(status="error" if not ok else "done", step=4,
                   message=f"{len(ok)} of {len(items)} rendered" + (f", {n_bad} failed" if n_bad else "")
                           + (f" · merged → {job['merged']}" if job["merged"] else ""))


@app.post("/api/batch")
def batch(req: BatchRequest):
    if not req.items:
        raise HTTPException(400, "Choose at least one track")
    if len(req.items) > security.MAX_BATCH_TRACKS:
        raise HTTPException(400, f"At most {security.MAX_BATCH_TRACKS} tracks in one batch")
    check_capacity()
    items = [(resolve_gpx(it.file), parse_options(it.options)) for it in req.items]
    if len({g for g, _ in items}) != len(items):
        raise HTTPException(400, "A track is listed twice")
    names = [api.output_name(g, o) for g, o in items]
    if len(set(names)) != len(names):
        dup = next(n for n in names if names.count(n) > 1)
        raise HTTPException(400, f"Two tracks would write the same file ({dup}): give them different titles")
    for _, opts in items:
        check_key(opts)
    job_id = uuid.uuid4().hex[:12]
    _jobs[job_id] = dict(id=job_id, kind="batch", file=items[0][0].name, status="queued",
                         index=0, n=len(items), step=0, total=4, message="Queued", log=[],
                         pdfs=[], failed=[], merged=None, merge=req.merge and len(items) > 1,
                         tiles=None)
    _cancels[job_id] = threading.Event()
    threading.Thread(target=_run_batch, args=(job_id, items, req.merge), daemon=True).start()
    return _jobs[job_id]


@app.post("/api/render")
def render(req: JobRequest):
    gpx = resolve_gpx(req.file)
    opts = parse_options(req.options)
    check_key(opts)
    check_capacity()
    job_id = uuid.uuid4().hex[:12]
    _jobs[job_id] = dict(id=job_id, file=gpx.name, status="queued", step=0, total=4,
                         message="Queued", log=[], pdf=None, tiles=None)
    _cancels[job_id] = threading.Event()
    threading.Thread(target=_run_job, args=(job_id, gpx, opts), daemon=True).start()
    return _jobs[job_id]


@app.get("/api/jobs/{job_id}")
def job(job_id: str):
    if job_id not in _jobs:
        raise HTTPException(404, "Unknown job")
    return _jobs[job_id]


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    """Abort a queued or running render; the worker notices between tiles
    and pipeline steps (and kills the page-render subprocess)."""
    if job_id not in _jobs:
        raise HTTPException(404, "Unknown job")
    if _jobs[job_id]["status"] in ("queued", "running"):
        _cancels[job_id].set()
        _jobs[job_id]["message"] = "Cancelling…"
    return _jobs[job_id]


@app.get("/api/output")
def list_output():
    pdfs = sorted(OUTPUT_DIR.glob("*.pdf"), key=lambda f: f.stat().st_mtime, reverse=True)
    return [dict(name=f.name, size=f.stat().st_size, mtime=f.stat().st_mtime) for f in pdfs]


@app.get("/output/{name}")
def output_pdf(name: str):
    return FileResponse(output_file(name), media_type="application/pdf")


@app.delete("/api/output/{name}")
def delete_output(name: str):
    move_to_trash(output_file(name))
    return dict(deleted=name)


@app.get("/api/logos")
def list_logos():
    return logos.list_logos()


@app.post("/api/logos")
async def upload_logo(file: UploadFile):
    data = await file.read(logos.MAX_BYTES + 1)
    try:
        return dict(name=logos.save_upload(file.filename or "logo", data))
    except logos.LogoError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/logos/{name}")
def delete_logo(name: str):
    p = logos.resolve(name)
    if not p:
        raise HTTPException(404)
    move_to_trash(p)
    return dict(deleted=name)


@app.get("/logos/{name}")
def logo_file(name: str):
    p = logos.resolve(name)
    if not p:
        raise HTTPException(404)
    # served as an image only: an SVG opened directly gets no scripts
    return FileResponse(p, headers={"X-Content-Type-Options": "nosniff",
                                    "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'"})


@app.get("/api/presets")
def list_presets():
    return sorted((f.stem for f in PRESET_DIR.glob("*.json")), key=str.lower) if PRESET_DIR.is_dir() else []


@app.get("/api/presets/{name}")
def get_preset(name: str):
    return json.loads(preset_file(name).read_text())


@app.put("/api/presets/{name}")
def save_preset(name: str, options: dict):
    p = preset_file(name, must_exist=False)
    options.pop("api_key", None)  # keys stay in env / config.local.json, never in presets
    text = json.dumps(options, indent=2)
    if len(text) > security.MAX_PRESET_BYTES:
        raise HTTPException(413, "Preset too large")
    PRESET_DIR.mkdir(parents=True, exist_ok=True)
    if not p.exists() and sum(1 for _ in PRESET_DIR.glob("*.json")) >= security.MAX_PRESETS:
        raise HTTPException(400, f"At most {security.MAX_PRESETS} presets")
    p.write_text(text)
    return dict(saved=name)


@app.delete("/api/presets/{name}")
def delete_preset(name: str):
    move_to_trash(preset_file(name))
    return dict(deleted=name)


# bundled label font (Rajdhani) for the browser preview's @font-face
app.mount("/fonts", StaticFiles(directory=Path(api.__file__).parent / "fonts"), name="fonts")
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")


if __name__ == "__main__":
    purge_trash()
    # 127.0.0.1 unless a container asks otherwise (ROADBOOK_HOST=0.0.0.0, published on loopback only)
    uvicorn.run(app, host=LISTEN_HOST, port=int(os.environ.get("ROADBOOK_PORT", "8000")))
