"""Generate and import Python bindings for the emulator's gRPC controller."""

from __future__ import annotations

import hashlib
import importlib
import os
import sys
from pathlib import Path
from types import ModuleType

from . import REPO_ROOT

GENERATED = REPO_ROOT / "e2e/.generated"
VENDORED_PROTO = REPO_ROOT / "e2e/proto/emulator_controller.proto"


def proto_path() -> Path:
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if sdk:
        candidate = Path(sdk) / "emulator/lib/emulator_controller.proto"
        if candidate.exists():
            return candidate
    return VENDORED_PROTO


def load() -> tuple[ModuleType, ModuleType]:
    """Returns (emulator_controller_pb2, emulator_controller_pb2_grpc)."""
    proto = proto_path()
    out = GENERATED / hashlib.sha256(proto.read_bytes()).hexdigest()[:16]
    if not (out / "emulator_controller_pb2_grpc.py").exists():
        import grpc_tools
        from grpc_tools import protoc

        out.mkdir(parents=True, exist_ok=True)
        include = Path(grpc_tools.__file__).parent / "_proto"
        rc = protoc.main([
            "protoc",
            f"-I{proto.parent}",
            f"-I{include}",
            f"--python_out={out}",
            f"--grpc_python_out={out}",
            proto.name,
        ])
        if rc != 0:
            raise RuntimeError(f"protoc failed for {proto} (exit {rc})")
    if str(out) not in sys.path:
        sys.path.insert(0, str(out))
    pb2 = importlib.import_module("emulator_controller_pb2")
    pb2_grpc = importlib.import_module("emulator_controller_pb2_grpc")
    return pb2, pb2_grpc
