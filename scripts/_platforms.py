"""Select one OS backend. An additional OS can supply _plat_<sys.platform>.py."""
import importlib
import os
import subprocess
import sys


def load(name=None):
    name = name or sys.platform
    suffix = {"darwin": "mac", "win32": "win"}.get(name, name)
    try:
        return importlib.import_module("_plat_" + suffix)
    except ModuleNotFoundError as exc:
        if exc.name != "_plat_" + suffix:
            raise
        raise SystemExit(f"尚未支持此平台：{name}") from None


def command(*args, optional=False):
    """Run an OS command without a shell. Never expose tool output on errors."""
    try:
        proc = subprocess.run(args, capture_output=True, timeout=15,
                              env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        if optional:
            return ""
        raise RuntimeError(f"{args[0]} 无法执行或超时") from None
    output = proc.stdout.decode("utf-8", "replace")
    if proc.returncode or "** Error:" in output or "authorization was denied" in output.lower():
        if optional:
            return ""
        raise RuntimeError(f"{args[0]} {args[1]} 执行失败，请检查网络服务和系统授权")
    return output.strip()
