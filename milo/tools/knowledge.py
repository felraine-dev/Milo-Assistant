"""Second Brain: Local RAG document ingestion and semantic search."""

from __future__ import annotations

import hashlib
import math
import os
from copy import deepcopy
from functools import lru_cache
from io import BytesIO
from time import monotonic

from google import genai
from pypdf import PdfReader

from milo import index
from milo.policy import GENERATED, ROOT, workspace
from milo.safety import (
    RISK_HIGH,
    Action,
    Cancelled,
    Failure,
    approve,
    check_cancelled,
    deadline,
    redact,
    tool,
)

_EMBED_MODEL = "gemini-embedding-001"
_CHUNKER = "chars-800-150-v1"


@lru_cache(maxsize=1)
def _client():
    return genai.Client(http_options={"timeout": 30000})


def _embed_texts(texts):
    vectors = []
    for start in range(0, len(texts), 32):
        check_cancelled()
        if monotonic() >= deadline.get():
            raise TimeoutError
        batch = texts[start : start + 32]
        response = _client().models.embed_content(model=_EMBED_MODEL, contents=batch)
        if len(response.embeddings or []) != len(batch):
            raise ValueError("Embedding count mismatch")
        vectors.extend(e.values for e in response.embeddings)
    return vectors


def _vectors(texts, state):
    vectors = _embed_texts(texts)
    if not vectors or len(vectors) != len(texts):
        raise ValueError("Invalid vector count")
    size = state["dimensions"] or len(vectors[0])
    if any(
        len(v) != size or not any(v) or not all(map(math.isfinite, v)) for v in vectors
    ):
        raise ValueError("Invalid vectors or incompatible dimensions")
    return vectors


def _chunk_text(text: str, chunk_size: int = 800, overlap: int = 150) -> list[str]:
    """Split text into overlapping chunks to preserve context across boundaries."""
    if not 0 <= overlap < chunk_size:
        raise ValueError("Invalid chunk geometry")
    chunks = []
    start = 0
    text_len = len(text)
    while start < text_len:
        end = min(start + chunk_size, text_len)
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end == text_len:
            break
        start += chunk_size - overlap
    return chunks


def _extract_text(path, data):
    if path.suffix.lower() == ".pdf":
        reader = PdfReader(BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if b"\0" in data:
        raise ValueError("Binary input")
    return data.decode("utf-8-sig")


_EXTENSIONS = {".md", ".txt", ".pdf", ".py", ".js", ".json"}


def _files(target):
    if any(
        part.casefold() in GENERATED or part.startswith(".")
        for part in target.relative_to(ROOT).parts
    ):
        raise ValueError("Hidden or generated path")
    if target.is_file():
        if target.suffix.lower() not in _EXTENSIONS:
            raise ValueError("Unsupported file")
        yield target
        return

    def abort(error):
        raise error

    for root, dirs, files in os.walk(target, onerror=abort):
        for folder in dirs.copy():
            if folder.startswith(".") or folder.lower() in GENERATED:
                dirs.remove(folder)
                continue
            workspace(os.path.join(root, folder))
        for name in files:
            if (
                not name.startswith(".")
                and os.path.splitext(name)[1].lower() in _EXTENSIONS
            ):
                yield workspace(os.path.join(root, name))


def _compatible(state):
    return state["model"] == _EMBED_MODEL and state["chunker"] == _CHUNKER


def _scan(target):
    manifest = {}
    size = 0
    for path in _files(target):
        size += path.stat().st_size
        if size > 5_000_000 or len(manifest) >= 100:
            raise ValueError("Select fewer files")
        manifest[path.relative_to(ROOT).as_posix()] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    return manifest, size


@tool(risk=RISK_HIGH, prepared=True)
def ingest_documents(target_path: str, mode: str = "update") -> str:
    """Index workspace text. Use sync for a directory, remove for a source or folder, rebuild for the entire workspace."""
    if mode not in {"update", "sync", "remove", "rebuild"}:
        raise ValueError("Invalid index operation")
    target = workspace(target_path)
    if (mode == "rebuild" and target != ROOT) or (
        mode == "sync" and not target.is_dir()
    ):
        raise ValueError("Invalid scope")
    if mode != "remove" and not target.exists():
        raise FileNotFoundError
    previous = index.load(ROOT)
    if previous and not _compatible(previous) and mode not in {"rebuild", "remove"}:
        return Failure("Index incompatible. Request an approved workspace rebuild.")
    old = previous["sources"] if previous else {}
    scope = target.relative_to(ROOT).as_posix()
    manifest, size = ({}, 0) if mode == "remove" else _scan(target)
    removed = sorted(
        name
        for name in old
        if mode != "update"
        and name not in manifest
        and (scope == "." or name == scope or name.startswith(scope + "/"))
    )
    changed = {
        name: digest
        for name, digest in manifest.items()
        if mode == "rebuild" or old.get(name, {}).get("digest") != digest
    }
    if not removed and not changed and mode != "rebuild":
        return "No index changes required."
    preview = (
        f"{mode} index in {index.directory(ROOT)}. Scanned {size} bytes.\n"
        f"Send up to {len(changed)} files to Gemini embeddings (empty files retire prior text):\n"
        + "\n".join(sorted(changed))
        + "\nRemove indexed sources:\n"
        + "\n".join(removed)
    )
    return Action(
        preview, lambda: _index(target, mode, previous, manifest, changed, removed)
    )


def _index(target, mode, previous, manifest, changed, removed):
    with index.writer(ROOT):
        if (
            index.load(ROOT) != previous
            or mode != "remove"
            and _scan(target)[0] != manifest
        ):
            raise ValueError("Index or files changed after preview")
        fresh = not previous or mode == "rebuild"
        state = (
            index.fresh(ROOT, _EMBED_MODEL, _CHUNKER) if fresh else deepcopy(previous)
        )
        store = index.collection(ROOT, state, create=fresh)
        reports = []
        failed = False
        for name, digest in changed.items():
            check_cancelled()
            if monotonic() >= deadline.get():
                raise TimeoutError
            try:
                path = workspace(name)
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError("Source changed")
                raw = redact(_extract_text(path, data))
                if (
                    len(raw) > 1_000_000
                    or path.suffix.lower() == ".pdf"
                    and not raw.strip()
                ):
                    raise ValueError("Oversized or unreadable document")
                chunks = _chunk_text(raw)
                if not chunks:
                    state["sources"].pop(name, None)
                    reports.append(f"{name} empty, excluded")
                    continue
                vectors = _vectors(chunks, state)
                index.stage(store, state, name, chunks, vectors, digest)
                state["dimensions"] = len(vectors[0])
                reports.append(f"{name} indexed {len(chunks)} chunks")
            except (TimeoutError, Cancelled):
                raise
            except Exception as exc:  # noqa: BLE001 - retain the previous source on extraction or provider failures
                failed = True
                reports.append(f"{name} failed ({type(exc).__name__})")
        if failed and mode == "rebuild":
            index.client(ROOT).delete_collection(state["collection"])
            return Failure(
                "Rebuild discarded. Previous index retained.\n" + "\n".join(reports)
            )
        for name in removed:
            state["sources"].pop(name, None)
            reports.append(f"{name} removed")
        check_cancelled()
        index.publish(ROOT, state)
        try:
            index.retire(ROOT, previous, state, store)
        except Exception:  # noqa: BLE001 - publication already succeeded
            failed = True
            reports.append("Index updated but inactive vector cleanup failed.")
        report = "\n".join(reports) or "Empty index."
        return Failure(report) if failed else report


@tool()
def query_knowledge_base(query: str, top_k: int = 4) -> str:
    """Retrieve relevant passages with workspace-relative source and chunk citations."""
    state = index.load(ROOT)
    if not state and (index.directory(ROOT) / "chroma.sqlite3").exists():
        return Failure(
            "No active index. Earlier data remains on disk. Re-ingest selected source files to query them."
        )
    if not state or not state["sources"]:
        return "Second Brain is empty. Ingest documents first."
    if not _compatible(state):
        return Failure("Incompatible index. Rebuild first.")
    query = redact(query.strip())[:1024]
    if not query or not 1 <= top_k <= 10:
        raise ValueError("Invalid query")
    approve(f"Send query to Gemini embeddings? {query!r}", routine=True)
    vector = _vectors([query], state)
    return retrieve(index.collection(ROOT, state), state, vector, top_k)


def retrieve(store, state, vector, top_k):
    """Use the same ranking and abstention rules for real and evaluation indexes."""
    live = [record["generation"] for record in state["sources"].values()]
    results = store.query(
        query_embeddings=vector,
        where={"generation": {"$in": live}},
        n_results=min(top_k * 3, sum(r["count"] for r in state["sources"].values())),
    )
    passages = []
    seen = set()
    positions = set()
    for text, meta, distance in zip(
        results["documents"][0],
        results["metadatas"][0],
        results["distances"][0],
        strict=True,
    ):
        pos = (meta["source"], meta["chunk"])
        if (
            distance > 0.45
            or text in seen
            or any((pos[0], pos[1] + i) in positions for i in (-1, 0, 1))
        ):
            continue
        positions.add(pos)
        seen.add(text)
        passages.append(f"[{pos[0]} | chunk {pos[1]}]\n{text}")
        if len(passages) == top_k:
            break
    return "\n\n".join(passages)[:8000] or "No sufficiently relevant context found."


@tool()
def list_knowledge_sources(page: int = 1) -> str:
    """Show one page of 25 indexed workspace sources and chunk counts."""
    if page < 1:
        raise ValueError("Invalid page")
    state = index.load(ROOT)
    if not state:
        if (index.directory(ROOT) / "chroma.sqlite3").exists():
            return "Legacy or inactive index found. Use approved ingestion to build a current index."
        return "Second Brain is empty."
    sources = state["sources"]
    names = sorted(sources)[(page - 1) * 25 : page * 25]
    return f"{len(sources)} sources, page {page}\n" + "\n".join(
        f"{n} ({sources[n]['count']} chunks)" for n in names
    )
