import os
import tempfile
from pathlib import Path

# Isolate module-level app creation before importing backend modules.
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="quickcuts-pytest-"))
os.environ.setdefault("CLIPFORGE_WORK_DIR", str(_TEST_ROOT / "work"))
os.environ.setdefault("CLIPFORGE_MODEL_CACHE", str(_TEST_ROOT / "models"))

import pytest

from clipforge_backend.config import Settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    s = Settings(
        work_dir=tmp_path / "work",
        model_cache_dir=tmp_path / "models",
        ffmpeg_bin="definitely-not-ffmpeg",
        ffprobe_bin="definitely-not-ffprobe",
    )
    s.ensure_dirs()
    return s
