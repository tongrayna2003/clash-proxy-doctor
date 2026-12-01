"""Select a backend. New systems provide _plat_<sys.platform>.Backend."""
import importlib
import sys
from _plat_base import Platform


def load(name=None) -> Platform:
    name = name or sys.platform
    suffix = {"win32": "win", "darwin": "mac"}.get(name, name)
    module = "_plat_" + suffix
    try:
        return importlib.import_module(module).Backend()
    except ModuleNotFoundError as exc:
        if exc.name != module:
            raise
        raise SystemExit(f"尚未支持此平台：{name}") from None


PLAT = load()
