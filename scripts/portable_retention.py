"""Retain the two latest successful builds while the builder holds build.lock."""
from datetime import datetime
import json
import os
import re
import stat

from portable_files import checked, inventory

BUNDLE = "智租博弈 Windows 绿色版"
MANIFEST = "build-manifest.json"
BUILD_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[a-z0-9_]{8}")
EMPTY_INDEX = re.compile(r"\.runtime/chroma_cloud/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
REQUIRED = {"启动智租博弈.bat", "配置模型服务.bat", "scripts/bootstrap.cmd",
            "python/python.exe", ".runtime/zhizu-bundled-kb.json", ".runtime/chroma_cloud/chroma.sqlite3"}


def read_release(folder):
    checked(folder)
    package = checked(folder / BUNDLE)
    manifest = checked(package / MANIFEST)
    if not manifest.is_file():
        raise ValueError("没有构建清单")
    data = json.loads(manifest.read_text("utf8"))
    if (not isinstance(data, dict) or data.get("schema_version") != 1
            or data.get("distribution") != "windows-portable" or data.get("platform") != "Windows-x64"
            or data.get("build_id") != folder.name or not isinstance(data.get("files"), dict)
            or not REQUIRED.issubset(data["files"]) or ".env" in data["files"]):
        raise ValueError("无法确认构建身份")
    stamp = datetime.fromisoformat(data["built_at"])
    if stamp.tzinfo is None:
        raise ValueError("无有效构建时间")
    return stamp, data["files"]


def verified_tree(folder, expected):
    """Use disk paths only. Never interpret manifest keys as deletion targets."""
    package = checked(folder / BUNDLE)
    if list(checked(folder).iterdir()) != [package]:
        raise ValueError("构建目录含额外内容")
    files, dirs = [], []

    def collect(path):
        with os.scandir(path) as entries:
            children = list(entries)
        if not children and not EMPTY_INDEX.fullmatch(path.relative_to(package).as_posix()):
            raise ValueError("含额外空目录")
        for entry in children:
            item = path / entry.name
            info = entry.stat(follow_symlinks=False)
            if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("含重解析点")
            if stat.S_ISDIR(info.st_mode):
                collect(item)
            elif stat.S_ISREG(info.st_mode):
                if item != package / MANIFEST:
                    if item.relative_to(package).as_posix() not in expected:
                        raise ValueError("含新增文件")
                    files.append(item)
            else:
                raise ValueError("含链接或特殊文件")
        dirs.append(path)

    collect(package)
    actual = inventory(package, ())
    actual.pop(MANIFEST)
    if actual != expected or read_release(folder)[1] != expected:
        raise ValueError("内容与出厂清单不一致")
    return files, dirs


def prune(releases, current):
    if checked(releases).resolve(strict=True) != releases or current.parent != releases:
        raise ValueError("发布路径异常")
    previous = []
    for folder in releases.iterdir():
        if folder == current or not BUILD_ID.fullmatch(folder.name):
            continue
        try:
            stamp, _ = read_release(folder)
            previous.append((stamp, folder))
        except (OSError, ValueError, KeyError, TypeError):
            print("跳过无法确认的目录", folder.name)
    # Always keep the just-published build, even if the system clock went backwards.
    for _, folder in sorted(previous, reverse=True)[1:]:
        try:
            if folder.resolve(strict=True) != folder:
                raise ValueError("路径异常")
            files, dirs = verified_tree(folder, read_release(folder)[1])
            # No rmtree: a file added after verification must survive cleanup.
            for path in files:
                path.unlink()
            (folder / BUNDLE / MANIFEST).unlink()
            for path in dirs:
                path.rmdir()
            folder.rmdir()
            print("已清理旧绿色包", folder.name)
        except (OSError, ValueError, KeyError, TypeError) as error:
            print("旧包未清理或清理未完成，请检查", folder.name, error)


def publish(work, releases):
    final = releases / work.name
    work.rename(final)
    print("构建成功", final / BUNDLE, flush=True)
    try:
        prune(releases, final)
    except Exception as error:
        # Publication is already committed. Cleanup must not signal a failed build.
        print("新包已发布，旧包清理未完成", error)
