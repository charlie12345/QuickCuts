"""FastAPI application for the QuickCuts local backend."""

from __future__ import annotations

import hmac
import html
import json
import logging
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, cpu_runtime, desktop_entry, engines, gpu_setup, hardware
from .transcription import get_backend_status
from .config import Settings
from . import config, legacy_migration, storage, user_settings, youtube
from .jobs import JobStore

ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class _AuthRedactionFilter(logging.Filter):
    """Keep auth tokens out of server logs, including access-log query strings."""

    _TOKEN_QUERY_RE = re.compile(
        r"([?&](?:token|access_token)=)[^&\s\"']+", re.IGNORECASE
    )

    def __init__(self, secret: str = "") -> None:
        super().__init__()
        self._secret = secret

    def _redact(self, value: str) -> str:
        redacted = self._TOKEN_QUERY_RE.sub(r"\1[REDACTED]", value)
        if self._secret:
            redacted = redacted.replace(self._secret, "[REDACTED]")
        return redacted

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = self._redact(record.msg)
            if isinstance(record.args, tuple):
                record.args = tuple(
                    self._redact(arg) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    key: self._redact(value) if isinstance(value, str) else value
                    for key, value in record.args.items()
                }
        except Exception:
            pass
        return True


def _install_log_redaction(secret: str) -> None:
    for name in ("uvicorn.access", "uvicorn.error"):
        logger = logging.getLogger(name)
        for existing in list(logger.filters):
            if isinstance(existing, _AuthRedactionFilter):
                logger.removeFilter(existing)
        logger.addFilter(_AuthRedactionFilter(secret))


def _detect_gpu() -> dict:
    """Best-effort GPU detection; never raises."""
    devices: list[str] = []
    available = False
    try:
        gpus = hardware.discover_gpus()
        for gpu in gpus:
            devices.append(f"{gpu.name} ({gpu.render_device})")
        if gpus:
            available = True
        if not available:
            kfd_present = Path("/dev/kfd").exists()
            rocm_smi = shutil.which("rocm-smi")
            if rocm_smi:
                try:
                    proc = subprocess.run(
                        [rocm_smi, "--showproductname", "--json"],
                        capture_output=True, text=True, timeout=3, check=False,
                    )
                    if proc.returncode == 0 and proc.stdout.strip():
                        data = json.loads(proc.stdout)
                        for card, info in data.items():
                            if not isinstance(info, dict):
                                continue
                            name = (
                                info.get("Card series")
                                or info.get("Card model")
                                or info.get("Card SKU")
                            )
                            if name:
                                devices.append(f"{card}: {name}")
                        if devices:
                            available = True
                except Exception:
                    pass
            if kfd_present and not devices:
                available = True
                devices.append("AMD GPU (ROCm)")
    except Exception:
        return {"available": False, "devices": []}
    return {"available": available, "devices": devices}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    user_settings.apply_user_settings(settings)
    settings.ensure_dirs()
    engines.apply_managed_ffmpeg(settings)
    cpu_runtime.activate_cpu_runtime(settings)

    _install_log_redaction(settings.auth_token)
    app = FastAPI(title="QuickCuts Backend", version=__version__)
    allowed_origins = list(settings.allowed_origins or ALLOWED_ORIGINS)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _with_security_headers(response):
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method.upper() in _STATE_CHANGING_METHODS and origin:
            host = request.headers.get("host", "")
            same_origin = f"{request.url.scheme}://{host}" if host else ""
            if origin not in allowed_origins and origin != same_origin:
                return _with_security_headers(
                    JSONResponse(
                        status_code=403, content={"detail": "Origin is not allowed"}
                    )
                )
        if (
            settings.remote_access
            and request.url.path.startswith("/api/")
            and request.url.path != "/api/health"
        ):
            expected = settings.auth_token
            if not expected:
                return _with_security_headers(
                    JSONResponse(
                        status_code=503,
                        content={"detail": "Remote access requires an auth token"},
                    )
                )
            supplied = ""
            auth = request.headers.get("authorization", "")
            if auth.lower().startswith("bearer "):
                supplied = auth[7:].strip()
            if not supplied:
                supplied = request.headers.get("x-quickcuts-token", "").strip()
            if not supplied:
                supplied = request.query_params.get("token", "").strip()
            if not hmac.compare_digest(supplied, expected):
                return _with_security_headers(
                    JSONResponse(
                        status_code=401, content={"detail": "Authentication required"}
                    )
                )
        response = await call_next(request)
        return _with_security_headers(response)

    app.state.settings = settings
    store = JobStore(settings)
    store.cleanup_stale()
    app.state.job_store = store
    gpu_info = _detect_gpu()

    @app.get("/api/health")
    def health() -> dict:
        return {
            "ok": True,
            "version": __version__,
            "gpu": gpu_info,
        }

    @app.get("/api/engines")
    def list_engines() -> dict:
        detected_ffmpeg = engines.detect_ffmpeg(settings)
        managed_ffmpeg = engines.ffmpeg_status(settings)
        if managed_ffmpeg.get("status") in ("installed", "installing", "downloading"):
            ffmpeg_entry = {**detected_ffmpeg, **managed_ffmpeg}
        elif detected_ffmpeg.get("status") == "installed":
            ffmpeg_entry = detected_ffmpeg
        else:
            ffmpeg_entry = {**detected_ffmpeg, **managed_ffmpeg}
        return {
            "engines": [
                ffmpeg_entry,
                engines.whisper_status(settings),
            ],
            "backend": {
                "version": __version__,
                "gpu": gpu_info,
            },
        }

    @app.get("/api/storage")
    def storage_usage() -> dict:
        return storage.get_storage_usage(settings, store)

    @app.post("/api/storage/cleanup")
    def storage_cleanup() -> dict:
        return storage.cleanup_caches(settings)

    @app.get("/api/storage/location")
    def get_storage_location() -> dict:
        root = settings.storage_root or settings.data_dir
        try:
            usage = shutil.disk_usage(root)
            free_bytes = usage.free
            total_bytes = usage.total
        except OSError:
            free_bytes = 0
            total_bytes = 0
        saved_location = user_settings.load_user_settings(settings).get("storageLocation") or ""
        effective_location = str(settings.storage_root) if settings.storage_root else ""
        return {
            "location": effective_location or (saved_location if settings.storage_error else ""),
            "configuredLocation": saved_location,
            "effectiveLocation": effective_location,
            "defaultLocation": str(settings.data_dir),
            "freeBytes": free_bytes,
            "totalBytes": total_bytes,
            "available": not bool(settings.storage_error),
            "storageError": settings.storage_error,
        }

    @app.post("/api/desktop/install")
    def install_desktop_launcher() -> dict:
        app_dir = Path(__file__).resolve().parents[2]
        try:
            return desktop_entry.install_desktop_entry(app_dir)
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Could not install desktop launcher: {exc}",
            ) from exc

    @app.post("/api/storage/migrate-legacy")
    def retry_legacy_migration() -> dict:
        if not config._is_packaged():
            raise HTTPException(
                status_code=400,
                detail="Legacy migration is only available in the packaged application.",
            )
        root = Path(__file__).resolve().parents[2]
        result = legacy_migration.migrate_legacy(
            data_dir=settings.data_dir,
            state_dir=legacy_migration.default_state_dir(),
            legacy_projects=root / "backend" / "work",
            legacy_models=root / "backend" / "models",
        )
        return result

    @app.post("/api/storage/location")
    def set_storage_location(payload: dict = Body(...)) -> dict:
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Body must be a JSON object")
        try:
            saved = user_settings.save_user_settings(
                settings, {"storageLocation": payload.get("location", "")}
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        settings.ensure_dirs()
        return get_storage_location() | {"saved": saved}

    @app.get("/api/settings")
    def get_settings() -> dict:
        return user_settings.load_user_settings(settings)

    @app.put("/api/settings")
    def put_settings(payload: dict = Body(...)) -> dict:
        try:
            return user_settings.save_user_settings(settings, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/transcription/status")
    def transcription_status() -> dict:
        return get_backend_status(settings)

    @app.get("/api/hardware")
    def hardware_status() -> dict:
        return hardware.get_hardware_status(settings)

    @app.post("/api/engines/ffmpeg/install")
    def install_ffmpeg() -> dict:
        engines.start_ffmpeg_install(settings)
        return engines.ffmpeg_status(settings)

    @app.post("/api/engines/ffmpeg/install/cancel")
    def cancel_ffmpeg() -> dict:
        engines.cancel_ffmpeg_install(settings)
        return engines.ffmpeg_status(settings)

    @app.post("/api/engines/whisper/install")
    def install_whisper() -> dict:
        engines.start_whisper_install(settings)
        return engines.whisper_status(settings)

    @app.post("/api/engines/whisper/install/cancel")
    def cancel_whisper() -> dict:
        engines.cancel_whisper_install(settings)
        return engines.whisper_status(settings)

    @app.get("/api/engines/yunet")
    def yunet_status() -> dict:
        return engines.yunet_status(settings)

    @app.post("/api/engines/yunet/install")
    def install_yunet() -> dict:
        engines.start_yunet_install(settings)
        return engines.yunet_status(settings)

    @app.post("/api/engines/yunet/cancel")
    def cancel_yunet() -> dict:
        engines.cancel_yunet_install(settings)
        return engines.yunet_status(settings)

    @app.get("/api/gpu-setup")
    def gpu_setup_status() -> dict:
        return gpu_setup.gpu_setup_status(settings)

    @app.post("/api/gpu-setup/install")
    def install_gpu_support() -> dict:
        gpu_setup.start_gpu_setup(settings)
        return gpu_setup.gpu_setup_status(settings)

    @app.post("/api/gpu-setup/cancel")
    def cancel_gpu_support() -> dict:
        gpu_setup.cancel_gpu_setup(settings)
        return gpu_setup.gpu_setup_status(settings)

    @app.get("/api/cpu-runtime")
    def cpu_runtime_status() -> dict:
        return cpu_runtime.cpu_runtime_status(settings)

    @app.post("/api/cpu-runtime/install")
    def install_cpu_runtime() -> dict:
        cpu_runtime.start_cpu_runtime_install(settings)
        return cpu_runtime.cpu_runtime_status(settings)

    @app.post("/api/cpu-runtime/cancel")
    def cancel_cpu_runtime() -> dict:
        cpu_runtime.cancel_cpu_runtime_install(settings)
        return cpu_runtime.cpu_runtime_status(settings)

    @app.post("/api/youtube/preview")
    def preview_youtube(url: str = Body(..., embed=True)) -> dict:
        try:
            return youtube.preview(url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/jobs", status_code=202)
    def create_job(
        file: UploadFile | None = File(None),
        youtube_url: str | None = Form(None, alias="youtubeUrl"),
        settings_json: str = Form(..., alias="settings"),
    ) -> dict:
        try:
            payload = json.loads(settings_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Invalid settings JSON") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Settings must be a JSON object")
        if "lengthSec" in payload:
            length_sec = payload["lengthSec"]
            if (
                isinstance(length_sec, bool)
                or not isinstance(length_sec, int)
                or length_sec not in (30, 60, 90)
            ):
                raise HTTPException(
                    status_code=400, detail="lengthSec must be 30, 60, or 90"
                )
        if (file is None) == (youtube_url is None):
            raise HTTPException(status_code=400, detail="Provide either a file or a YouTube link")
        if file is not None:
            job_id = store.create_job(file.file, file.filename or "upload.mp4", payload)
        else:
            try:
                video_id = youtube.parse_video_id(youtube_url or "")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            job_id = store.create_job(None, f"YouTube {video_id}.mkv", payload, youtube_id=video_id)
        return {"jobId": job_id}

    @app.get("/api/jobs")
    def list_jobs() -> dict:
        return {"jobs": store.list_jobs()}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict:
        job = store.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict:
        if not store.cancel_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/retry", status_code=202)
    def retry_job(job_id: str) -> dict:
        try:
            store.retry_job(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Job not found") from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"jobId": job_id}

    @app.get("/api/jobs/{job_id}/shorts/{short_id}/file")
    def get_short_file(job_id: str, short_id: str) -> FileResponse:
        path = store.short_file(job_id, short_id)
        if path is None:
            raise HTTPException(status_code=404, detail="Short file not found")
        return FileResponse(path, media_type="video/mp4")

    @app.get("/api/jobs/{job_id}/shorts/{short_id}/download")
    def download_short(job_id: str, short_id: str) -> FileResponse:
        try:
            path, file_name = store.download_short(job_id, short_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Short not found") from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - surface render failures
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return FileResponse(path, media_type="video/mp4", filename=file_name)

    @app.post("/api/jobs/{job_id}/shorts/{short_id}/caption-style")
    def update_caption_style(
        job_id: str,
        short_id: str,
        payload: dict = Body(...),
    ) -> dict:
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Body must be a JSON object")
        values: dict[str, float] = {}
        for key, low, high in (
            ("offsetX", -0.5, 0.5),
            ("offsetY", -0.5, 0.5),
            ("scale", 0.5, 2.0),
        ):
            raw = payload.get(key)
            if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise HTTPException(status_code=400, detail=f"{key} must be a number")
            value = float(raw)
            if not math.isfinite(value) or value < low or value > high:
                raise HTTPException(
                    status_code=400,
                    detail=f"{key} must be between {low} and {high}",
                )
            values[key] = value
        try:
            short = store.update_caption_style(
                job_id,
                short_id,
                offset_x=values["offsetX"],
                offset_y=values["offsetY"],
                scale=values["scale"],
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Short not found") from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - surface render failures
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True, "short": short}

    @app.delete("/api/jobs/{job_id}/shorts/{short_id}")
    def delete_short(job_id: str, short_id: str) -> dict:
        if not store.delete_short(job_id, short_id):
            raise HTTPException(status_code=404, detail="Short not found")
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/shorts/{short_id}/restore")
    def restore_short(job_id: str, short_id: str) -> dict:
        short = store.restore_short(job_id, short_id)
        if short is None:
            raise HTTPException(status_code=404, detail="Short not found")
        return {"ok": True, "short": short}

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: str) -> dict:
        if not store.delete_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")
        return {"ok": True}

    # Production UI: serve the built frontend from the same origin/port.
    static_dir = Path(settings.static_dir)
    assets_dir = static_dir / "assets"
    index_file = static_dir / "index.html"
    repo_root = Path(__file__).resolve().parents[2]
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    _SOURCE_NOTICE_FILES = (
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "DEPENDENCIES.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
    )

    def _safe_license_file(base: Path, relative: str) -> Path | None:
        if not relative or "\x00" in relative or "\\" in relative:
            return None
        parts = Path(relative).parts
        if any(part in ("", ".", "..") for part in parts):
            return None
        base_resolved = base.resolve()
        raw = base / relative
        if raw.is_symlink():
            return None
        candidate = raw.resolve()
        try:
            candidate.relative_to(base_resolved)
        except ValueError:
            return None
        if not candidate.is_file() or candidate.is_symlink():
            return None
        return candidate

    def _source_archive_path() -> Path | None:
        packaged = static_dir / "licenses" / "quickcuts-source.tar.gz"
        if packaged.is_file() and not packaged.is_symlink():
            return packaged
        configured = os.environ.get("QUICKCUTS_SOURCE_ARCHIVE", "").strip()
        if configured:
            candidate = Path(configured).expanduser()
            try:
                if candidate.is_file() and not candidate.is_symlink():
                    return candidate.resolve()
            except OSError:
                return None
        return None

    def _source_license_index() -> HTMLResponse:
        source_url = os.environ.get("QUICKCUTS_SOURCE_URL", "").strip()
        archive = _source_archive_path()
        license_entries: list[str] = []
        repo_licenses = repo_root / "licenses"
        if repo_licenses.is_dir():
            for item in sorted(repo_licenses.iterdir(), key=lambda p: p.name.lower()):
                if item.is_file() and not item.is_symlink() and item.suffix.lower() in {".txt", ".md"}:
                    rel = f"licenses/{item.name}"
                    license_entries.append(
                        f'<li><a href="{html.escape(rel)}">{html.escape(rel)}</a></li>'
                    )
        if archive is not None and source_url:
            source_html = (
                '<p>The matching Corresponding Source archive is '
                '<a href="quickcuts-source.tar.gz">quickcuts-source.tar.gz</a> '
                'and is also available at '
                f'<a href="{html.escape(source_url)}">{html.escape(source_url)}</a>.</p>'
            )
        elif archive is not None:
            source_html = (
                '<p>The matching Corresponding Source archive is '
                '<a href="quickcuts-source.tar.gz">quickcuts-source.tar.gz</a>.</p>'
            )
        elif source_url:
            source_html = (
                '<p>The matching Corresponding Source is available at '
                f'<a href="{html.escape(source_url)}">{html.escape(source_url)}</a>.</p>'
            )
        else:
            source_html = (
                '<p>This is a source build. The matching Corresponding Source is the '
                'QuickCuts source tree this build was produced from; set '
                '<code>QUICKCUTS_SOURCE_URL</code> or <code>QUICKCUTS_SOURCE_ARCHIVE</code> '
                'to publish a direct link or archive.</p>'
            )
        notices = "\n".join(
            f'<li><a href="{html.escape(name)}">{html.escape(name)}</a></li>'
            for name in _SOURCE_NOTICE_FILES
            if (repo_root / name).is_file()
        )
        document = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>QuickCuts licenses and source</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; }}
    code {{ background: #f3f3f3; padding: 0.1rem 0.25rem; }}
  </style>
</head>
<body>
  <h1>QuickCuts licenses and source</h1>
  <p>QuickCuts is free software licensed under <code>AGPL-3.0-only</code>
  (GNU Affero General Public License v3 only). See
  <a href="LICENSE">LICENSE</a> for the full license text.</p>
  {source_html}
  <h2>Project notices</h2>
  <ul>
{notices}
  </ul>
  <h2>Third-party notices</h2>
  <ul>
{chr(10).join(license_entries)}
  </ul>
  <p>Optional engines and models are not bundled. See
  <a href="licenses/OPTIONAL_ENGINES.md">licenses/OPTIONAL_ENGINES.md</a>.
  These notices are informational and do not constitute legal clearance.</p>
  <p><a href="/">Back to QuickCuts</a></p>
</body>
</html>
"""
        return HTMLResponse(document)

    @app.get("/licenses")
    @app.get("/licenses/")
    @app.get("/licenses/{license_path:path}")
    def serve_licenses(license_path: str = ""):
        # AGPLv3 section 13: license notices and Corresponding Source must stay
        # publicly reachable, including when remote token auth is enabled.
        packaged_dir = static_dir / "licenses"
        if packaged_dir.is_dir():
            if not license_path:
                index = _safe_license_file(packaged_dir, "index.html")
                if index is None:
                    raise HTTPException(status_code=404, detail="License index not found")
                return FileResponse(index)
            candidate = _safe_license_file(packaged_dir, license_path)
            if candidate is None:
                raise HTTPException(status_code=404, detail="License file not found")
            return FileResponse(candidate)

        if not license_path or license_path == "index.html":
            return _source_license_index()
        if license_path == "quickcuts-source.tar.gz":
            archive = _source_archive_path()
            if archive is None:
                raise HTTPException(status_code=404, detail="Source archive not available")
            return FileResponse(
                archive,
                media_type="application/gzip",
                filename="quickcuts-source.tar.gz",
            )
        if license_path in _SOURCE_NOTICE_FILES:
            candidate = _safe_license_file(repo_root, license_path)
            if candidate is not None:
                return FileResponse(candidate)
        if license_path.startswith("licenses/"):
            candidate = _safe_license_file(repo_root / "licenses", license_path[len("licenses/"):])
            if candidate is not None:
                return FileResponse(candidate)
        raise HTTPException(status_code=404, detail="License file not found")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="Not found")
        if full_path == "licenses" or full_path.startswith("licenses/"):
            raise HTTPException(status_code=404, detail="Not found")
        if not index_file.is_file():
            raise HTTPException(status_code=404, detail="Frontend build not found")
        candidate = (static_dir / full_path).resolve()
        try:
            candidate.relative_to(static_dir.resolve())
        except ValueError:
            candidate = index_file
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index_file)

    return app


app = create_app()
