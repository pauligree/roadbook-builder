"""
config.py — project paths and config.local.json, shared by every step.

WORK_DIR holds the regenerable intermediates (parsed GPX cache, basemap
JPGs, un-merged PDFs). It defaults to <project>/work; to put it elsewhere
(e.g. off a synced folder, or on a bigger disk), first match wins:
    ROADBOOK_WORK_DIR=/some/dir      environment variable
    {"work_dir": "/some/dir"}        top-level key in config.local.json
Relative paths resolve against the project root; ~ is expanded. The
environment variable also reaches render_pages.py, which run_pipeline.py
starts as a subprocess.

DATA_DIR holds everything the app writes or the user supplies (input/, output/,
logos/, presets/, work/). It defaults to the project root; a container sets
ROADBOOK_DATA_DIR=/data so the code can stay read-only.
"""
import json
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOCAL_CONFIG_PATH = PROJECT_ROOT / "config.local.json"
DATA_DIR = Path(os.environ.get("ROADBOOK_DATA_DIR") or PROJECT_ROOT).expanduser().resolve()


def _load_local_config():
    try:
        return json.loads(LOCAL_CONFIG_PATH.read_text())
    except (OSError, ValueError):
        return {}


LOCAL_CONFIG = _load_local_config()


def _work_dir():
    raw = os.environ.get("ROADBOOK_WORK_DIR") or LOCAL_CONFIG.get("work_dir")
    return (PROJECT_ROOT / Path(raw).expanduser()).resolve() if raw else DATA_DIR / "work"


WORK_DIR = _work_dir()
