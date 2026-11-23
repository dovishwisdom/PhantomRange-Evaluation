"""Load the unchanged, approved D1/D3 reference implementations by content hash."""

from functools import lru_cache
import hashlib
import importlib.util
from pathlib import Path
import sys


APPROVED = {
    "notes/research/D1/r1/samplers.py": "62e389d406c41ff91319da17ae1bb681e0857776150344094cd1a0f0138a2ff1",
    "notes/research/D1/r1/verify_samplers.py": "dedae335f292347164cb70ae011b26ddfd2c7af347a2c1a9994c635c292f7448",
    "notes/research/D2/r1/verify_interface.py": "c4aa2e4e28b3d359a0036061bd7bd34d5248d07f5a7689cfd3071f7132819f81",
    "notes/research/D3/r1/verify_bounds.py": "fcd0ba6aa3068f40216a7b94b192b36ff4125e49599796eb8c9ff675012cdefe",
}


@lru_cache(maxsize=1)
def repo_root() -> Path:
    for root in Path(__file__).resolve().parents:
        if (root / "notes/research/D1/r1/samplers.py").is_file():
            return root
    raise FileNotFoundError("Use a complete repository checkout or the supplied experiment bundle")


def checked_path(relative: str) -> Path:
    path = repo_root() / relative
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != APPROVED[relative]:
        raise RuntimeError(f"Approved reference has changed: {relative}; expected {APPROVED[relative]}, got {actual}")
    return path


@lru_cache(maxsize=2)
def _load(relative: str):
    path = checked_path(relative)
    name = "_d4_reference_" + APPROVED[relative]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_d1():
    return _load("notes/research/D1/r1/samplers.py")


def load_d3():
    return _load("notes/research/D3/r1/verify_bounds.py")
