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

## Housekeeping

```bash
docker compose logs -f roadbook
docker compose exec roadbook du -sh /data/*       # what the volume holds
docker compose down                               # stop (the volume stays)
```

`/data/work/tiles` caches map tiles (older than 30 days are fetched again).
`/data/work` can be deleted at any time; it is rebuilt on the next render.

## Before exposing it

The container isolates the app from the host, it does not make the app safe to
publish by itself. Put it behind authentication (Plesk/nginx with Cloudflare
Access or HTTP auth), limit the upload size at the proxy, and keep the MapTiler
key restricted and capped on the provider's side.
