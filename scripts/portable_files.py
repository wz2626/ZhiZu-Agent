"""Collect only application resources and installed production distributions."""
from collections import deque
from importlib import metadata
from pathlib import Path
import hashlib
import base64
from concurrent.futures import ThreadPoolExecutor
import os
import re
import struct
import shutil
import subprocess
import tempfile
import sys

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from windows_runtime import CRT_FILES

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
BASE = ("python.exe", "python3.dll", "python312.dll", "LICENSE.txt")
CRT_STAGE = ROOT / "scripts/windows/x64/Microsoft.VC145.CRT"
CRT_NOTICE = "VC-CRT-NOTICE.txt"
# Current Windows wheels include components linked with MSVC 14.51.
MIN_CRT = (14, 51)


def crt_version(paths):
    # Use Windows' signature and file-version APIs. Paths are data, never shell code.
    script = r"""
$ErrorActionPreference = 'Stop'
foreach ($file in ($env:ZHIZU_CRT_FILES -split ';')) {
    $sig = Get-AuthenticodeSignature -LiteralPath $file
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch '(^|, )O=Microsoft Corporation(,|$)') { exit 1 }
    $info = (Get-Item -LiteralPath $file).VersionInfo
    if ($info.OriginalFilename -ine [IO.Path]::GetFileName($file)) { exit 1 }
    "$($info.FileMajorPart).$($info.FileMinorPart).$($info.FileBuildPart).$($info.FilePrivatePart)"
}
"""
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, ZHIZU_CRT_FILES=";".join(map(str, paths)))
    # PowerShell 7's module search path can break Windows PowerShell 5.1.
    env["PSMODULEPATH"] = str(shell.parent / "Modules")
    result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", script],
                            env=env, capture_output=True, timeout=60)
    versions = result.stdout.decode("ascii", "replace").splitlines()
    if result.returncode or len(versions) != len(paths) or len(set(versions)) != 1:
        raise ValueError("请检查官方 CRT 数字签名、原始文件名及四份文件版本是否一致")
    return versions[0]


def crt_source():
    folder = Path(os.environ.get("ZHIZU_CRT_DIR") or CRT_STAGE)
    if (not folder.is_absolute() or not re.fullmatch(r"Microsoft\.VC\d+\.CRT", folder.name, re.I)
            or any(part.lower() in {"onecore", "debug_nonredist", "system32"} for part in folder.parts)
            or folder.parent.name.lower() != "x64" or not checked(folder).is_dir()):
        raise ValueError(f"请将官方 x64 CRT 放入 {CRT_STAGE} 或设置 ZHIZU_CRT_DIR 指向官方 x64 CRT 目录")
    paths = [checked(folder / name) for name in CRT_FILES]
    hashes = {}
    for p in paths:
        if not p.is_file():
            raise ValueError(f"缺少官方 CRT 文件 {p.name}")
        with p.open("rb") as f:
            header = f.read(64)
            if len(header) != 64 or not header.startswith(b"MZ"):
                raise ValueError(f"无效 CRT 文件 {p.name}")
            f.seek(struct.unpack_from("<I", header, 60)[0])
            if f.read(6) != b"PE\0\0\x64\x86":
                raise ValueError(f"需要 x64 CRT 文件 {p.name}")
        hashes["python/" + p.name] = digest(p)
    version = crt_version(paths)
    if tuple(map(int, version.split(".")[:2])) < MIN_CRT:
        raise ValueError(f"CRT {version} 过旧，当前生产依赖需要 14.51 或更新的官方 x64 CRT")
    return folder, version, hashes


def copy_crt(home, source):
    folder, version, hashes = source
    for name in CRT_FILES:
        copy_file(checked(folder / name), home / name)
        if digest(home / name) != hashes["python/" + name]:
            raise ValueError(f"复制期间运行库已变化 {name}")
    notice = ("Microsoft Visual C++ Runtime (x64)\n© Microsoft Corporation. All rights reserved.\n"
              f"Source: Microsoft Visual Studio VC Redist, x64/{folder.name}, {version}\n"
              + "\n".join(CRT_FILES) + "\nDistributed under the applicable Microsoft Visual Studio "
              "license terms. The project's MIT license does not apply to these binaries.\n"
              "https://visualstudio.microsoft.com/license-terms/\n")
    (home / CRT_NOTICE).write_bytes(notice.encode("utf8"))
    return {**hashes, "python/" + CRT_NOTICE: digest(home / CRT_NOTICE)}


def checked(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"拒绝链接或联接点 {path}")
    return path


def walk(folder, skip=(), *, audit_root=None):
    with os.scandir(checked(folder)) as entries:
        for entry in entries:
            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                raise ValueError(f"拒绝链接或联接点 {entry.path}")
            if entry.name.lower() in skip:
                continue
            if audit_root is not None:
                check_release_path(Path(entry.path).relative_to(audit_root))
            if entry.is_dir(follow_symlinks=False):
                yield from walk(Path(entry.path), skip, audit_root=audit_root)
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


def check_release_path(rel):
    parts = tuple(part.casefold() for part in rel.parts)
    name = parts[-1]
    if (name in {".env", ".venv", ".git", ".ssh", ".idea", ".vscode", ".cache", ".pytest_cache",
                 "__pycache__", "node_modules", "thumbs.db", ".ds_store", "id_rsa", "id_ed25519",
                 "id_dsa", "id_ecdsa", ".mypy_cache", ".ruff_cache", ".coverage", "pyvenv.cfg",
                 ".aws", ".npm", ".history", ".python_history", ".git-credentials"}
            or (name.startswith(".env.") and name != ".env.example")
            or name.endswith((".key", ".pfx", ".p12", ".ppk", ".pyc", ".pyo", ".log", ".tmp", ".bak",
                              ".log.gz", ".sqlite3-wal", ".sqlite3-shm"))
            or re.search(r"\.log\.\d+(?:\.gz)?$", name)
            or (name == ".runtime" and len(parts) != 1)
            or (len(parts) == 2 and parts[0] == ".runtime"
                and name not in {"chroma_cloud", "zhizu-bundled-kb.json"})):
        raise ValueError(f"禁止交付的配置、私钥或缓存路径 {rel}")


PRIVATE_KEY = re.compile(rb"(?m)^[ \t]*-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----[ \t]*\r?$")
CREDENTIAL = re.compile(
    rb"(?<![\w-])(?:sk-[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9]{32,}|github_pat_[\w]{40,})"
    rb"|(?i:\bBearer[ \t]+[a-z0-9._~-]{24,})"
    rb"""|(?i:\b(?:\w+_)?(?:api_key|access_token|client_secret)["']?\s*[:=]\s*"""
    rb"""(?!["']?(?:your_|placeholder|replace_me))(?:["'][a-z0-9._~-]{24,}|[a-z0-9_~-]{24,}))""")


def inventory(out, secrets):
    def scan(p):
        rel = p.relative_to(out).as_posix()
        data = p.read_bytes()
        if any(key in data for key in secrets):
            raise ValueError(f"文件包含本地密钥 {rel}")
        if b"PRIVATE KEY-----" in data and PRIVATE_KEY.search(data):
            raise ValueError(f"发现私钥 {rel}")
        if (not rel.lower().startswith(("python/", ".runtime/", "frontend-web/vendor/"))
                and (rel.lower().endswith((".py", ".json", ".html", ".js", ".mjs", ".css", ".jinja",
                                            ".md", ".txt", ".bat", ".cmd", ".example")) or rel == "LICENSE")
                and CREDENTIAL.search(data)):
            raise ValueError(f"疑似凭据 {rel}")
        if rel.endswith((".bat", ".cmd")) and b"\n" in data.replace(b"\r\n", b""):
            raise ValueError(f"批处理文件需要 CRLF {rel}")
        return rel, hashlib.sha256(data).hexdigest()

    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(sorted(pool.map(scan, walk(out, audit_root=out))))
