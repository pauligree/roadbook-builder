# Roadbook Builder: web app + PDF pipeline, nothing else.
#
#   docker build -t roadbook-builder .
#   docker compose up -d            # see compose.yaml (hardened, loopback only)
#
# Two stages: the first resolves and compiles the Python dependencies (all of them
# ship binary wheels, so no compiler or system library ends up in the image); the
# second copies the finished virtualenv and the two source folders the app needs.

FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /venv
COPY requirements.txt /tmp/requirements.txt
RUN /venv/bin/pip install --only-binary=:all: -r /tmp/requirements.txt
COPY roadbook /app/roadbook
COPY webapp /app/webapp
# bytecode now: the running container's file system is read-only
RUN /venv/bin/python -m compileall -q /venv /app

FROM python:3.12-slim
ENV PATH=/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MPLCONFIGDIR=/tmp/matplotlib \
    ROADBOOK_DATA_DIR=/data \
    ROADBOOK_HOST=0.0.0.0 \
    ROADBOOK_PORT=8000
# unprivileged user with no login shell and no home; /data is the only place it writes (plus /tmp)
RUN useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin roadbook \
 && mkdir /data && chown roadbook:roadbook /data
COPY --from=build /venv /venv
COPY --from=build /app /app
WORKDIR /app
USER roadbook
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
# one process, on purpose: render jobs are kept in memory
CMD ["python", "-m", "webapp.server"]
