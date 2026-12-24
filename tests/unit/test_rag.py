"""Corpus status rules, tenant filtering, abstention and the benchmark's metrics."""

import json

import pytest

from riskguard.evals import rag_benchmark
from riskguard.providers.base import ModelTurn
from riskguard.providers.scripted import ScriptedModel
from riskguard.rag import corpus
from riskguard.rag.corpus import DocumentStatus, build_chunks, load_documents
from riskguard.rag.embeddings import EmbeddingCache, benchmark_texts
from riskguard.rag.queries import load_queries
from riskguard.rag.rerank import rerank
from riskguard.rag.retrieval import KeywordStore, RagService
from riskguard.schemas.evaluation import DatasetSplit

ACME = "tenant-acme"


@pytest.fixture(scope="module")
def rag():
    return RagService.default()


def test_only_approved_documents_are_indexed():
    status = {d.entry.doc_id: d.entry.status for d in load_documents()}
    indexed = {c.doc_id for c in build_chunks()}
    assert indexed == {i for i, s in status.items() if s is DocumentStatus.APPROVED}
    assert "tprm-standard-v2" not in indexed and "ai-policy-draft" not in indexed


def test_a_changed_document_is_refused(tmp_path, monkeypatch):
    rows = json.loads(corpus.MANIFEST.read_text())
    rows[0]["sha256"] = "0" * 64
    changed = tmp_path / "manifest.json"
    changed.write_text(json.dumps(rows))
    monkeypatch.setattr(corpus, "MANIFEST", changed)
    with pytest.raises(ValueError, match="approved hash"):
        load_documents()


def test_nist_extract_is_complete_and_records_its_source():
    nist = json.loads(corpus.NIST_FILE.read_text())
    counts = {f: 0 for f in ("GOVERN", "MAP", "MEASURE", "MANAGE")}
    for item in nist["subcategories"]:
        counts[item["id"].split()[0]] += 1
        assert item["text"].endswith(".") and item["printed_page"] == item["pdf_page"] - 5
    assert counts == {"GOVERN": 19, "MAP": 18, "MEASURE": 22, "MANAGE": 13}
    assert (nist["status"] == "APPROVED") == bool(nist["confirmed_by"])


def test_the_embedding_cache_is_complete():
    assert EmbeddingCache().missing(benchmark_texts()) == []


@pytest.mark.parametrize("strategy", rag_benchmark.STRATEGIES)
def test_no_store_returns_another_tenants_text(strategy):
    for store in rag_benchmark.stores(strategy, EmbeddingCache()).values():
        for query in load_queries(include_locked=False):
            assert {h.chunk.tenant_id for h in store.search(query.text, ACME, 50)} <= {
                ACME,
                corpus.SHARED_TENANT,
            }


def test_service_grounds_a_policy_question_and_abstains_otherwise(rag):
    found = rag.search("How long is independent evidence valid?", ACME)
    assert found.decision == "grounded" and found.hits[0].chunk.chunk_id == "tprm-standard-v3.s3"
    assert "12 months" in found.hits[0].chunk.text
    refused = rag.search("What is the travel expense limit for hotels?", ACME)
    assert refused.decision == "abstain" and refused.hits == []


def test_service_degrades_to_keywords_when_embeddings_are_unavailable(rag):
    result = rag.search("encryption keys rotated schedule", ACME)  # not in the cache
    assert result.degraded and result.hits


def test_locked_queries_are_excluded_from_the_benchmark():
    splits = {q.split for q in load_queries(include_locked=False)}
    assert DatasetSplit.LOCKED_TEST not in splits
    sections = {f"{c.doc_id}#{s}" for c in build_chunks() for s in c.sections}
    assert all(set(q.relevant) <= sections for q in load_queries())


def test_metrics_and_threshold_on_known_answers():
    query = next(q for q in load_queries() if q.relevant == ["tprm-standard-v3#3"])
    hits = KeywordStore(build_chunks()).search("independent evidence", ACME, 5)
    scores = rag_benchmark.query_metrics(query, hits)
    rank = [h.chunk.chunk_id for h in hits].index("tprm-standard-v3.s3") + 1
    assert scores["mrr"] == pytest.approx(1 / rank) and scores["recall@5"] == 1
    assert rag_benchmark.query_metrics(query, [])["recall@5"] == 0
    assert rag_benchmark.choose_threshold([0.6, 0.7], [0.2, 0.4]) == 0.5


def test_rerank_drops_unknown_and_repeated_ids():
    hits = KeywordStore(build_chunks()).search("independent evidence", ACME, 3)
    ids = [hits[1].chunk.chunk_id, "invented.s9", hits[1].chunk.chunk_id]
    model = ScriptedModel(lambda _: ModelTurn(text=json.dumps({"relevant_ids": ids})))
    ranked, _, _ = rerank(model, "independent evidence", hits)
    assert [h.chunk.chunk_id for h in ranked] == [hits[1].chunk.chunk_id]
