"""Installation-relative paths shared by the desktop, API, and model workers."""

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def local_hf_cache(environment, root):
    """Leave personal overrides alone; initialize desktop/CLI child defaults before Hub imports."""
    if "HF_XET_CACHE" not in environment:
        environment["HF_XET_CACHE"] = str(root / ".runtime" / "cache" / "hf-xet")
        # No second (user-home) file logger. The app already records download failures.
        # hf_xet 1.6.0 treats the empty string as unset and still writes a log.
        environment.setdefault("HF_XET_LOG_DEST", os.devnull)
