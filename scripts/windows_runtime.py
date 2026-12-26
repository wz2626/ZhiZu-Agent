"""Windows portable mode. Keep imports stdlib-only before source setup."""
import os
from pathlib import Path
import subprocess
import sys

FLAGS = ("-I", "-B", "-X", "utf8")
CRT_FILES = ("msvcp140.dll", "msvcp140_1.dll", "vcruntime140.dll", "vcruntime140_1.dll")
VC_HELP = ("请安装或修复微软 Visual C++ x64 运行库后重试。\n"
           "https://aka.ms/vc14/vc_redist.x64.exe")


def portable(root):
    home = root / "python"
    if (home / "python.exe").is_file():
        return True
    if home.exists() or (root / "build-manifest.json").exists():
        raise RuntimeError("绿色包缺少内置 Python，请重新完整复制程序目录。")
    return False


def command(executable, *args):
    flags = FLAGS if sys.flags.isolated else ("-X", "utf8")
    return [str(executable), *flags, *map(str, args)]


def clean_environment(env, home):
    for name in list(env):
        if name.upper().startswith(("PYTHON", "CONDA_", "CHAT_", "EMBEDDING_")) or name.upper() in {
            "VIRTUAL_ENV", "__PYVENV_LAUNCHER__", "QUOTE_CHAT_MODEL", "CHROMA_PATH",
            "V4_ALLOW_LEGACY_HEADERS", "ZHIZU_INSTANCE_ID",
        }:
            del env[name]
    system = Path(env.get("SYSTEMROOT") or env["SystemRoot"])
    env["PATH"] = os.pathsep.join(map(str, (home, home / "DLLs", system / "System32", system)))


def require_crt(home):
    for name in CRT_FILES:
        path = home / name
        if not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise RuntimeError(f"内置运行库缺失或异常：{name}，请重新完整复制绿色包。")


def validate(root):
    home = (root / "python").resolve()
    if (not sys.flags.isolated or Path(sys.executable).resolve() != home / "python.exe"
            or Path(sys.prefix).resolve() != home or Path(sys.base_prefix).resolve() != home
            or sys.version_info[:2] != (3, 12) or sys.maxsize.bit_length() != 63
            or any(not Path(p).resolve().is_relative_to(root) for p in sys.path)):
        raise RuntimeError("内置 Python 环境异常，请从完整目录双击启动。")
    require_crt(home)
    clean_environment(os.environ, home)


def check_native():
    try:
        probe = subprocess.run([sys.executable, *FLAGS, "-c", "import chromadb_rust_bindings"],
                               capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise RuntimeError("法条库原生组件检查超时，请重试。") from None
    if probe.returncode:
        import ctypes
        try:
            ctypes.WinDLL("msvcp140.dll", winmode=0xA00)  # application directory + System32
        except OSError:
            raise RuntimeError("无法加载 msvcp140.dll 或其依赖。\n" + VC_HELP) from None
        raise RuntimeError("法条库原生组件 chromadb_rust_bindings 加载失败，请检查程序文件和系统架构。\n"
                           + VC_HELP)
