"""Publish staged Chroma vectors via a workspace-local manifest."""

import json
import os
import tempfile
from pathlib import Path
from uuid import uuid4

import chromadb
from filelock import FileLock


def directory(root):
    folder = root / ".milo_brain"
    for path in (folder, folder / "active.json", folder / "writer.lock"):
        if (
            path.is_symlink()
            or os.path.isjunction(path)
            or (path.is_file() and path.stat().st_nlink > 1)
        ):
            raise ValueError("Linked index")
    return folder


def load(root):
    path = directory(root) / "active.json"
    if not path.exists():
        return None
    state = json.loads(path.read_text(encoding="utf-8"))
    if state["workspace"] != str(root):
        raise ValueError("Index belongs to another workspace")
    return state


def fresh(root, model, chunker):
    return {
        "workspace": str(root),
        "model": model,
        "chunker": chunker,
        "dimensions": 0,
        "collection": "milo_" + uuid4().hex,
        "sources": {},
    }


def writer(root):
    folder = directory(root)
    folder.mkdir(exist_ok=True)
    return FileLock(str(folder / "writer.lock"), timeout=2)


def publish(root, state):
    folder = directory(root)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as handle:
        temp = Path(handle.name)
        handle.write(json.dumps(state).encode())
    try:
        os.replace(temp, folder / "active.json")
    finally:
        temp.unlink(missing_ok=True)


def client(root):
    return chromadb.PersistentClient(
        path=str(directory(root)),
        settings=chromadb.config.Settings(anonymized_telemetry=False),
    )


def collection(root, state, *, create=False):
    db = client(root)
    if create:
        return db.create_collection(
            name=state["collection"],
            metadata={"hnsw:space": "cosine"},
            embedding_function=None,
        )
    return db.get_collection(name=state["collection"], embedding_function=None)


def stage(store, state, source, chunks, embeddings, digest):
    generation = uuid4().hex
    for start in range(0, len(chunks), 128):
        indices = range(start, min(start + 128, len(chunks)))
        store.upsert(
            ids=[f"{generation}-{i}" for i in indices],
            documents=chunks[start : start + 128],
            embeddings=embeddings[start : start + 128],
            metadatas=[
                {"source": source, "chunk": i + 1, "generation": generation}
                for i in indices
            ],
        )
    state["sources"][source] = {
        "generation": generation,
        "digest": digest,
        "count": len(chunks),
    }


def retire(root, previous, current, store):
    if not previous:
        return
    if previous["collection"] != current["collection"]:
        client(root).delete_collection(previous["collection"])
        return
    for name, record in previous["sources"].items():
        if current["sources"].get(name) != record:
            store.delete(where={"generation": record["generation"]})
