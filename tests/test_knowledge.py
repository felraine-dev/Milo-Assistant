from unittest.mock import Mock

import pytest

from milo import index, policy, safety
from milo.tools import knowledge as kb


def vector(text):
    text = text.lower()
    if "violet" in text:
        return [1.0, 0.0, 0.0]
    if "apple" in text:
        return [0.0, 1.0, 0.0]
    return [0.0, 0.0, 1.0]


REAL_EMBED = kb._embed_texts


@pytest.fixture(autouse=True)
def corpus(tmp_path, monkeypatch):
    monkeypatch.setattr(policy, "ROOT", tmp_path)
    monkeypatch.setattr(kb, "ROOT", tmp_path)
    monkeypatch.setattr(
        kb, "_embed_texts", Mock(side_effect=lambda batch: list(map(vector, batch)))
    )
    token = safety.approver.set(lambda _: True)
    yield tmp_path
    safety.approver.reset(token)


def test_empty_read(corpus):
    assert "empty" in kb.list_knowledge_sources()
    assert "empty" in kb.query_knowledge_base("abc")
    assert not (corpus / ".milo_brain").exists()


def test_updates_and_sync(corpus):
    a = corpus / "colors.md"
    a.write_text("violet " * 320)
    b = corpus / "fruit.txt"
    b.write_text("apple")
    kb.ingest_documents(".")
    assert kb._embed_texts.call_count == 2
    kb.ingest_documents(".")
    assert kb._embed_texts.call_count == 2
    assert "colors.md | chunk" in kb.query_knowledge_base("violet")
    assert "fruit.txt" in kb.query_knowledge_base("apple")
    assert "No sufficiently" in kb.query_knowledge_base("astronomy")
    a.write_text("violet note")
    kb.ingest_documents(a.name)
    assert index.collection(corpus, index.load(corpus)).count() == 2
    a.write_text("")
    kb.ingest_documents(a.name)
    assert "colors.md" not in kb.list_knowledge_sources()
    b.rename(corpus / "renamed.txt")
    kb.ingest_documents(".", "sync")
    assert "fruit.txt" not in kb.list_knowledge_sources()
    assert "renamed.txt" in kb.query_knowledge_base("apple")
    kb.ingest_documents("renamed.txt", "remove")
    assert "empty" in kb.query_knowledge_base("apple")
    assert (corpus / "renamed.txt").exists()


def test_failure_and_rebuild(corpus, monkeypatch):
    path = corpus / "a.txt"
    path.write_text("violet")
    kb.ingest_documents(".")
    previous = index.load(corpus)
    path.write_text("apple")
    (corpus / "broken.pdf").write_bytes(b"not pdf")
    with monkeypatch.context() as m:
        m.setattr(kb, "_embed_texts", lambda _: [])
        assert isinstance(kb.ingest_documents("."), safety.Failure)
    assert index.load(corpus) == previous
    assert isinstance(kb.ingest_documents(".", "rebuild"), safety.Failure)
    assert "violet" in kb.query_knowledge_base("violet")
    (corpus / "broken.pdf").unlink()
    monkeypatch.setattr(kb, "_CHUNKER", "changed")
    assert isinstance(kb.ingest_documents("."), safety.Failure)
    kb.ingest_documents(".", "rebuild")
    assert "apple" in kb.query_knowledge_base("apple")


def test_interrupted_publication(corpus, monkeypatch):
    path = corpus / "a.txt"
    path.write_text("violet")
    kb.ingest_documents(".")
    path.write_text("apple")
    monkeypatch.setattr(index, "publish", Mock(side_effect=OSError))
    with pytest.raises(OSError):
        kb.ingest_documents(".")
    assert "violet" in kb.query_knowledge_base("violet")
    assert "No sufficiently" in kb.query_knowledge_base("apple")


def test_bounds(corpus, monkeypatch):
    with pytest.raises(ValueError):
        kb._chunk_text("x", 4, 4)
    for vectors in ([], [[0.0]], [[1.0]], [[float("nan"), 1.0]]):
        monkeypatch.setattr(kb, "_embed_texts", Mock(return_value=vectors))
        with pytest.raises(ValueError):
            kb._vectors(["a"], {"dimensions": 2})


def test_workspace_isolation_and_scoped_sync(corpus, monkeypatch):
    notes = corpus / "notes"
    notes.mkdir()
    file = notes / "fruit.txt"
    file.write_text("apple")
    (corpus / "color.txt").write_text("violet")
    kb.ingest_documents(".")
    file.unlink()
    kb.ingest_documents("notes", "sync")
    assert "fruit.txt" not in kb.list_knowledge_sources()
    assert "color.txt" in kb.list_knowledge_sources()
    other = corpus / "second"
    other.mkdir()
    monkeypatch.setattr(kb, "ROOT", other)
    monkeypatch.setattr(policy, "ROOT", other)
    assert "empty" in kb.query_knowledge_base("violet")
    assert not (other / ".milo_brain").exists()


def test_batched_embeddings(monkeypatch):
    from types import SimpleNamespace

    client = Mock()

    def embed(*, model, contents):
        return SimpleNamespace(
            embeddings=[SimpleNamespace(values=vector(t)) for t in contents]
        )

    client.models.embed_content.side_effect = embed
    monkeypatch.setattr(kb, "_client", lambda: client)
    texts = ["apple"] * 32 + ["violet"]
    assert REAL_EMBED(texts) == list(map(vector, texts))
    assert client.models.embed_content.call_count == 2


def test_scanned_pdf_and_partial_progress(corpus):
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(str(corpus / "scan.pdf"))
    (corpus / "note.txt").write_text("apple")
    result = kb.ingest_documents(".")
    assert isinstance(result, safety.Failure)
    assert "scan.pdf failed" in result and "note.txt indexed" in result
    assert "note.txt" in kb.query_knowledge_base("apple")
