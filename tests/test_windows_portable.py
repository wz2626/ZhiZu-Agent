"""Regression tests for the unpacked Windows build, without network or real secrets."""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import portable_files
    import windows_runtime
    import launcher
    return portable_files, windows_runtime, launcher


def test_broken_package_never_falls_back(modules, tmp_path):
    _, runtime, _ = modules
    assert not runtime.portable(tmp_path)
    (tmp_path / "build-manifest.json").touch()
    with pytest.raises(RuntimeError):
        runtime.portable(tmp_path)
    home = tmp_path / "python"
    home.mkdir()
    with pytest.raises(RuntimeError):
        runtime.portable(tmp_path)
    (home / "python.exe").touch()
    assert runtime.portable(tmp_path)


@pytest.mark.parametrize("action", ["start", "configure"])
def test_portable_skips_setup(action, modules, tmp_path, monkeypatch):
    from contextlib import nullcontext
    _, _, launcher = modules
    calls = []
    monkeypatch.setattr(sys, "argv", ["launcher.py", action])
    monkeypatch.setattr(launcher, "portable", lambda root: True)
    monkeypatch.setattr(launcher, "validate", lambda root: None)
    monkeypatch.setattr(launcher, "PYTHON", None)
    monkeypatch.setattr(launcher, "RUNTIME", tmp_path)
    monkeypatch.setattr(launcher, "file_lock", lambda path: nullcontext())
    monkeypatch.setattr(launcher, "read_record", lambda: None)
    monkeypatch.setattr(launcher, "check_native", lambda: calls.append("native"))
    monkeypatch.setattr(launcher, "prepare_environment", lambda: pytest.fail("venv or pip"))
    monkeypatch.setattr(launcher, "initialize_config", lambda: calls.append("config"))
    monkeypatch.setattr(launcher, "run_python", lambda *args: calls.append(args))
    if action == "start":
        monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: (_ for _ in ()).throw(OSError()))
    assert launcher.main() == int(action == "start")
    assert launcher.PYTHON == Path(sys.executable)
    assert ("native" in calls) == (action == "start")
    assert "config" in calls


def test_environment(modules, tmp_path):
    _, runtime, _ = modules
    env = dict(SystemRoot="Windows", PATH="external", PYTHONHOME="bad", PYTHONPATH="bad",
               VIRTUAL_ENV="bad", CHAT_API_KEY="bad", EMBEDDING_API_KEY="bad", CHROMA_PATH="bad",
               HTTPS_PROXY="proxy", TEMP="temp")
    runtime.clean_environment(env, tmp_path)
    assert set(env) == {"SystemRoot", "PATH", "HTTPS_PROXY", "TEMP"}
    assert "external" not in env["PATH"]


def test_only_rust_is_probed(modules, monkeypatch):
    _, runtime, _ = modules

    def probe(args, **kwargs):
        assert "chromadb_rust_bindings" in args[-1] and "onnxruntime" not in args[-1]
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", probe)
    runtime.check_native()


def test_dll_diagnostic(modules, monkeypatch):
    import ctypes
    _, runtime, _ = modules
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    def missing(*args, **kwargs):
        raise OSError()
    monkeypatch.setattr(ctypes, "WinDLL", missing, raising=False)
    with pytest.raises(RuntimeError, match="msvcp140.dll"):
        runtime.check_native()


def test_dependency_extras_and_shared_test_packages(modules):
    files, _, _ = modules
    installed = {
        "app": SimpleNamespace(version="1", requires=["shared", "plugin; extra == 'web'",
                                                    "not_needed; python_version < '3'"]),
        "shared": SimpleNamespace(version="1", requires=["app"]),
        "plugin": SimpleNamespace(version="2", requires=[]),
    }
    direct = files.requirements(["app[web]", "# test-only", "pytest", "# test-only", "shared"])
    assert set(files.closure(direct, installed)) == set(installed)
    with pytest.raises(ValueError, match="app"):
        files.closure(files.requirements(["app>2"]), installed)


def test_actual_declarations(modules):
    files, _, _ = modules
    direct = files.requirements((ROOT / "requirements.txt").read_text().splitlines())
    names = {canonicalize_name(r.name) for r in direct}
    assert {"fastapi", "chromadb", "pillow", "python-docx"} <= names
    assert not names & {"pytest", "jsonschema"}


def test_application_changes_and_exclusions(modules, tmp_path):
    files, _, _ = modules
    for directory in files.TREES:
        (tmp_path / directory).mkdir(parents=True, exist_ok=True)
    for name in ("frontend-web/ui/new.js", "backend/app/added.py", "backend/app/tests/test_x.py",
                 "frontend-web/.env", ".env", ".venv/a.py", ".runtime/chroma_cloud/a",
                 "docs/test.md", "scripts/build_windows_portable.py", "backend/data/eval/a.json"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()
    found = {p.relative_to(tmp_path).as_posix() for p in files.app_files(tmp_path) if p.is_file()}
    assert found == {"frontend-web/ui/new.js", "backend/app/added.py"}
    (tmp_path / "frontend-web/ui/new.js").unlink()
    assert tmp_path / "frontend-web/ui/new.js" not in set(files.app_files(tmp_path))


def test_inventory_rejects_secret_and_lf_batch(modules, tmp_path):
    files, _, _ = modules
    p = tmp_path / "中文 文件.bat"
    p.write_bytes(b"test-token\r\n")
    with pytest.raises(ValueError, match="密钥"):
        files.inventory(tmp_path, {b"test-token"})
    p.write_bytes(b"echo test\n")
    with pytest.raises(ValueError, match="CRLF"):
        files.inventory(tmp_path, set())
    p.write_bytes(b"echo test\r\n")
    assert files.inventory(tmp_path, set())[p.name] == files.digest(p)


def test_isolated_install_does_not_target_project(modules, tmp_path, monkeypatch):
    files, _, _ = modules
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, check: calls.append(args))
    site = files.install_isolated(tmp_path, list(files.requirements(["newpackage>=1"])))
    assert site == (tmp_path / "Lib/site-packages").resolve()
    assert "--without-pip" in calls[0]
    assert str(tmp_path / "Scripts/python.exe") in calls[1]
    assert "--only-binary=:all:" in calls[1]
    assert "newpackage>=1" in calls[1]


def test_cached_vectors_are_bound_to_law_inputs(modules):
    from portable_kb import CachedCloud, LawVectorStoreService, load_authoritative_laws

    laws = load_authoritative_laws()
    vectors = {law.law_id: [i] for i, law in enumerate(laws)}
    cache = CachedCloud(laws, vectors)
    texts = [LawVectorStoreService._document(law) for law in laws]
    assert cache.embed_documents(texts) == list(vectors.values())
    with pytest.raises(ValueError):
        cache.embed_documents(texts[::-1])


def test_reject_unknown_index_files(tmp_path, modules):
    from portable_kb import check_layout

    (tmp_path / "chroma.sqlite3").touch()
    check_layout(tmp_path)
    (tmp_path / "chroma.sqlite3-wal").touch()
    with pytest.raises(ValueError):
        check_layout(tmp_path)


def test_worker_uses_parent_and_minimal_environment(monkeypatch):
    from io import BytesIO
    from backend.app.services import contract_parser
    monkeypatch.setenv("CHAT_API_KEY", "secret")
    monkeypatch.setenv("PYTHONPATH", "external")
    def run(args, **kw):
        assert args[:3] == [sys.executable, "-I", "-B"]
        assert Path(args[3]).name == "parse_worker.py"
        assert set(kw["env"]) <= {"SystemRoot", "WINDIR", "TEMP", "TMP"}
        return SimpleNamespace(stdout=b'{"ok":true}')
    monkeypatch.setattr(subprocess, "run", run)
    budget = SimpleNamespace(check=lambda: None, deadline=1e12)
    for fmt in ("docx", "pdf"):
        assert contract_parser.parse_isolated(BytesIO(b"a"), fmt, 1, "id", budget)["ok"]
