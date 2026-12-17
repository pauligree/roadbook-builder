# Running Roadbook Builder in a container

The image holds the app and its Python dependencies, nothing else (no compiler,
no GPX or PDF data, no secrets). Everything the app writes goes to one volume,
`/data`.

## Build and run

```bash
cp .env.example .env        # put the MapTiler key in it, then: chmod 600 .env
docker compose up -d --build
```

The app listens on `127.0.0.1:8000` of the host only. Open it through an SSH
tunnel (`ssh -L 8000:127.0.0.1:8000 user@server`) or, in production, through a
reverse proxy that adds HTTPS **and a login**: the app has none of its own.

## What the container does and does not get

| | |
|---|---|
| user | `roadbook` (uid 10001), no shell, no home |
| root file system | read-only; `/tmp` is a 512 MB tmpfs |
| writable | the `roadbook-data` volume at `/data` (`input/`, `output/`, `logos/`, `presets/`, `work/`) |
| capabilities | none (`cap_drop: ALL`), `no-new-privileges` |
| limits | 6 GB RAM, 4 CPUs, 256 processes |
| network | outbound HTTPS to the map provider; inbound only via loopback |
| secrets | `MAPTILER_API_KEY` from `.env` at run time; never copied into the image |

The image is about 550 MB (numpy, matplotlib, PyMuPDF and Pillow are most of it).
Tested: build, health check, upload and a full render of a 54 km track with the
restrictions above; writing outside `/data` and `/tmp` fails as intended.

One process only: render jobs live in memory, so do not run several workers or
replicas.

## Environment

| variable | default | meaning |
|---|---|---|
| `MAPTILER_API_KEY` | (none) | MapTiler key; without it the keyless OpenTopoMap is used |
| `ROADBOOK_DATA_DIR` | project root (`/data` in the image) | where input, output, logos, presets and work live |
| `ROADBOOK_HOST` / `ROADBOOK_PORT` | `127.0.0.1` / `8000` (`0.0.0.0` in the image) | listen address |
| `ROADBOOK_ACCESS_TEAM` / `ROADBOOK_ACCESS_AUD` | (none) | Cloudflare Access team name and application AUD tag: the app then checks the Access token on every request (401 without it). Required when listening on the network; the app refuses to start without them |
| `ROADBOOK_ALLOW_NO_AUTH` | (none) | `1` = start without a login check (trusted network, tests). Explicit on purpose |
| `ROADBOOK_ALLOWED_HOSTS` | loopback names when listening on loopback, else any | comma list of Host names the app answers to (e.g. `roadbook.example.org`); anything else gets 400 |
| `ROADBOOK_MAX_GPX_MB` | `25` | largest GPX upload |
| `ROADBOOK_MAX_PENDING_JOBS` | `4` | renders queued + running; more are refused with 429 |

## Housekeeping

```bash
docker compose logs -f roadbook
docker compose exec roadbook du -sh /data/*       # what the volume holds
docker compose down                               # stop (the volume stays)
```

`/data/work/tiles` caches map tiles (older than 30 days are fetched again).
`/data/work` can be deleted at any time; it is rebuilt on the next render.

## What the app enforces itself

- GPX upload: size cap, must look like a GPX, DOCTYPE / entities refused (expansion bombs), written atomically.
- Security headers on every response: Content-Security-Policy (only our own scripts run; no `unsafe-inline` for scripts), `nosniff`, no referrer, no framing by other sites, no browser features. API and PDF responses are not cached.
- Write requests sent from another site (`Sec-Fetch-Site` / `Origin`) are refused; the Host header is checked (DNS rebinding).
- Queued renders and batch size are capped; the map style id is validated before it goes into a tile URL; presets are size-limited.
- No `/docs` or `/openapi.json`.
- Deletes are recoverable: macOS Trash, else `/data/.trash` for 30 days.
- Every write is logged with the login email (`[access] email METHOD path`).
- Logos are served sandboxed (an SVG opened directly runs no script).

**Login:** the app checks the Cloudflare Access token itself (`webapp/access.py`: signature against the
team's keys, expiry, issuer, this application's AUD tag). Someone who reaches the server without going
through Access (the origin IP, a proxy set up wrong, a copy of this setup on a new server) gets 401. Only
`/api/health` is open, for the container health check. With the two variables missing the container does
not start. Moving servers needs no extra nginx or firewall work for this: copy `.env`.

## Before exposing it

The container isolates the app from the host, it does not make the app safe to
publish by itself. Put it behind authentication (Plesk/nginx with Cloudflare
Access or HTTP auth), limit the upload size at the proxy, and keep the MapTiler
key restricted and capped on the provider's side.
