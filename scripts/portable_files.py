"""Collect only application resources and installed production distributions."""
from collections import deque
from importlib import metadata
from pathlib import Path
import hashlib
import base64
from concurrent.futures import ThreadPoolExecutor
import os
import shutil
import subprocess
import tempfile
import sys

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
ENTRIES = ("启动智租博弈.bat", "配置模型服务.bat", ".env.example", "首次使用说明.md",
           "LICENSE", "backend/__init__.py", "frontend-web/index.html")
SCRIPTS = ("bootstrap.cmd", "launcher.py", "launcher_files.py", "windows_runtime.py",
           "configure_models.py", "start.py", "init_kb.py")
TREES = {
    "backend/app": {".py", ".json", ".txt", ".jinja", ".html"},
    "backend/data/laws": {".json"},
    "backend/data/scenarios": {".json"},
    "frontend-web": set(".html .css .js .mjs .json .svg .png .jpg .jpeg .webp .ico .woff .woff2 .ttf".split()),
}
SKIP = {"tests", "test", "docs", "node_modules", "__pycache__", "chroma_db", "venv"}
BASE = ("python.exe", "python3.dll", "python312.dll", "vcruntime140.dll",
        "vcruntime140_1.dll", "LICENSE.txt")


def checked(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"拒绝链接或联接点 {path}")
    return path


def walk(folder, skip=()):
    with os.scandir(checked(folder)) as entries:
        for entry in entries:
            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                raise ValueError(f"拒绝链接或联接点 {entry.path}")
            if entry.name.lower() in skip:
                continue
            if entry.is_dir(follow_symlinks=False):
                yield from walk(Path(entry.path), skip)
            elif entry.is_file(follow_symlinks=False):
                yield Path(entry.path)


def app_files(root):
    checked(root / "backend")
    checked(root / "scripts")
    for name in (*ENTRIES, *("scripts/" + f for f in SCRIPTS)):
        p = root / name
        checked(p.parent)
        yield checked(p)
    for name, suffixes in TREES.items():
        folder = root / name
        checked(folder.parent)
        for p in walk(folder, SKIP):
            if p == root / "frontend-web/index.html":
                continue
            if any(part.startswith(".") for part in p.relative_to(folder).parts):
                continue
            if p.suffix.lower() in {".md", ".map", ".pyc", ".pyo", ".log", ".tmp", ".bak"}:
                continue
            if p.name.lower().startswith(("test_", "conftest.")) or p.name.endswith("_test.py"):
                continue
            if p.suffix.lower() not in suffixes and not p.name.lower().endswith("-license.txt"):
                raise ValueError(f"请核对新增运行资源 {p}")
            yield p


def requirements(lines):
    test = False
    for raw in lines:
        line = raw.strip()
        if line == "# test-only":
            test = True
        elif line and not line.startswith("#"):
            if not test:
                yield Requirement(line)
            test = False


class MissingDependency(ValueError):
    pass


def closure(direct, installed):
    queue = deque(direct)
    selected = {}
    seen = set()
    while queue:
        req = queue.popleft()
        name = canonicalize_name(req.name)
        if req.marker and not req.marker.evaluate({"extra": ""}):
            continue
        dist = installed.get(name)
        if req.url:
            raise ValueError("不支持直接 URL 安装来源")
        if not dist or not req.specifier.contains(dist.version, prereleases=True):
            raise MissingDependency(f"请先更新开发环境依赖并重试，未满足 {req}")
        selected[name] = dist
        for extra in sorted({""} | req.extras):
            if (name, extra) in seen:
                continue
            seen.add((name, extra))
            for item in dist.requires or ():
                child = Requirement(item)
                if child.marker and not child.marker.evaluate({"extra": extra}):
                    continue
                child.marker = None
                queue.append(child)
    return selected


def copy_file(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if dest.read_bytes() != src.read_bytes():
            raise ValueError(f"文件冲突 {dest}")
        return
    shutil.copyfile(src, dest)


def copy_python(out):
    base = Path(sys.base_prefix).resolve()
    home = out / "python"
    for name in BASE:
        copy_file(checked(base / name), home / name)
    pending = {}
    for folder in ("DLLs", "Lib"):
        for p in walk(base / folder, {"site-packages", "__pycache__", "test", "ensurepip", "idlelib"}):
            if p.suffix.lower() not in {".pyc", ".pyo"}:
                pending[home / p.relative_to(base)] = p
    site = checked(Path(sys.prefix) / "Lib/site-packages").resolve()
    direct = list(requirements((ROOT / "requirements.txt").read_text("utf8").splitlines()))
    try:
        selected = resolve(site, direct)
    except MissingDependency:
        # Resolve missing/new requirements outside the project environment.
        with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
            site = install_isolated(Path(tmp), direct)
            return copy_packages(site, resolve(site, direct), pending, home)
    return copy_packages(site, selected, pending, home)


def resolve(site, direct):
    installed = {canonicalize_name(d.name): d for d in metadata.distributions(path=[str(site)])}
    return closure(direct, installed)


def install_isolated(folder, direct):
    if any(r.url for r in direct):
        raise ValueError("不支持直接 URL 安装来源")
    print("开发环境尚未满足生产要求，正在临时环境联网安装发行包…", flush=True)
    python = [sys.executable, "-I", "-B", "-X", "utf8", "-m"]
    subprocess.run([*python, "venv", "--without-pip", str(folder)], check=True)
    subprocess.run([*python, "pip", "--isolated", "--python", str(folder / "Scripts/python.exe"),
                    "install", "--only-binary=:all:", "--disable-pip-version-check", "--no-compile",
                    *map(str, direct)], check=True)
    return (folder / "Lib/site-packages").resolve()


def copy_packages(site, selected, pending, home):
    for name, dist in sorted(selected.items()):
        files = dist.files
        if not files or dist.read_text("direct_url.json"):
            raise ValueError(f"请使用带 RECORD 的正式发行包 {name}")
        for entry in files:
            rel = Path(entry)
            if rel.parts[:3] == ("..", "..", "Scripts") or rel.suffix.lower() in {".pyc", ".pyo"}:
                continue
            if (rel.anchor or ".." in rel.parts or ":" in str(rel) or rel.suffix.lower() == ".pth"
                    or rel.name.lower() in {".env", "pyvenv.cfg", "sitecustomize.py", "usercustomize.py"}):
                raise ValueError(f"请核对依赖路径 {name} {rel}")
            src = checked(site / rel)
            if not src.resolve().is_relative_to(site):
                raise ValueError(f"依赖越界 {name} {rel}")
            if entry.hash and entry.hash.mode == "sha256":
                actual = base64.urlsafe_b64encode(bytes.fromhex(digest(src))).rstrip(b"=").decode()
                if actual != entry.hash.value:
                    raise ValueError(f"依赖内容与安装记录不符 {name} {rel}")
            dest = home / "Lib/site-packages" / rel
            if dest in pending and pending[dest] != src:
                raise ValueError(f"重复依赖路径 {rel}")
            pending[dest] = src
    with ThreadPoolExecutor(max_workers=8) as pool:
        for _ in pool.map(copy_file, pending.values(), pending.keys()):
            pass
    return {name: d.version for name, d in sorted(selected.items())}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inventory(out, secrets):
    def scan(p):
        rel = p.relative_to(out).as_posix()
        data = p.read_bytes()
        if any(key in data for key in secrets):
            raise ValueError(f"文件包含本地密钥 {rel}")
        if rel.endswith((".bat", ".cmd")) and b"\n" in data.replace(b"\r\n", b""):
            raise ValueError(f"批处理文件需要 CRLF {rel}")
        return rel, hashlib.sha256(data).hexdigest()

    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(sorted(pool.map(scan, walk(out))))
