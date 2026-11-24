"""Optional BM25 backend for the personal knowledge index.

The weights and parameters are ported from the legacy Itasca MCP case search
(k1=1.5, b=0.75, weighted fields) but adapted to the unified personal index:

* documents are the entries of ``unified_search_index.json``
* entry ids are the stable document ids, never ``doc.name``
* long bodies are truncated for scoring only; full text stays readable

The index is built lazily in memory and invalidated when the index file
changes. Nothing is written to disk.
"""

from __future__ import annotations

import re
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

K1 = 1.5
B = 0.75

# Field multipliers applied to term frequency before BM25 saturation.
FIELD_WEIGHTS = {
    "title": 3.0,
    "tags": 2.2,
    "path": 1.6,
    "body": 1.0,
}

# Bodies longer than this are truncated for scoring only.
BODY_CHARS_FULL = 6000
BODY_CHARS_ASSET = 1200
ASSET_KINDS = {"asset", "data"}

# Secondary-term weight when a query term is expanded through a synonym.
SYNONYM_WEIGHT = 0.5

# Kind prior: binary assets and raw data files are indexed (their metadata is
# useful) but should not outrank readable notes for the same evidence.
KIND_PRIOR = {
    "asset": 0.45,
    "data": 0.6,
}

TOKEN_RE = re.compile(r"[A-Za-z0-9_.:/#+-]+|[\u3400-\u9fff]+")
CJK_RE = re.compile(r"^[\u3400-\u9fff]+$")

# Ported from legacy flac3d_mcp/tools/search_cases.py, extended with terms that
# recur in the personal Obsidian notes.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "隧道": ("tunnel", "excavation"),
    "单轴": ("uniaxial", "ucs"),
    "三轴": ("triaxial",),
    "压缩": ("compression",),
    "拉伸": ("tension",),
    "剪切": ("shear",),
    "直剪": ("direct shear", "shear"),
    "劈裂": ("brazilian", "split"),
    "边坡": ("slope",),
    "渗流": ("fluid", "seepage", "darcy"),
    "流固": ("fluid", "coupled", "hydraulic"),
    "耦合": ("coupled", "coupling"),
    "蠕变": ("creep",),
    "地震": ("seismic", "dynamic"),
    "热力": ("thermal",),
    "支护": ("support", "liner"),
    "开挖": ("excavation", "excavate"),
    "基础": ("foundation",),
    "梁": ("beam",),
    "衬砌": ("liner",),
    "界面": ("interface",),
    "颗粒": ("particle", "ball", "grain"),
    "节理": ("joint",),
    "裂纹": ("crack", "fracture"),
    "标定": ("calibration", "calibrate"),
    "落石": ("rockfall", "rock fall"),
    "放矿": ("ore draw", "draw"),
    "孔隙": ("porosity", "void"),
    "平行键": ("parallel bond", "pbond"),
    "tunnel": ("隧道",),
    "uniaxial": ("单轴压缩",),
    "triaxial": ("三轴压缩",),
    "slope": ("边坡",),
    "fluid": ("流固", "渗流"),
    "coupled": ("耦合",),
    "cable": ("锚杆",),
    "creep": ("蠕变",),
    "dynamic": ("地震",),
    "thermal": ("热力",),
    "beam": ("梁",),
    "foundation": ("基础",),
    "interface": ("界面",),
    "calibration": ("标定",),
    "shear": ("剪切", "直剪"),
    # --- plotting / diagnostics vocabulary -------------------------------------
    # These came out of the 2026-11-07 evaluation below: natural Chinese
    # questions about the GUI ("锚索怎么上色") scored against bigrams like
    # 怎么/么上 that appear everywhere, and never reached contour/grout-stress.
    # Chinese term -> the English keyword the engine and the notes actually use.
    "锚索": ("cable", "structure-cable", "contour", "grout-stress", "grout-confinement"),
    "锚杆": ("cable", "bolt", "structure-hybrid", "structure-cable"),
    "锚索着色": ("contour", "color-by", "grout-stress"),
    "着色": ("contour", "color-by", "color", "color-options", "rainbow"),
    "上色": ("contour", "color-by", "color", "color-options"),
    "配色": ("color-options", "ramp", "contour"),
    "颜色": ("contour", "color-by", "color-options"),
    "云图": ("contour", "color-by"),
    "图例": ("legend", "title text", "scaled labels", "labels-maximum"),
    "刻度": ("legend", "scaled labels", "precision"),
    "画图": ("plot", "plot-item"),
    "出图": ("plot", "export", "bitmap"),
    "绘图": ("plot", "plot-item"),
    "图元": ("plot-item", "item create", "item modify"),
    "不显示": ("transparency", "occlusion", "cut", "hidden"),
    "看不见": ("transparency", "occlusion", "cut", "hidden"),
    "显示不了": ("transparency", "occlusion", "cut"),
    "遮挡": ("transparency", "occlusion", "cut"),
    "挡住": ("transparency", "occlusion"),
    "透明": ("transparency",),
    "被挡": ("transparency", "occlusion"),
    "剖面": ("cut", "cutting plane"),
    "机位": ("view", "eye", "center", "camera"),
    "视角": ("view", "eye", "center", "camera"),
    "镜头": ("view", "eye", "camera"),
    "步数": ("cycle", "timestep"),
    "门禁": ("preflight", "case_workflow", "guard", "rejected"),
    "被拒绝": ("rejected", "preflight", "guard"),
    "被拦截": ("rejected", "preflight", "guard"),
    "收口": ("closeout", "accepted", "autoloop"),
    "验收": ("acceptance", "accepted", "review"),
    "图审": ("render-review", "image review"),
    "证据": ("evidence", "receipt"),
    "账本": ("ledger", "evolution_ledger"),
    "索引": ("index", "reindex", "sidecar"),
    "检索": ("search", "bm25", "query"),
    "查询": ("search", "query", "bm25"),
    "中文": ("chinese", "cjk", "bm25"),
    "峰值": ("peak", "maximum"),
    "围压": ("confining", "confinement"),
    "应力": ("stress",),
    "位移": ("displacement",),
    "接触力": ("contact force",),
    "胶结": ("bond", "bonded", "cohesion", "pbond"),
    "刚体块": ("rblock", "rigid block"),
}

# Chinese function words. They are dropped from QUERY tokens only: documents
# still index them (harmless), but a question like "锚索怎么上色" must not spend
# its scoring budget on 怎么/么上, which occur in nearly every note and
# therefore carry no discriminating power.
STOPWORDS: frozenset[str] = frozenset({
    "怎么", "么办", "怎样", "如何", "什么", "为何", "哪里", "哪个", "哪些",
    "可以", "能否", "是否", "应该", "需要", "一个", "这个", "那个", "现在",
    "问题", "情况", "时候", "一般", "已经", "还是", "或者", "但是", "因为",
    "所以", "如果", "然后", "然后呢", "一下", "一点", "一些", "没有", "不是",
    "我的", "我们", "你们", "他们", "自己", "这个呢",
})


def query_terms(text: str) -> list[str]:
    """Tokens to score against for a user query.

    Same tokenizer as indexing, minus Chinese function words. A one-character
    token is also dropped: single-character CJK has no discriminating power and
    the bigram window already covers every two-character phrase.
    """
    tokens: list[str] = []
    for token in tokenize(text):
        if token in STOPWORDS:
            continue
        if CJK_RE.match(token) and len(token) == 1:
            continue
        tokens.append(token)
    return tokens


def tokenize(text: str) -> list[str]:
    """Tokenize mixed Chinese/English text.

    Chinese runs longer than two characters are also split into bigrams, which
    is what makes unsegmented Chinese queries workable without a dictionary.
    """
    tokens: list[str] = []
    for match in TOKEN_RE.finditer(text.casefold()):
        token = match.group().strip(".:/+#-")
        if not token:
            continue
        tokens.append(token)
        if CJK_RE.match(token) and len(token) > 2:
            tokens.extend(token[i : i + 2] for i in range(len(token) - 1))
    return tokens


def expand_query_terms(terms: Iterable[str]) -> list[tuple[str, float]]:
    """Expand query terms with bilingual synonyms.

    Returns ``(term, weight)`` pairs; the original terms keep weight 1.0.
    """
    weighted: list[tuple[str, float]] = []
    seen: set[str] = set()
    originals = list(terms)
    for term in originals:
        if term not in seen:
            seen.add(term)
            weighted.append((term, 1.0))
    for term in originals:
        lowered = term.casefold()
        for key, values in SYNONYMS.items():
            key_lower = key.casefold()
            hit = key_lower == lowered or (len(key_lower) >= 2 and key_lower in lowered)
            if not hit:
                continue
            for value in values:
                for token in tokenize(value):
                    if token and token not in seen:
                        seen.add(token)
                        weighted.append((token, SYNONYM_WEIGHT))
    return weighted


@dataclass
class BM25Index:
    """In-memory BM25 index over personal knowledge entries."""

    entry_count: int
    avg_len: float
    doc_len: list[float]
    kinds: list[str] = field(default_factory=list)
    postings: dict[str, dict[int, float]] = field(default_factory=dict)
    vocab_size: int = 0

    @classmethod
    def build(cls, entries: list[dict[str, Any]]) -> "BM25Index":
        doc_len: list[float] = []
        kinds: list[str] = []
        postings: dict[str, dict[int, float]] = {}
        for position, entry in enumerate(entries):
            fields = _entry_fields(entry)
            kinds.append(str(entry.get("kind") or ""))
            local: dict[str, float] = {}
            length = 0.0
            for name, text, weight in fields:
                tokens = tokenize(text)
                length += len(tokens) * weight
                for token in tokens:
                    local[token] = local.get(token, 0.0) + weight
            doc_len.append(length)
            for token, tf in local.items():
                postings.setdefault(token, {})[position] = tf
        average = sum(doc_len) / len(doc_len) if doc_len else 0.0
        return cls(
            entry_count=len(entries),
            avg_len=average,
            doc_len=doc_len,
            kinds=kinds,
            postings=postings,
            vocab_size=len(postings),
        )

    def score(self, query: str) -> dict[int, float]:
        """Return ``entry position -> BM25 score`` for entries sharing a term."""
        # Query-side tokenisation drops Chinese function words; the index keeps
        # them, so a document that literally contains 怎么 still matches if it
        # also contains a content term. See query_terms().
        terms = query_terms(query)
        if not terms:
            return {}
        scores: dict[int, float] = {}
        for term, weight in expand_query_terms(terms):
            posting = self.postings.get(term)
            if not posting:
                continue
            df = len(posting)
            idf = _idf(self.entry_count, df)
            for position, tf in posting.items():
                length = self.doc_len[position] or 1.0
                norm = K1 * (1 - B + B * length / (self.avg_len or 1.0))
                contribution = idf * (tf * (K1 + 1)) / (tf + norm)
                contribution *= KIND_PRIOR.get(self.kinds[position] if position < len(self.kinds) else "", 1.0)
                scores[position] = scores.get(position, 0.0) + contribution * weight
        return scores


def _idf(n_docs: int, df: int) -> float:
    """Robertson-Sparck Jones IDF, always positive."""
    return max(0.0, math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5)))


def _entry_fields(entry: dict[str, Any]) -> list[tuple[str, str, float]]:
    title = str(entry.get("title") or "")
    tags = " ".join(str(tag) for tag in entry.get("tags") or [])
    path = str(entry.get("local_path") or entry.get("source_path") or "")
    if entry.get("source_read_mode") and path:
        # Filename-only catalog records otherwise tokenize as "example.dat",
        # so searching "example" can find old summaries but miss the source.
        title += "\n" + Path(path.replace("\\", "/")).stem
    body = str(entry.get("search_text") or "")
    kind = str(entry.get("kind") or "")
    cap = BODY_CHARS_ASSET if kind in ASSET_KINDS else BODY_CHARS_FULL
    return [
        ("title", title, FIELD_WEIGHTS["title"]),
        ("tags", tags, FIELD_WEIGHTS["tags"]),
        ("path", path, FIELD_WEIGHTS["path"]),
        ("body", body[:cap], FIELD_WEIGHTS["body"]),
    ]


_CACHE: dict[tuple, BM25Index] = {}

# On-disk sidecar for the built index.
#
# Measured on this machine (91,462 entries, 1.1 GB unified index):
#   json.load 6.2 s + BM25Index.build 16.4 s = ~23 s cold, and ~29 s through
#   the real search path once load_index() also parses the document.
#   Loading the built index from pickle instead: 0.9 s.
#
# The sidecar is keyed by the source file's signature, so a reindex (which
# changes size/mtime/ctime) invalidates it automatically. It is written next to
# the index file with the same stem, and a corrupt or stale sidecar is ignored
# rather than fatal: the worst case is the old 23 s rebuild.
SIDECAR_SUFFIX = ".bm25.pickle"
SIDECAR_VERSION = 2


def _sidecar_path(index_path: Path) -> Path:
    return index_path.with_name(index_path.name + SIDECAR_SUFFIX)


def _signature_tuple(info) -> tuple:
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)


def _load_sidecar(index_path: Path, key: tuple) -> BM25Index | None:
    """Return the pickled index if it matches ``key``, else None.

    Never raises for a bad sidecar: an unreadable, truncated, older-version or
    stale file all mean 'rebuild', which is exactly what would happen anyway.
    """
    import pickle

    path = _sidecar_path(index_path)
    try:
        if not path.is_file():
            return None
        with path.open("rb") as handle:
            payload = pickle.load(handle)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("version") != SIDECAR_VERSION:
        return None
    if tuple(payload.get("source_signature") or ()) != key:
        return None
    built = payload.get("index")
    return built if isinstance(built, BM25Index) else None


def _write_sidecar(index_path: Path, key: tuple, built: BM25Index) -> None:
    """Write the pickled index; failure is non-fatal (the next run rebuilds)."""
    import os
    import pickle

    path = _sidecar_path(index_path)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    try:
        with temp.open("wb") as handle:
            pickle.dump({"version": SIDECAR_VERSION, "source_signature": key,
                         "index": built}, handle, protocol=5)
        os.replace(temp, path)
    except Exception:
        try:
            temp.unlink()
        except Exception:
            pass


def _file_signature(path: Path, info) -> tuple:
    # Atomic replacements can retain length and mtime. File identity/ctime
    # prevents another MCP process from indefinitely serving its old cache.
    return (str(path.resolve()), *_signature_tuple(info))


def load_index(index_path: Path) -> BM25Index:
    """Return a BM25 index for the given unified index file.

    Order: process cache -> pickle sidecar -> JSON rebuild (then write the
    sidecar). The sidecar is validated against the same signature the process
    cache uses, so a reindex invalidates both without an explicit call.
    """
    import json
    import os

    for _ in range(3):
        key = _file_signature(index_path, index_path.stat())
        cached = _CACHE.get(key)
        if cached is not None:
            return cached

        from_sidecar = _load_sidecar(index_path, key[1:])
        if from_sidecar is not None:
            _CACHE.clear()
            _CACHE[key] = from_sidecar
            return from_sidecar

        with index_path.open("r", encoding="utf-8-sig") as handle:
            opened = _file_signature(index_path, os.fstat(handle.fileno()))
            document = json.load(handle)
            finished = _file_signature(index_path, os.fstat(handle.fileno()))
        # On Windows path.stat() reports creation time as ctime, while
        # os.fstat() can report last-write time. Compare file identity and
        # content stamps across those APIs; retain ctime in the path cache key.
        same_file = lambda a, b: a[:4] == b[:4] and a[5] == b[5]
        if not same_file(key, opened) or opened != finished or key != _file_signature(index_path, index_path.stat()):
            continue
        built = BM25Index.build(list(document.get("entries") or []))
        if key != _file_signature(index_path, index_path.stat()):
            continue
        _CACHE.clear()
        _CACHE[key] = built
        # Persisting is a pure optimisation. A read-only data directory, a full
        # disk or a replaced implementation must never cost the caller its
        # search, so the call site guards it even though _write_sidecar already
        # swallows its own errors.
        try:
            _write_sidecar(index_path, key[1:], built)
        except Exception:
            pass
        return built
    raise RuntimeError("Index changed repeatedly during BM25 cache load; retry")


def invalidate() -> None:
    """Drop the cached index (used after a reindex in the same process)."""
    _CACHE.clear()
