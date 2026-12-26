"""Exercise real publication and pruning only in a short-lived test directory."""
import hashlib
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile

import pytest


@pytest.fixture
def tmp_path():
    # Windows sandbox temp roots plus the Chroma UUID can exceed MAX_PATH.
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(dir=root, prefix="retention-test-") as tmp:
        yield Path(tmp)


@pytest.fixture
def retention(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import portable_retention
    return portable_retention


def make(root, number, module, minute=None):
    folder = root / f"20261221-1200{number:02}-abcdefgh"
    package = folder / module.BUNDLE
    files = {}
    for name in module.REQUIRED:
        p = package / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"sample")
        files[name] = hashlib.sha256(p.read_bytes()).hexdigest()
    (package / ".runtime/chroma_cloud/23657a0a-4664-4bb3-89d6-ff19758a2cf7").mkdir()
    manifest = dict(schema_version=1, distribution="windows-portable", platform="Windows-x64",
                    build_id=folder.name, built_at=f"2026-12-21T12:{minute or number:02}:00+08:00",
                    files=files)
    (package / module.MANIFEST).write_text(json.dumps(manifest), encoding="utf8")
    return folder


def test_publish_uses_completion_time_and_always_keeps_current(tmp_path, retention):
    releases = tmp_path / "releases"
    latest = make(releases, 1, retention, minute=9)
    make(releases, 2, retention)
    make(releases, 3, retention)
    work = make(tmp_path, 4, retention)
    unrelated = releases / "手工备份"
    unrelated.mkdir()
    unknown = releases / "20261221-120010-abcdefgh"
    unknown.mkdir()
    retention.publish(work, releases)
    assert set(releases.iterdir()) == {latest, releases / work.name, unrelated, unknown}


@pytest.mark.parametrize("code", [5, 32, 33])
def test_retry_then_publish(tmp_path, retention, monkeypatch, code):
    releases = tmp_path / "releases"
    old = make(releases, 1, retention)
    (old / retention.BUNDLE).rename(old / retention.LEGACY_BUNDLE)
    work = make(tmp_path, 2, retention)
    waits = []
    rename = Path.rename

    def transient(path, target):
        if len(waits) < 2:
            error = PermissionError()
            error.winerror = code
            raise error
        return rename(path, target)

    monkeypatch.setattr(retention, "sleep", waits.append)
    monkeypatch.setattr(Path, "rename", transient)
    retention.publish(work, releases)
    assert waits == [1, 2]
    assert (releases / work.name / "ZhiZu-Agent-Windows-Portable").is_dir()
    assert (old / retention.LEGACY_BUNDLE).is_dir()
    retention.publish(make(tmp_path, 3, retention), releases)
    assert not old.exists()


@pytest.mark.parametrize("change", ["blocked", "modified", "collision"])
def test_retry_stops_safely(tmp_path, retention, monkeypatch, change):
    releases = tmp_path / "releases"
    old = make(releases, 1, retention)
    work = make(tmp_path, 2, retention)
    waits = []

    def busy(*args):
        error = PermissionError()
        error.winerror = 5
        raise error

    def wait(delay):
        waits.append(delay)
        if change == "modified":
            (work / retention.BUNDLE / "python/python.exe").write_bytes(b"changed")
        if change == "collision":
            (releases / work.name).mkdir()

    monkeypatch.setattr(retention, "sleep", wait)
    monkeypatch.setattr(Path, "rename", busy)
    monkeypatch.setattr(retention, "prune", lambda *args: pytest.fail("premature cleanup"))
    with pytest.raises({"blocked": PermissionError, "modified": ValueError,
                        "collision": FileExistsError}[change]):
        retention.publish(work, releases)
    assert waits == ([1, 2, 3, 4, 5] if change == "blocked" else [1])
    assert work.is_dir() and old.is_dir()


def test_failed_publish_never_prunes(tmp_path, retention, monkeypatch):
    releases = tmp_path / "releases"
    previous = {make(releases, n, retention) for n in range(1, 4)}
    work = make(tmp_path, 4, retention)
    monkeypatch.setattr(retention, "prune", lambda *args: pytest.fail("premature cleanup"))
    def denied(*args):
        raise PermissionError()
    monkeypatch.setattr(Path, "rename", denied)
    with pytest.raises(PermissionError):
        retention.publish(work, releases)
    assert set(releases.iterdir()) == previous


@pytest.mark.parametrize("change", ["config", "extra", "modified", "empty", "missing", "identity", "escape"])
def test_preserve_non_factory_builds(tmp_path, retention, change):
    releases = tmp_path / "releases"
    old = make(releases, 1, retention)
    package = old / retention.BUNDLE
    make(releases, 2, retention)
    target = tmp_path / "private"
    target.write_bytes(b"keep")
    if change == "config":
        (package / ".env").touch()
    elif change == "extra":
        (old / "notes.txt").touch()
    elif change == "empty":
        (package / "personal").mkdir()
    elif change == "modified":
        (package / "python/python.exe").write_bytes(b"changed")
    elif change == "missing":
        (package / "scripts/bootstrap.cmd").unlink()
    else:
        path = package / retention.MANIFEST
        data = json.loads(path.read_text("utf8"))
        if change == "identity":
            data["build_id"] = "mismatch"
        else:
            data["files"]["../../../../private"] = hashlib.sha256(b"keep").hexdigest()
        path.write_text(json.dumps(data), encoding="utf8")
    before = list(old.rglob("*"))
    retention.publish(make(tmp_path, 3, retention), releases)
    assert set(old.rglob("*")) == set(before)
    assert target.read_bytes() == b"keep"


def test_cleanup_error_does_not_reverse_publication(tmp_path, retention, monkeypatch):
    releases = tmp_path / "releases"
    releases.mkdir()
    work = make(tmp_path, 1, retention)
    def busy(*args):
        raise PermissionError()
    monkeypatch.setattr(retention, "prune", busy)
    retention.publish(work, releases)
    assert (releases / work.name / retention.BUNDLE / retention.MANIFEST).is_file()


def test_linked_release_is_never_entered(tmp_path, retention, monkeypatch):
    releases = tmp_path / "releases"
    old = make(releases, 1, retention)
    make(releases, 2, retention)
    original = Path.is_junction
    monkeypatch.setattr(Path, "is_junction", lambda p: p == old or original(p))
    retention.publish(make(tmp_path, 3, retention), releases)
    assert (old / retention.BUNDLE / "python/python.exe").read_bytes() == b"sample"


def test_failed_smoke_leaves_existing_releases(tmp_path, retention, monkeypatch):
    import build_windows_portable as builder
    releases = tmp_path / "releases"
    previous = {make(releases, n, retention) for n in range(1, 4)}
    monkeypatch.setattr(builder, "OUTPUT", tmp_path)
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    monkeypatch.setattr(builder.sys, "prefix", str(tmp_path / ".venv"))
    monkeypatch.setattr(builder, "file_lock", lambda path: nullcontext())
    monkeypatch.setattr(builder.sys, "platform", "win32")
    monkeypatch.setattr(builder.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(builder.sys, "path", builder.sys.path.copy())
    monkeypatch.setattr(builder, "credentials", lambda: set())
    monkeypatch.setattr(builder, "app_files", lambda root: ())
    monkeypatch.setattr(builder, "copy_python", lambda out: {})
    monkeypatch.setattr(builder, "crt_source", lambda: None)
    monkeypatch.setattr(builder, "copy_crt", lambda home, source: {})
    monkeypatch.setattr(builder.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(builder, "publish", lambda *args: pytest.fail("failed build published"))
    def failed(out):
        raise ValueError("failed probe")
    monkeypatch.setattr(builder, "smoke", failed)
    (tmp_path / "requirements.txt").touch()
    with pytest.raises(ValueError, match="failed probe"):
        builder.build()
    assert set(releases.iterdir()) == previous
