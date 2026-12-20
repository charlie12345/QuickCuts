"""Isolated ROCm Whisper worker.

Modes:
  --probe / --verify / --audio ...   one-shot JSON output (setup & diagnostics)
  --serve                            persistent JSON-lines worker that keeps the
                                     selected model loaded in GPU memory
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

# Deterministic greedy decoding. OpenAI Whisper's default temperature tuple
# escalates to sampling on repeated speech, which can produce unrelated text.
# Previous-text conditioning was evaluated on both GPUs and kept because it
# remained stable without degenerate loops on repeated speech and silence.
_DECODE_OPTIONS: dict[str, Any] = {
    "temperature": 0.0,
    "condition_on_previous_text": True,
}


def probe() -> dict:
    try:
        import torch
    except Exception as exc:
        return {"ok": False, "error": f"torch unavailable: {exc}"}
    if not torch.cuda.is_available():
        return {
            "ok": False,
            "error": "ROCm GPU not available to PyTorch",
            "torch": torch.__version__,
            "hip": getattr(torch.version, "hip", None),
        }
    devices = []
    for i in range(torch.cuda.device_count()):
        props = torch.cuda.get_device_properties(i)
        devices.append(
            {
                "index": i,
                "name": torch.cuda.get_device_name(i),
                "arch": getattr(props, "gcnArchName", None),
                "totalMemory": props.total_memory,
            }
        )
    return {
        "ok": True,
        "torch": torch.__version__,
        "hip": getattr(torch.version, "hip", None),
        "gpuCount": len(devices),
        "devices": devices,
    }


def _select_device(torch: Any, device_index: int) -> str:
    """Validate the requested GPU index and make it the current HIP device.

    PyTorch/ROCm may otherwise initialize the primary context on device 0 and
    later run kernels/alignment on device 1, which crashes with a GPU memory
    access fault on multi-GPU hosts.  Always set the device explicitly before
    loading a model or running inference.
    """
    if not torch.cuda.is_available():
        raise RuntimeError("ROCm GPU not available to PyTorch")
    count = int(torch.cuda.device_count())
    if device_index < 0 or device_index >= count:
        raise RuntimeError(
            f"Requested GPU index {device_index} is not available (found {count})"
        )
    torch.cuda.set_device(device_index)
    return f"cuda:{device_index}"


def verify(args: argparse.Namespace) -> dict:
    """Run a real GPU inference pass on a short synthetic clip."""
    import numpy as np
    import torch
    import whisper

    device = _select_device(torch, args.device_index)
    model = whisper.load_model(args.model, device=device, download_root=args.cache_dir)
    audio = np.zeros(16000, dtype=np.float32)
    _select_device(torch, args.device_index)
    result = model.transcribe(
        audio, fp16=True, language="en", **_DECODE_OPTIONS
    )
    return {
        "ok": True,
        "device": device,
        "torch": torch.__version__,
        "hip": getattr(torch.version, "hip", None),
        "segments": len(result.get("segments", []) or []),
    }


def _segments_payload(result: dict) -> list[dict]:
    segments = []
    for seg in result.get("segments", []) or []:
        segments.append(
            {
                "text": seg.get("text", ""),
                "start": seg.get("start", 0.0),
                "end": seg.get("end", 0.0),
                "words": [
                    {
                        "word": w.get("word", ""),
                        "start": w.get("start", 0.0),
                        "end": w.get("end", 0.0),
                    }
                    for w in seg.get("words", []) or []
                ],
            }
        )
    return segments


def transcribe(args: argparse.Namespace) -> dict:
    import torch
    import whisper

    device = _select_device(torch, args.device_index)
    model = whisper.load_model(args.model, device=device, download_root=args.cache_dir)
    _select_device(torch, args.device_index)
    result = model.transcribe(
        args.audio, word_timestamps=True, fp16=True, **_DECODE_OPTIONS
    )
    return {
        "segments": _segments_payload(result),
        "device": device,
        "torch": torch.__version__,
    }


class _ServeState:
    def __init__(self, cache_dir: str, device_index: int) -> None:
        self.cache_dir = cache_dir
        self.device_index = device_index
        self.model_name: str | None = None
        self.model: Any = None
        self.torch: Any = None
        self.whisper: Any = None

    @property
    def device(self) -> str:
        return f"cuda:{self.device_index}"

    def _ensure_imports(self) -> None:
        if self.torch is not None and self.whisper is not None:
            return
        import torch
        import whisper

        _select_device(torch, self.device_index)
        self.torch = torch
        self.whisper = whisper

    def unload(self) -> None:
        if self.model is not None:
            self.model = None
            self.model_name = None
            try:
                if self.torch is not None:
                    self.torch.cuda.empty_cache()
            except Exception:
                pass

    def load(self, model_name: str) -> tuple[bool, float]:
        self._ensure_imports()
        if self.model is not None and self.model_name == model_name:
            return False, 0.0
        self.unload()
        started = time.perf_counter()
        _select_device(self.torch, self.device_index)
        self.model = self.whisper.load_model(
            model_name, device=self.device, download_root=self.cache_dir
        )
        self.model_name = model_name
        return True, time.perf_counter() - started

    def handle(self, request: dict) -> dict:
        cmd = str(request.get("cmd") or "")
        if cmd == "ping":
            return {
                "ok": True,
                "loaded": self.model is not None,
                "model": self.model_name,
                "device": self.device,
            }
        if cmd == "unload":
            self.unload()
            return {"ok": True, "loaded": False, "model": None}
        if cmd == "load":
            model_name = str(request.get("model") or "")
            cold, load_sec = self.load(model_name)
            return {
                "ok": True,
                "loaded": True,
                "model": self.model_name,
                "coldStart": cold,
                "loadSeconds": load_sec,
                "device": self.device,
            }
        if cmd == "transcribe":
            audio = str(request.get("audio") or "")
            model_name = str(request.get("model") or "")
            cold, load_sec = self.load(model_name)
            started = time.perf_counter()
            _select_device(self.torch, self.device_index)
            result = self.model.transcribe(
                audio, word_timestamps=True, fp16=True, **_DECODE_OPTIONS
            )
            transcribe_sec = time.perf_counter() - started
            return {
                "ok": True,
                "segments": _segments_payload(result),
                "device": self.device,
                "model": self.model_name,
                "coldStart": cold,
                "loadSeconds": load_sec,
                "transcribeSeconds": transcribe_sec,
                "torch": getattr(self.torch, "__version__", None),
                "hip": getattr(getattr(self.torch, "version", None), "hip", None),
            }
        if cmd == "shutdown":
            self.unload()
            return {"ok": True, "shutdown": True}
        raise RuntimeError(f"Unknown command: {cmd}")


def serve(args: argparse.Namespace) -> int:
    state = _ServeState(args.cache_dir, args.device_index)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        request_id = None
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise RuntimeError("Request must be a JSON object")
            request_id = request.get("id")
            payload = state.handle(request)
            payload["id"] = request_id
            print(json.dumps(payload), flush=True)
            if payload.get("shutdown"):
                return 0
        except Exception as exc:
            print(
                json.dumps({"id": request_id, "ok": False, "error": str(exc)}),
                flush=True,
            )
    return 0


def main() -> int:
    # Never leave large CPU/GPU crash dumps behind if a runtime fault occurs.
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except Exception:
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--audio")
    parser.add_argument("--model", default="base.en")
    parser.add_argument("--cache-dir", default="")
    parser.add_argument("--device-index", type=int, default=0)
    args = parser.parse_args()
    if args.serve:
        return serve(args)
    try:
        if args.probe:
            payload = probe()
        elif args.verify:
            payload = verify(args)
        else:
            payload = transcribe(args)
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
