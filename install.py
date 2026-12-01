#!/usr/bin/env python3
"""Install the CLI and skill into a user-owned directory using the standard library."""
import argparse
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description="安装 clash-proxy-doctor 的脚本和 Skill")
    parser.add_argument("--dest", type=Path, default=Path.home() / ".codex/skills/clash-proxy-doctor")
    dest = parser.parse_args().dest.expanduser().resolve()
    files = [ROOT / name for name in ("SKILL.md", "README.md", "LICENSE")]
    files += sorted((ROOT / "scripts").glob("*.py")) + sorted((ROOT / "references").glob("*.md"))
    if dest.exists():
        if all((dest / p.relative_to(ROOT)).is_file() and (dest / p.relative_to(ROOT)).read_bytes() == p.read_bytes() for p in files):
            print(f"当前版本已安装：{dest}")
            return 0
        parser.error("目标已存在且内容不同。请先备份原目录，或用 --dest 选择新目录。")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "skill"
        for path in files:
            target = stage / path.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        stage.rename(dest)
    print(f"已安装：{dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
