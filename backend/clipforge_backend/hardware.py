"""Hardware discovery and FFmpeg encoder selection for QuickCuts.

GPU availability is never inferred from ``/dev/kfd`` or an encoder list alone:
each VAAPI render device is exercised with a real encode before it is offered.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Settings
from .errors import PipelineError


class HardwareSelectionError(PipelineError):
    """Raised when an explicitly requested encoder/GPU cannot be used."""

    def __init__(self, message: str, *, can_retry_cpu: bool = True) -> None:
        super().__init__(message)
        self.can_retry_cpu = can_retry_cpu


@dataclass
class GpuDevice:
    id: str
    name: str
    pci_bus: str
    vendor_id: str
    device_id: str
    render_device: str
    card_device: str | None
    driver: str
    gfx_version: str | None
    permissions: str
    rocm_index: str | None = None


@dataclass
class VaapiTestResult:
    ok: bool
    error: str | None = None
    command: list[str] | None = None


@dataclass
class EncoderChoice:
    kind: str  # "vaapi" or "libx264"
    encoder: str
    device: str | None
    gpu_id: str | None
    label: str


@dataclass
class RenderOutcome:
    encoder: str
    device: str | None = None
    gpu_id: str | None = None
    fallback_reason: str | None = None


_vaapi_cache: dict[tuple[str, str], VaapiTestResult] = {}
_vaapi_lock = threading.Lock()


def _read_uevent(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def _rocm_info() -> tuple[dict[str, dict], dict[str, dict]]:
    """Return (product-by-card, bus-by-card) from rocm-smi when available."""
    binary = shutil.which("rocm-smi")
    if not binary:
        return {}, {}
    products: dict[str, dict] = {}
    buses: dict[str, dict] = {}
    for flag, target in (("--showproductname", products), ("--showbus", buses)):
        try:
            proc = subprocess.run(
                [binary, flag, "--json"],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                if isinstance(data, dict):
                    target.update({k: v for k, v in data.items() if isinstance(v, dict)})
        except Exception:
            continue
    return products, buses


def _find_card_for_device(device_dir: Path) -> str | None:
    drm_root = Path("/sys/class/drm")
    try:
        for entry in sorted(drm_root.iterdir()):
            if not re.fullmatch(r"card\d+", entry.name):
                continue
            try:
                if (entry / "device").resolve() == device_dir:
                    return entry.name
            except OSError:
                continue
    except OSError:
        pass
    return None


def discover_gpus(ffmpeg_bin: str = "ffmpeg") -> list[GpuDevice]:
    """Discover AMD DRM render devices with stable PCI identifiers."""
    del ffmpeg_bin  # reserved for future probing hooks; discovery is sysfs-based
    products, buses = _rocm_info()
    bus_to_card: dict[str, str] = {}
    for card, info in buses.items():
        bus = str(info.get("PCI Bus") or "").strip().lower()
        if bus:
            bus_to_card[bus] = card

    gpus: list[GpuDevice] = []
    drm_root = Path("/sys/class/drm")
    try:
        render_entries = sorted(
            (p for p in drm_root.iterdir() if re.fullmatch(r"renderD\d+", p.name)),
            key=lambda p: int(p.name.replace("renderD", "")),
        )
    except OSError:
        return []
    for entry in render_entries:
        try:
            device_dir = (entry / "device").resolve()
        except OSError:
            continue
        if not device_dir.is_dir():
            continue
        uevent = _read_uevent(device_dir / "uevent")
        vendor = str(uevent.get("PCI_ID", "")).split(":")[0].lower()
        if vendor and vendor != "1002":
            continue
        pci_bus = str(uevent.get("PCI_SLOT_NAME", "")).lower()
        if not pci_bus:
            pci_bus = f"render:{entry.name}"
        card = _find_card_for_device(device_dir)
        rocm_card = bus_to_card.get(pci_bus)
        product = products.get(rocm_card or "", {})
        name = (
            product.get("Card Series")
            or product.get("Card model")
            or product.get("Card SKU")
            or f"AMD GPU {uevent.get('PCI_ID', '')}".strip()
        )
        render_path = Path("/dev/dri") / entry.name
        if not render_path.exists():
            permissions = "missing"
        elif os.access(render_path, os.R_OK | os.W_OK):
            permissions = "ok"
        else:
            permissions = "denied"
        gpus.append(
            GpuDevice(
                id=pci_bus,
                name=str(name),
                pci_bus=pci_bus,
                vendor_id=vendor or "1002",
                device_id=str(uevent.get("PCI_ID", "")).split(":")[-1].lower(),
                render_device=str(render_path),
                card_device=f"/dev/dri/{card}" if card else None,
                driver=str(uevent.get("DRIVER", "")),
                gfx_version=product.get("GFX Version"),
                permissions=permissions,
                rocm_index=rocm_card,
            )
        )
    return gpus


def detect_ffmpeg_capabilities(ffmpeg_bin: str = "ffmpeg") -> dict:
    resolved = shutil.which(ffmpeg_bin) or ffmpeg_bin
    capabilities = {
        "path": resolved,
        "available": False,
        "version": None,
        "encoders": [],
        "h264_vaapi": False,
        "libx264": False,
        "aac": False,
        "ass_filter": False,
        "vaapi": False,
    }
    try:
        version = subprocess.run(
            [resolved, "-hide_banner", "-version"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if version.returncode != 0:
            return capabilities
        first = (version.stdout or version.stderr or "").splitlines()
        capabilities["version"] = first[0].strip() if first else None
        encoders = subprocess.run(
            [resolved, "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=8, check=False,
        )
        enc_text = encoders.stdout or ""
        names = set(re.findall(r"^\s*[A-Z.]{6}\s+(\S+)", enc_text, re.MULTILINE))
        capabilities["encoders"] = sorted(names)
        capabilities["h264_vaapi"] = "h264_vaapi" in names
        capabilities["libx264"] = "libx264" in names
        capabilities["aac"] = "aac" in names
        filters = subprocess.run(
            [resolved, "-hide_banner", "-filters"],
            capture_output=True, text=True, timeout=8, check=False,
        )
        capabilities["ass_filter"] = bool(
            re.search(r"^\s*[A-Z.]+\s+ass\s+", filters.stdout or "", re.MULTILINE)
        )
        capabilities["vaapi"] = bool(
            re.search(r"vaapi", enc_text + "\n" + (filters.stdout or ""), re.I)
        )
        capabilities["available"] = True
    except Exception:
        return capabilities
    return capabilities


def test_vaapi_encoder(
    device: str,
    ffmpeg_bin: str = "ffmpeg",
    *,
    width: int = 1080,
    height: int = 1920,
    frames: int = 30,
    raw_bgr: bool = False,
    use_cache: bool = False,
) -> VaapiTestResult:
    """Run a real VAAPI encode on ``device`` and report success/failure."""
    resolved = shutil.which(ffmpeg_bin) or ffmpeg_bin
    cache_key = (resolved, f"{device}:{width}x{height}:{frames}:{int(raw_bgr)}")
    if use_cache:
        with _vaapi_lock:
            cached = _vaapi_cache.get(cache_key)
        if cached is not None:
            return cached
    if not Path(device).exists():
        result = VaapiTestResult(False, f"Render device not found: {device}")
        if use_cache:
            with _vaapi_lock:
                _vaapi_cache[cache_key] = result
        return result
    if not os.access(device, os.R_OK | os.W_OK):
        result = VaapiTestResult(False, f"Permission denied for render device: {device}")
        if use_cache:
            with _vaapi_lock:
                _vaapi_cache[cache_key] = result
        return result

    if raw_bgr:
        cmd = [
            resolved, "-v", "error", "-vaapi_device", device,
            "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{width}x{height}", "-r", "30", "-i", "-",
            "-vf", "format=nv12,hwupload",
            "-c:v", "h264_vaapi", "-b:v", "8M", "-maxrate", "12M", "-bufsize", "16M",
            "-f", "null", "-",
        ]
        frame = bytes(width * height * 3)
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            assert proc.stdin is not None
            try:
                for _ in range(frames):
                    proc.stdin.write(frame)
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            proc.stdin = None
            _, err = proc.communicate(timeout=30)
            ok = proc.returncode == 0
            result = VaapiTestResult(
                ok,
                None if ok else (err.decode("utf-8", errors="replace").strip() or "VAAPI encode failed"),
                cmd,
            )
        except Exception as exc:
            result = VaapiTestResult(False, str(exc), cmd)
    else:
        cmd = [
            resolved, "-v", "error", "-vaapi_device", device,
            "-f", "lavfi", "-i", f"color=size={width}x{height}:rate=30",
            "-frames:v", str(frames), "-vf", "format=nv12,hwupload",
            "-c:v", "h264_vaapi", "-b:v", "8M", "-maxrate", "12M", "-bufsize", "16M",
            "-f", "null", "-",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
            ok = proc.returncode == 0
            result = VaapiTestResult(
                ok,
                None if ok else ((proc.stderr or "").strip() or "VAAPI encode failed"),
                cmd,
            )
        except Exception as exc:
            result = VaapiTestResult(False, str(exc), cmd)
    if use_cache:
        with _vaapi_lock:
            _vaapi_cache[cache_key] = result
    return result


def get_available_encoders(settings: Settings) -> list[dict]:
    caps = detect_ffmpeg_capabilities(settings.ffmpeg_bin)
    encoders: list[dict] = [
        {"id": "auto", "kind": "auto", "label": "Automatic", "available": True}
    ]
    if caps.get("h264_vaapi"):
        for gpu in discover_gpus(settings.ffmpeg_bin):
            test = test_vaapi_encoder(gpu.render_device, settings.ffmpeg_bin, frames=8, use_cache=True)
            encoders.append(
                {
                    "id": gpu.id,
                    "kind": "vaapi",
                    "label": f"{gpu.name} ({gpu.render_device})",
                    "device": gpu.render_device,
                    "available": bool(test.ok and gpu.permissions == "ok"),
                    "error": test.error,
                }
            )
    encoders.append(
        {
            "id": "libx264",
            "kind": "libx264",
            "label": "CPU (libx264)",
            "available": bool(caps.get("libx264")),
        }
    )
    return encoders


def select_video_encoder(preference: str | None, settings: Settings) -> EncoderChoice:
    pref = (preference or "auto").strip()
    lowered = pref.lower()
    if lowered in ("libx264", "cpu", "software"):
        return EncoderChoice(
            kind="libx264", encoder="libx264", device=None, gpu_id=None,
            label="CPU (libx264)",
        )
    gpus = discover_gpus(settings.ffmpeg_bin)
    if lowered in ("", "auto"):
        for gpu in gpus:
            if gpu.permissions != "ok":
                continue
            test = test_vaapi_encoder(
                gpu.render_device, settings.ffmpeg_bin, frames=8, use_cache=True
            )
            if test.ok:
                return EncoderChoice(
                    kind="vaapi", encoder="h264_vaapi", device=gpu.render_device,
                    gpu_id=gpu.id, label=f"{gpu.name} ({gpu.render_device})",
                )
        return EncoderChoice(
            kind="libx264", encoder="libx264", device=None, gpu_id=None,
            label="CPU (libx264)",
        )

    match = next(
        (
            gpu
            for gpu in gpus
            if lowered in (
                gpu.id.lower(),
                gpu.render_device.lower(),
                Path(gpu.render_device).name.lower(),
            )
        ),
        None,
    )
    if match is None:
        raise HardwareSelectionError(
            f"Selected video GPU is not available: {pref}. Retry with CPU encoding.",
            can_retry_cpu=True,
        )
    if match.permissions != "ok":
        raise HardwareSelectionError(
            f"No permission to use {match.render_device} ({match.name}). "
            "Check the render group permissions or retry with CPU encoding.",
            can_retry_cpu=True,
        )
    test = test_vaapi_encoder(match.render_device, settings.ffmpeg_bin, frames=8, use_cache=True)
    if not test.ok:
        raise HardwareSelectionError(
            f"Hardware encoding failed on {match.name} ({match.render_device}): "
            f"{test.error}. Retry with CPU encoding.",
            can_retry_cpu=True,
        )
    return EncoderChoice(
        kind="vaapi", encoder="h264_vaapi", device=match.render_device,
        gpu_id=match.id, label=f"{match.name} ({match.render_device})",
    )


def get_hardware_status(settings: Settings) -> dict:
    gpus = discover_gpus(settings.ffmpeg_bin)
    caps = detect_ffmpeg_capabilities(settings.ffmpeg_bin)
    gpu_dicts: list[dict] = []
    for gpu in gpus:
        test = None
        if gpu.permissions == "ok" and caps.get("h264_vaapi"):
            test = test_vaapi_encoder(
                gpu.render_device, settings.ffmpeg_bin, frames=8, raw_bgr=True, use_cache=True
            )
        item = asdict(gpu)
        item["vaapi_encode"] = bool(test.ok) if test is not None else False
        item["vaapi_error"] = test.error if test is not None else None
        gpu_dicts.append(item)
    try:
        selected = asdict(select_video_encoder(settings.video_encoder, settings))
    except HardwareSelectionError as exc:
        selected = {"kind": "error", "error": str(exc), "canRetryCpu": exc.can_retry_cpu}
    try:
        from . import runtime_resolver

        rocm_runtime = runtime_resolver.resolve_runtime(settings, use_cache=True).describe()
    except Exception as exc:  # diagnostics must never break hardware status
        rocm_runtime = {"ok": False, "error": str(exc)}
    return {
        "gpus": gpu_dicts,
        "ffmpeg": caps,
        "encoders": get_available_encoders(settings),
        "selected": selected,
        "rocmRuntime": rocm_runtime,
        "cpuFallbackAllowed": bool(settings.allow_cpu_fallback),
    }
