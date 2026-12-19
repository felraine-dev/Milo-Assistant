"""Second Brain: Local RAG document ingestion and semantic search."""

from __future__ import annotations

import hashlib
import os
from io import BytesIO
from time import monotonic

import chromadb
from google import genai
from pypdf import PdfReader

from milo.policy import GENERATED, ROOT, workspace
from milo.safety import RISK_HIGH, Action, approve, deadline, redact, tool

_DB_PATH = ROOT / ".milo_brain"
_COLLECTION_NAME = "milo_second_brain"
_EMBED_MODEL = "gemini-embedding-001"


def _get_collection():
    if _DB_PATH.is_symlink() or os.path.isjunction(_DB_PATH):
        raise ValueError("Linked index")
    client = chromadb.PersistentClient(
        path=str(_DB_PATH),
        settings=chromadb.config.Settings(anonymized_telemetry=False),
    )
    return client.get_or_create_collection(name=_COLLECTION_NAME)


def _embed_texts(texts: list[str]) -> list[list[float]]:
    client = genai.Client(http_options={"timeout": 30000})
    embeddings = []
    for text in texts:
        if monotonic() >= deadline.get():
            raise TimeoutError
        response = client.models.embed_content(
            model=_EMBED_MODEL,
            contents=text,
        )
        embeddings.append(response.embeddings[0].values)
    return embeddings


def _chunk_text(text: str, chunk_size: int = 800, overlap: int = 150) -> list[str]:
    """Split text into overlapping chunks to preserve context across boundaries."""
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
    return data.decode("utf-8", errors="replace")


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
    for root, dirs, files in os.walk(target):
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


@tool(risk=RISK_HIGH, prepared=True)
def ingest_documents(target_path: str) -> str:
    """Index workspace documents locally after approval for Gemini embeddings."""
    target = workspace(target_path)
    manifest = {}
    size = 0
    for path in _files(target):
        size += path.stat().st_size
        if size > 5_000_000 or len(manifest) >= 100:
            raise ValueError("Select fewer files")
        manifest[path] = hashlib.sha256(path.read_bytes()).digest()
    if not manifest:
        return "No supported files"
    listing = "\n".join(str(path.relative_to(ROOT)) for path in manifest)
    return Action(
        f"Send text from {len(manifest)} files ({size} bytes) to Gemini "
        f"for embedding and store in {_DB_PATH}?\n{listing}",
        lambda: _index(manifest),
    )


def _index(manifest):
    collection = _get_collection()
    total_chunks = 0
    indexed_files = 0

    for file_path, expected in manifest.items():
        data = workspace(file_path).read_bytes()
        if hashlib.sha256(data).digest() != expected:
            raise ValueError("Source changed")
        raw_text = redact(_extract_text(file_path, data))
        if len(raw_text) > 1_000_000:
            raise ValueError("Document too large")
        chunks = _chunk_text(raw_text)
        if not chunks:
            continue

        embeddings = _embed_texts(chunks)
        abs_path = os.path.abspath(file_path)
        ids = [
            hashlib.sha256(f"{abs_path}:{i}".encode()).hexdigest()[:16]
            for i in range(len(chunks))
        ]
        metadatas = [{"source": abs_path, "chunk": i} for i in range(len(chunks))]

        collection.upsert(
            ids=ids,
            documents=chunks,
            embeddings=embeddings,
            metadatas=metadatas,
        )
        total_chunks += len(chunks)
        indexed_files += 1

    return f"Indexed {total_chunks} semantic chunks across {indexed_files} file(s) into Second Brain."


@tool()
def query_knowledge_base(query: str, top_k: int = 4) -> str:
    """Semantically search Milo's Second Brain for notes, code, or documentation matching a concept.

    Args:
        query: The natural language question or concept to search for.
        top_k: Number of most relevant text chunks to retrieve. Defaults to 4.
    """
    collection = _get_collection()
    if collection.count() == 0:
        return "Second Brain is currently empty. Use ingest_documents first to index some files."

    query = redact(query)[:1024]
    top_k = min(10, max(1, top_k))
    approve(f"Send query to Gemini embeddings? {query!r}")
    query_embedding = _embed_texts([query])[0]
    results = collection.query(
        query_embeddings=[query_embedding],
        n_results=min(top_k, collection.count()),
    )

    documents = results.get("documents", [[]])[0]
    metadatas = results.get("metadatas", [[]])[0]

    if not documents:
        return f"No relevant context found for: '{query}'"

    formatted = []
    for doc, meta in zip(documents, metadatas):
        os.path.basename(meta.get("source", "unknown"))
        formatted.append(f"\n{doc}")

    return "\n\n---\n\n".join(formatted)


@tool()
def list_knowledge_sources() -> str:
    """List all unique files currently indexed inside Milo's Second Brain."""
    collection = _get_collection()
    count = collection.count()
    if count == 0:
        return "Second Brain is empty (0 chunks indexed)."

    data = collection.get(include=["metadatas"])
    sources = sorted(
        {
            meta["source"]
            for meta in data.get("metadatas", [])
            if meta and "source" in meta
        }
    )
    source_list = "\n".join(f"- {src}" for src in sources)
    return f"Total indexed chunks: {count}\nIndexed sources:\n{source_list}"
