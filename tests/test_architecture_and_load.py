"""Architecture, validation, DI, BM25 ranking, caching, and synthetic load tests for RAG_Project."""

from __future__ import annotations

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.rag_engine.contracts import ChunkSpec, GraphFactProvider, MetricsRecorder, RetrievalQuery
from src.rag_engine.indexer import BM25InvertedIndex, SlidingWindowChunker
from src.rag_engine.pipeline import (
    HybridRagEngine,
    InMemoryGraphFactProvider,
    InMemoryMetricsRecorder,
    QueryCache,
    ServiceContainer,
    run_synthetic_load_test,
)


class _StubGraphProvider:
    def query_facts(self, query_text: str) -> list[str]:
        return [f"[Stub] --(matches)--> [{query_text.split()[0]}]"]


class TestRAGArchitectureAndLoad(unittest.TestCase):
    def test_dto_validation_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            ChunkSpec(chunk_size=10, chunk_overlap=10)
        with self.assertRaises(ValueError):
            ChunkSpec(chunk_size=0, chunk_overlap=0)
        with self.assertRaises(ValueError):
            RetrievalQuery(query_text="   ")
        with self.assertRaises(ValueError):
            RetrievalQuery(query_text="valid", top_k=0)
        with self.assertRaises(ValueError):
            RetrievalQuery(query_text="valid", lexical_weight=0.0, graph_weight=0.0)
        with self.assertRaises(ValueError):
            RetrievalQuery(query_text="valid", lexical_weight=math.nan)

    def test_sliding_window_chunker_overlap_and_empty_rejection(self) -> None:
        chunker = SlidingWindowChunker()
        chunks = chunker.chunk(
            doc_id="doc-1",
            text="alpha beta gamma delta epsilon zeta eta theta",
            spec=ChunkSpec(chunk_size=4, chunk_overlap=1),
        )
        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0].text, "alpha beta gamma delta")
        self.assertEqual(chunks[1].text, "delta epsilon zeta eta")
        with self.assertRaises(ValueError):
            chunker.chunk(doc_id="doc-1", text="   ", spec=ChunkSpec())

    def test_bm25_ranks_most_relevant_chunk_first(self) -> None:
        index = BM25InvertedIndex()
        chunker = SlidingWindowChunker()
        index.add_chunks(
            chunker.chunk(
                "d1",
                "Cooking recipes use olive oil tomatoes and fresh basil",
                ChunkSpec(chunk_size=20, chunk_overlap=0),
            )
        )
        index.add_chunks(
            chunker.chunk(
                "d2",
                "Hybrid GraphRAG fuses Qdrant dense vector similarity with RDF ontological knowledge triples",
                ChunkSpec(chunk_size=20, chunk_overlap=0),
            )
        )
        hits = index.search("Qdrant RDF ontological vector similarity", top_k=2)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][0].doc_id, "d2")

    def test_dependency_injection_and_cache_invalidation(self) -> None:
        container = ServiceContainer()
        recorder = InMemoryMetricsRecorder()
        container.register_instance(MetricsRecorder, recorder)
        container.register_instance(GraphFactProvider, _StubGraphProvider())

        engine = HybridRagEngine.create_default(
            graph_provider=container.resolve(GraphFactProvider),
            metrics=container.resolve(MetricsRecorder),
        )
        engine.ingest_document(
            "manual-1",
            "Kubernetes liveness probes restart unhealthy containers automatically.",
            ChunkSpec(chunk_size=12, chunk_overlap=2),
        )

        query = RetrievalQuery(query_text="Kubernetes liveness", top_k=3)
        first = engine.retrieve(query)
        second = engine.retrieve(query)
        self.assertFalse(first.cache_hit)
        self.assertTrue(second.cache_hit)
        self.assertEqual(first.chunks[0].source, "hybrid")
        self.assertEqual(len(recorder.events), 2)

        # New ingestion must invalidate stale cache entries cleanly.
        engine.ingest_document(
            "manual-2",
            "Kubernetes readiness probes control endpoint traffic routing.",
            ChunkSpec(chunk_size=12, chunk_overlap=2),
        )
        third = engine.retrieve(query)
        self.assertFalse(third.cache_hit)

    def test_lru_query_cache_eviction(self) -> None:
        cache = QueryCache(capacity=2)
        engine = HybridRagEngine.create_default()
        engine.ingest_document("d1", "alpha beta gamma", ChunkSpec(chunk_size=10, chunk_overlap=0))
        res_a = engine.retrieve(RetrievalQuery(query_text="alpha", top_k=1))
        cache.put(("alpha", 1), res_a)
        cache.put(("beta", 1), res_a)
        cache.put(("gamma", 1), res_a)
        self.assertIsNone(cache.get(("alpha", 1)))
        self.assertIsNotNone(cache.get(("gamma", 1)))

    def test_synthetic_load_sla_and_throughput(self) -> None:
        facts = InMemoryGraphFactProvider([("GraphRAG", "improves", "factual precision")])
        engine = HybridRagEngine.create_default(graph_provider=facts)
        for idx in range(25):
            engine.ingest_document(
                f"doc-{idx}",
                f"Enterprise retrieval corpus document {idx} covering GraphRAG vector indexing and observability probes.",
                ChunkSpec(chunk_size=20, chunk_overlap=2),
            )
        report = run_synthetic_load_test(
            engine=engine,
            queries=[
                RetrievalQuery(query_text="GraphRAG vector indexing", top_k=5),
                RetrievalQuery(query_text="observability probes enterprise", top_k=5),
            ],
            iterations=300,
            max_p95_ms=25.0,
        )
        self.assertEqual(report.iterations, 300)
        self.assertGreater(report.cache_hit_ratio, 0.95)
        self.assertLess(report.p95_ms, 25.0)
        self.assertGreater(report.throughput_qps, 500.0)


if __name__ == "__main__":
    unittest.main()
