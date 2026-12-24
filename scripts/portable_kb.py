"""Rebuild a fresh Chroma store from validated public-law vectors only."""
import hashlib
import json
import platform
from pathlib import Path
import re
import shutil
import tempfile

from package_release import (KB, MARKER, ROOT, LawVectorStoreService, chromadb, get_embeddings,
                             get_settings, load_authoritative_laws, verify_index)
from backend.app.services.embedding import DIMENSIONS
from portable_files import checked, walk


class CachedCloud:
    mode = "cloud"
    model = "BAAI/bge-m3"
    expected_dimension = DIMENSIONS

    def __init__(self, laws, vectors):
        self.laws = laws
        self.vectors = vectors

    def embed_documents(self, texts):
        if texts != [LawVectorStoreService._document(law) for law in self.laws]:
            raise ValueError("法条内容发生变化，请重新构建")
        return [self.vectors[law.law_id] for law in self.laws]


def check_layout(folder):
    for p in walk(folder):
        rel = p.relative_to(folder).as_posix()
        if rel != "chroma.sqlite3" and not re.fullmatch(
                r"[0-9a-f-]{36}/(data_level0|header|length|link_lists)\.bin", rel):
            raise ValueError(f"索引中存在非预期文件 {rel}")


def seed_vectors(cache, marker, laws):
    # Only import a legacy release on the first build. Never open a live developer database.
    for parent in sorted((ROOT / ".runtime").glob("kb-release-*"), reverse=True):
        path = checked(parent) / "marker.json"
        if not checked(path).is_file():
            continue
        try:
            old = json.loads(path.read_text("utf8"))
            if any(old.get(k) != marker[k] for k in ("identity", "dimension", "count", "chromadb")):
                continue
            index = parent / "index"
            check_layout(index)
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                snapshot = shutil.copytree(index, tmp + "/index")
                return verify_index(snapshot, CachedCloud(laws, {}))
        except (ValueError, KeyError, OSError) as exc:
            print("跳过不兼容的旧发布索引", parent.name, type(exc).__name__)
    return None


def prepare(out, cache, refresh):
    laws = load_authoritative_laws()
    marker = dict(path=KB, identity="cloud:" + CachedCloud.model, dimension=DIMENSIONS,
                  count=len(laws), python=platform.python_version(), chromadb=chromadb.__version__)
    payload = [marker, [(law.law_id, LawVectorStoreService._document(law),
                         LawVectorStoreService._metadata(law)) for law in laws]]
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    marker["index_fingerprint"] = fingerprint
    cache.mkdir(parents=True, exist_ok=True)
    file = checked(cache / (fingerprint + ".json"))
    vectors = None
    if not refresh:
        if file.exists():
            vectors = json.loads(file.read_text("utf8"))
        elif not any(cache.glob("*.json")):
            vectors = seed_vectors(cache, marker, laws)
    if vectors is None:
        settings = get_settings()
        if (not settings.embedding_configured or settings.embedding_model != CachedCloud.model
                or settings.embedding_base_url.rstrip("/") != "https://api.siliconflow.cn/v1"):
            raise ValueError("缺少匹配的发布索引，请先配置硅基流动 BAAI/bge-m3 向量服务。")
        if input(f"需要联网处理 {len(laws)} 条公开法条，可能产生向量费用。输入 1 确认：").strip() != "1":
            raise ValueError("已取消云端建库")
        embeddings = get_embeddings("cloud")
    else:
        print("复用已校验的法条向量，离线建立新库。", flush=True)
        embeddings = CachedCloud(laws, vectors)
    with LawVectorStoreService(out / KB, embeddings=embeddings) as store:
        store.ingest_laws()
    verified = verify_index(out / KB, embeddings)
    check_layout(out / KB)
    (out / MARKER).write_text(json.dumps(marker, indent=2), encoding="utf8")
    with tempfile.NamedTemporaryFile(mode="w", dir=cache, delete=False, encoding="utf8") as tmp:
        json.dump(verified, tmp, allow_nan=False)
    Path(tmp.name).replace(file)
