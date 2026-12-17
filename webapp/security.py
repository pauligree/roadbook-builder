"""
security.py — the web app's guard rails (the app has no login of its own: it is meant to sit
behind a reverse proxy that authenticates, see DEPLOY.md).

  * security_middleware   response headers (CSP, nosniff, no framing, no referrer, ...),
                          cross-site write protection, Host check against DNS rebinding
  * check_gpx             size / content checks for an uploaded GPX
  * Limits                environment-tunable caps (upload size, queued jobs, ...)
"""
import os
import re
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from webapp import access as access_mod

MB = 1024 * 1024
MAX_GPX_BYTES = int(float(os.environ.get("ROADBOOK_MAX_GPX_MB", "25")) * MB)
MAX_PRESET_BYTES = 200 * 1024
MAX_PRESETS = 200
MAX_PENDING_JOBS = int(os.environ.get("ROADBOOK_MAX_PENDING_JOBS", "4"))  # queued + running renders
MAX_BATCH_TRACKS = 30
KEEP_JOBS = 100  # finished jobs kept for the status polling; older ones are dropped

# every script is a file of ours; styles may be inline (the preview sets some)
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; frame-src 'self'; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
LOOPBACK = {"localhost", "127.0.0.1", "[::1]", "::1"}


def allowed_hosts(listen_host: str):
    """Host names the app answers to: ROADBOOK_ALLOWED_HOSTS (comma list) plus loopback, else loopback names when
    listening on loopback (blocks DNS rebinding), else anything (a proxy decides)."""
    env = os.environ.get("ROADBOOK_ALLOWED_HOSTS", "").strip()
    if env:  # loopback stays allowed: the container's own health check calls it that way
        return {h.strip().lower() for h in env.split(",") if h.strip()} | LOOPBACK
    return set(LOOPBACK) if listen_host in LOOPBACK else None


def install(app, listen_host: str, access=None):
    """`access`: a webapp.access.Verifier, or None when no login check is wanted."""
    hosts = allowed_hosts(listen_host)

    @app.middleware("http")
    async def guard(request, call_next):
        if hosts is not None:
            name = (request.headers.get("host") or "").lower()
            name = name.rsplit(":", 1)[0] if not name.endswith("]") and ":" in name else name
            if name not in hosts:
                return JSONResponse({"detail": "Host not allowed"}, status_code=400)
        # a page on another site must not drive the API: browsers say where a request comes from
        # (Sec-Fetch-Site); tools like curl send nothing and are not a cross-site risk
        if request.method in WRITE_METHODS:
            site = request.headers.get("sec-fetch-site")
            if site not in (None, "same-origin", "none"):
                return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
            origin = request.headers.get("origin")
            if origin and site is None and urlsplit(origin).hostname not in (
                    urlsplit("//" + (request.headers.get("host") or "")).hostname, None):
                return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
        if access is not None and request.url.path not in access_mod.PUBLIC_PATHS:
            token = request.headers.get(access_mod.HEADER)
            try:
                if not token:
                    raise access_mod.AccessError("no token")
                # fetching the keys is a network call: keep it off the event loop
                claims = await run_in_threadpool(access.verify, token)
            except access_mod.AccessError:
                return JSONResponse({"detail": "Login required"}, status_code=401)
            if request.method in WRITE_METHODS:  # who did what, for the server log
                print(f"[access] {claims.get('email', claims.get('sub', '?'))} {request.method} {request.url.path}", flush=True)
        response = await call_next(request)
        for k, v in HEADERS.items():
            response.headers.setdefault(k, v)
        if request.url.path.startswith("/api/") or request.url.path.startswith("/output/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response


def check_gpx(data: bytes):
    """Reject what a GPX never is: too big, not XML, or using entities / a DOCTYPE (entity
    expansion bombs). Parsing is left to the pipeline."""
    if len(data) > MAX_GPX_BYTES:
        raise HTTPException(413, f"GPX file is over {MAX_GPX_BYTES // MB} MB")
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    if not head.startswith(b"<"):
        raise HTTPException(400, "Not a GPX file")
    if re.search(rb"<!(DOCTYPE|ENTITY)", data, re.I):
        raise HTTPException(400, "GPX with a DOCTYPE or entities is not accepted")
    if b"<gpx" not in data[:65536].lower():
        raise HTTPException(400, "Not a GPX file (no <gpx> element)")

