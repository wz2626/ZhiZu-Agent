"""Regression tests for the unpacked Windows build, without network or real secrets."""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", [
    "sub/.ENV", "a/.env.local", "x/.venv", "sub/.runtime/launcher", ".runtime/launcher",
    "a/secret.key", "b/id_rsa", "x/y/key.pfx", "a/debug.log.1", "a/debug.log",
    "a/.cache", "a/__pycache__", ".runtime/chroma_cloud/.env", "a/.env.tmp-any",
])
def test_forbidden_even_empty(modules, tmp_path, name):
    files, _, _ = modules
    (tmp_path / name).mkdir(parents=True)
    with pytest.raises(ValueError, match="禁止交付"):
        files.inventory(tmp_path, ())


@pytest.mark.parametrize("prefix", [b"sk-", b'{"CHAT_API_KEY": "', b"Authorization: Bearer ", b"API_KEY="])
def test_inventory_privacy_scope(modules, tmp_path, prefix):
    files, _, _ = modules
    token = prefix + b"synthetic" * 4
    for name in (".runtime/chroma_cloud/chroma.sqlite3", ".runtime/zhizu-bundled-kb.json",
                 "python/Lib/pkg.py", "frontend-web/vendor/vue.js"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(token)
    (tmp_path / ".env.example").write_bytes(b"CHAT_API_KEY=your_chat_key_placeholder_for_example")
    (tmp_path / "roots.pem").write_bytes(b"-----BEGIN CERTIFICATE-----")
    assert not files.CREDENTIAL.search(b"api_key=settings.embedding_api_key")
    assert len(files.inventory(tmp_path, ())) == 6
    with pytest.raises(ValueError, match="密钥"):
        files.inventory(tmp_path, {token})
    for name in ("scripts/a.py", ".env.example", "README.md", "frontend-web/index.html"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"# previous " + token)
        with pytest.raises(ValueError, match="凭据") as error:
            files.inventory(tmp_path, ())
        assert token.decode() not in str(error.value) and name in str(error.value)
        p.unlink()
    (tmp_path / "roots.pem").write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    with pytest.raises(ValueError, match="私钥"):
        files.inventory(tmp_path, ())


@pytest.fixture
def crt(modules, tmp_path, monkeypatch):
    files, runtime, _ = modules
    folder = tmp_path / "官方 目录/x64/Microsoft.VC145.CRT"
    folder.mkdir(parents=True)
    monkeypatch.setenv("ZHIZU_CRT_DIR", str(folder))
    monkeypatch.setattr(files, "crt_version", lambda paths: "14.51.12345.0")
    assert set(runtime.CRT_FILES) == {"msvcp140.dll", "msvcp140_1.dll",
                                      "vcruntime140.dll", "vcruntime140_1.dll"}
    for name in runtime.CRT_FILES:
        (folder / name).write_bytes(b"MZ" + bytes(58) + b"\x40\0\0\0PE\0\0\x64\x86")
    return folder


@pytest.mark.parametrize("index", range(4))
def test_crt_required_and_verified(modules, crt, tmp_path, index):
    import build_windows_portable as builder
    files, runtime, _ = modules
    home = tmp_path / "out/python"
    expected = files.copy_crt(home, files.crt_source())
    runtime.require_crt(home)
    assert len(expected) == 5
    builder.check_crt_manifest(files.inventory(home.parent, ()), expected)
    name = runtime.CRT_FILES[index]
    (home / name).write_bytes(b"tampered")
    with pytest.raises(ValueError, match=name):
        builder.check_crt_manifest(files.inventory(home.parent, ()), expected)
    (home / name).unlink()
    with pytest.raises(RuntimeError, match=name):
        runtime.require_crt(home)
    (crt / name).unlink()
    with pytest.raises(ValueError, match=name):
        files.crt_source()


def test_actual_app_text_has_no_credential_hits(modules):
    files, _, _ = modules
    for p in files.app_files(ROOT):
        if "vendor" not in p.parts and files.CREDENTIAL.search(p.read_bytes()):
            pytest.fail(f"疑似凭据 {p.relative_to(ROOT)}")


def test_crt_wrong_architecture_or_old(modules, crt, monkeypatch):
    files, runtime, _ = modules
    monkeypatch.setattr(files, "crt_version", lambda paths: "14.42.34438.0")
    with pytest.raises(ValueError, match="过旧"):
        files.crt_source()
    p = crt / runtime.CRT_FILES[0]
    p.write_bytes(p.read_bytes()[:-2] + b"\x4c\x01")
    with pytest.raises(ValueError, match="x64"):
        files.crt_source()


def test_changed_crt_rejected_before_smoke(modules, crt, tmp_path):
    files, runtime, _ = modules
    source = files.crt_source()
    (crt / runtime.CRT_FILES[0]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="已变化"):
        files.copy_crt(tmp_path / "out/python", source)


def test_bad_crt_signatures_or_versions(modules, monkeypatch):
    files, _, _ = modules
    monkeypatch.setenv("SystemRoot", "Windows")
    for code, stdout in [(1, b""), (0, b"14.51.0.1\n14.51.0.2\n")]:
        monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=code, stdout=stdout))
        with pytest.raises(ValueError, match="签名"):
            files.crt_version(["a", "b"])


def test_batch_format_and_error_handling():
    for name in ("构建Windows绿色包.bat", "启动智租博弈.bat", "配置模型服务.bat", "scripts/bootstrap.cmd"):
        raw = (ROOT / name).read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf") and b"\n" not in raw.replace(b"\r\n", b"")
        text = raw.decode("utf8")
        assert "setlocal DisableDelayedExpansion" in text and "无法进入" in text
        assert "chcp 65001" in text and text.rindex("popd") < text.rindex("exit /b %")
        if name.endswith(".bat"):
            assert "pause" in text and 'pushd "%~dp0"' in text


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe")
@pytest.mark.parametrize("name", ["启动智租博弈.bat", "配置模型服务.bat"])
@pytest.mark.parametrize("code", [0, 7, -17])
def test_batch_forwards_code(tmp_path, name, code):
    root = tmp_path / "中文 空格!x!%TEMP%"
    (root / "scripts").mkdir(parents=True)
    (root / "entry.bat").write_bytes((ROOT / name).read_bytes())
    (root / "scripts/bootstrap.cmd").write_bytes(f"@exit /b {code}\r\n".encode())
    result = subprocess.run(["cmd.exe", "/d", "/v:on", "/c", "entry.bat"], cwd=root,
                            input=b"x\r\n", capture_output=True, timeout=10)
    assert result.returncode & 0xffffffff == code & 0xffffffff


def test_summary_and_probe(modules, monkeypatch, tmp_path, capsys):
    import build_windows_portable as builder
    monkeypatch.setenv("SystemRoot", "Windows")
    def inspect(args, **kwargs):
        probe = args[-1]
        compile(probe, "<smoke>", "exec")
        assert all(s in probe for s in ("chromadb_rust_bindings", "onnxruntime_pybind11_state",
                                         "GetModuleFileNameW"))
    monkeypatch.setattr(subprocess, "run", inspect)
    builder.smoke(tmp_path)
    builder.summary(tmp_path, dict(built_at="2026-12-26", files={"frontend-web/index.html": "a"*64},
                    knowledge_base=dict(count=32, identity="cloud:BAAI/bge-m3")), 12345)
    text = capsys.readouterr().out
    assert all(s in text for s in (str(tmp_path), "2026-12-26", "a"*16, "32 条", "BAAI/bge-m3",
                                   "2 个文件", "12,345 字节"))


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
