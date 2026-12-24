"""Build an unpacked Windows x64 directory without modifying the developer environment."""
import argparse
import os
from datetime import datetime
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dotenv import dotenv_values
from launcher_files import file_lock, InUse
from portable_files import ROOT, app_files, checked, copy_file, copy_python, digest, inventory
from portable_retention import BUNDLE, publish
from windows_runtime import FLAGS, clean_environment

OUTPUT = ROOT / ".runtime/windows-portable"


def credentials():
    from backend.app.core.config import has_real_key

    fields = ("CHAT_API_KEY", "EMBEDDING_API_KEY")
    template = dotenv_values(ROOT / ".env.example", interpolate=False)
    if any(has_real_key(template.get(k) or "") for k in fields):
        raise ValueError("请移除 .env.example 中的凭据")
    return {value.encode() for source in (os.environ, dotenv_values(ROOT / ".env"))
            for k in fields if has_real_key(value := source.get(k) or "")}


def smoke(out):
    env = os.environ.copy()
    clean_environment(env, out / "python")
    probe = """
import sys
from pathlib import Path
sys.path.insert(0, str(Path('scripts').resolve()))
from windows_runtime import validate
validate(Path.cwd())
import launcher, configure_models, start, chromadb_rust_bindings
import json, shutil, tempfile
sys.path.insert(0, str(Path.cwd()))
import backend.app.main, docx, pdfplumber, lxml.etree, PIL.Image
from backend.app.services.vector_store import LawVectorStoreService, load_authoritative_laws
from types import SimpleNamespace
marker = json.loads(Path(".runtime/zhizu-bundled-kb.json").read_text(encoding="utf8"))
mode, model = marker["identity"].split(":", 1)
identity = SimpleNamespace(mode=mode, model=model, expected_dimension=marker["dimension"])
with tempfile.TemporaryDirectory(dir=Path.cwd().parent) as tmp:
    snapshot = shutil.copytree(marker["path"], Path(tmp) / "kb")
    with LawVectorStoreService(snapshot, embeddings=identity, create_if_missing=False) as store:
        laws = load_authoritative_laws()
        if not store.get_status().is_ready or marker["count"] != len(laws):
            raise RuntimeError("随包法条库未就绪")
        vector = store.collection.get(ids=[laws[0].law_id], include=["embeddings"])["embeddings"][0]
        result = store.collection.query(query_embeddings=[vector.tolist()], n_results=1)
        if not result["ids"][0]:
            raise RuntimeError("随包法条检索失败")
from importlib.util import find_spec
if any(find_spec(name) for name in ('pip', 'pytest')):
    raise RuntimeError('检测到开发工具')
"""
    subprocess.run([str(out / "python/python.exe"), *FLAGS, "-c", probe],
                   env=env, cwd=out, timeout=240, check=True)


def build(refresh=False):
    if (sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize.bit_length() != 63
            or platform.machine().upper() not in ("AMD64", "X86_64")
            or Path(sys.prefix).resolve() != (ROOT / ".venv").resolve()):
        raise ValueError("请使用本项目 .venv 的 Windows x64 Python 3.12")
    checked(ROOT / ".runtime")
    checked(OUTPUT)
    releases = checked(OUTPUT / "releases")
    releases.mkdir(parents=True, exist_ok=True)
    with file_lock(OUTPUT / "build.lock"):
        work = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=OUTPUT))
        out = work / BUNDLE
        print("构建工作目录", work, flush=True)
        sys.path.insert(0, str(ROOT))
        keys = credentials()
        sources = {p.relative_to(ROOT): digest(p) for p in app_files(ROOT)}
        req_hash = digest(ROOT / "requirements.txt")
        for rel in sources:
            copy_file(ROOT / rel, out / rel)
        print("准备云法条索引…", flush=True)
        checked(checked(OUTPUT / "cache") / "kb")
        subprocess.run([sys.executable, *FLAGS, __file__, "--kb-worker", str(out),
                        *(["--refresh-kb"] if refresh else [])], check=True, cwd=ROOT)
        print("复制独立 Python 及生产依赖…", flush=True)
        packages = copy_python(out)
        print("检查内置解释器和原生组件…", flush=True)
        smoke(out)
        print("扫描凭据并生成清单…", flush=True)
        files = inventory(out, keys)
        if (sources != {p.relative_to(ROOT): digest(p) for p in app_files(ROOT)}
                or any(files.get(rel.as_posix()) != sha for rel, sha in sources.items())
                or digest(ROOT / "requirements.txt") != req_hash):
            raise ValueError("构建期间源码发生变化，请重新构建")
        if any((out / name).exists() for name in (".env", ".runtime/launcher", ".venv")):
            raise ValueError("发现运行残留")
        marker = json.loads((out / ".runtime/zhizu-bundled-kb.json").read_text("utf8"))
        if packages.get("chromadb") != marker["chromadb"]:
            raise ValueError("构建环境 ChromaDB 与交付版本不一致，请先更新开发环境")
        manifest = dict(schema_version=1, distribution="windows-portable", build_id=work.name,
                        built_at=datetime.now().astimezone().isoformat(), python=platform.python_version(),
                        platform="Windows-x64", packages=packages, requirements_sha256=req_hash,
                        knowledge_base=marker, files=files)
        (out / "build-manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
        publish(work, releases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-kb", action="store_true")
    parser.add_argument("--kb-worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.kb_worker:
            from portable_kb import prepare
            target = args.kb_worker.resolve()
            if target.parent.parent != OUTPUT or (target / ".runtime").exists():
                raise ValueError("非法建库工作目录")
            prepare(target, OUTPUT / "cache/kb", args.refresh_kb)
        else:
            build(args.refresh_kb)
    except InUse:
        sys.exit("已有构建正在进行。")
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"构建失败，未发布目录。{exc}")
