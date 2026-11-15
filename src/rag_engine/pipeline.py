"""Modular DI container, LRU query cache, Hybrid RAG orchestrator, and load runner."""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from src.rag_engine.contracts import (
    ChunkSpec,
    GraphFactProvider,
    HybridRetrievalResult,
    LexicalIndex,
    LoadBenchmarkReport,
    MetricsRecorder,
    RankedChunk,
    RetrievalQuery,
    TextChunker,
)
from src.rag_engine.indexer import BM25InvertedIndex, SlidingWindowChunker


class InMemoryMetricsRecorder:
    """Thread-safe telemetry recorder for latency and cache hit observations."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.events: list[tuple[str, float, bool]] = []

    def record(self, operation: str, latency_ms: float, cache_hit: bool) -> None:
        with self._lock:
            self.events.append((operation, float(latency_ms), bool(cache_hit)))


class InMemoryGraphFactProvider:
    """Lightweight keyword-indexed fact lookup compatible with KnowledgeGraphStore triples."""

    def __init__(self, triples: list[tuple[str, str, str]] | None = None) -> None:
        self._triples: list[tuple[str, str, str]] = list(triples or [])

    def add_triple(self, subject: str, predicate: str, obj: str) -> None:
        self._triples.append((subject.strip(), predicate.strip(), obj.strip()))

    def query_facts(self, query_text: str) -> list[str]:
        terms = {w.strip().lower() for w in query_text.split() if len(w.strip()) > 2}
        if not terms:
            return []
        matches: list[str] = []
        for s, p, o in self._triples:
            lowered = f"{s} {p} {o}".lower()
            if any(t in lowered for t in terms):
                fact = f"[{s}] --({p})--> [{o}]"
                if fact not in matches:
                    matches.append(fact)
        return matches


class QueryCache:
    """Bounded LRU cache minimizing repeat retrieval compute latency."""

    def __init__(self, capacity: int = 256) -> None:
        if capacity < 1:
            raise ValueError("capacity must be >= 1.")
        self._capacity = capacity
        self._lock = threading.Lock()
        self._store: OrderedDict[tuple[str, int], HybridRetrievalResult] = OrderedDict()

    def get(self, key: tuple[str, int]) -> HybridRetrievalResult | None:
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return None
            self._store.move_to_end(key)
            return item

    def put(self, key: tuple[str, int], value: HybridRetrievalResult) -> None:
        with self._lock:
            self._store[key] = value
            self._store.move_to_end(key)
            while len(self._store) > self._capacity:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


class ServiceContainer:
    """Decoupled dependency injection container for RAG components."""

    def __init__(self) -> None:
        self._factories: dict[type[Any], Callable[[], Any]] = {}
        self._singletons: dict[type[Any], Any] = {}

    def register_instance(self, interface: type[Any], instance: Any) -> None:
        self._singletons[interface] = instance

    def register_factory(self, interface: type[Any], factory: Callable[[], Any]) -> None:
        self._factories[interface] = factory

    def resolve(self, interface: type[Any]) -> Any:
        if interface in self._singletons:
            return self._singletons[interface]
        if interface not in self._factories:
            raise KeyError(f"No provider registered for {interface.__name__}.")
        instance = self._factories[interface]()
        self._singletons[interface] = instance
        return instance


class HybridRagEngine:
    """Clean-architecture Hybrid RAG engine fusing BM25 sparse search and graph facts."""

    def __init__(
        self,
        chunker: TextChunker,
        index: LexicalIndex,
        graph_provider: GraphFactProvider,
        metrics: MetricsRecorder,
        cache: QueryCache | None = None,
    ) -> None:
        self._chunker = chunker
        self._index = index
        self._graph = graph_provider
        self._metrics = metrics
        self._cache = cache or QueryCache()

    @classmethod
    def create_default(
        cls,
        graph_provider: GraphFactProvider | None = None,
        metrics: MetricsRecorder | None = None,
    ) -> HybridRagEngine:
        container = ServiceContainer()
        container.register_instance(TextChunker, SlidingWindowChunker())
        container.register_instance(LexicalIndex, BM25InvertedIndex())
        container.register_instance(GraphFactProvider, graph_provider or InMemoryGraphFactProvider())
        container.register_instance(MetricsRecorder, metrics or InMemoryMetricsRecorder())
        return cls(
            chunker=container.resolve(TextChunker),
            index=container.resolve(LexicalIndex),
            graph_provider=container.resolve(GraphFactProvider),
            metrics=container.resolve(MetricsRecorder),
        )

    def ingest_document(self, doc_id: str, text: str, spec: ChunkSpec | None = None) -> int:
        chunks = self._chunker.chunk(doc_id=doc_id, text=text, spec=spec or ChunkSpec())
        added = self._index.add_chunks(chunks)
        self._cache.clear()
        return added

    def retrieve(self, query: RetrievalQuery) -> HybridRetrievalResult:
        t0 = time.perf_counter()
        cache_key = (query.query_text.strip().lower(), query.top_k)
        cached = self._cache.get(cache_key)
        if cached is not None:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            self._metrics.record("hybrid_retrieve", latency_ms, cache_hit=True)
            return HybridRetrievalResult(
                query_text=cached.query_text,
                chunks=cached.chunks,
                graph_triples=cached.graph_triples,
                cache_hit=True,
                latency_ms=latency_ms,
            )

        raw_hits = self._index.search(query.query_text, top_k=query.top_k)
        triples = tuple(self._graph.query_facts(query.query_text))
        graph_bonus = query.graph_weight * min(1.0, len(triples) / 3.0)
        ranked = tuple(
            RankedChunk(
                doc_id=chunk.doc_id,
                chunk_index=chunk.chunk_index,
                text=chunk.text,
                score=round(raw_score * query.lexical_weight + graph_bonus, 6),
                source="hybrid" if triples else "lexical",
            )
            for chunk, raw_score in raw_hits
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        result = HybridRetrievalResult(
            query_text=query.query_text,
            chunks=ranked,
            graph_triples=triples,
            cache_hit=False,
            latency_ms=latency_ms,
        )
        self._cache.put(cache_key, result)
        self._metrics.record("hybrid_retrieve", latency_ms, cache_hit=False)
        return result


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (rank - lo)


def run_synthetic_load_test(
    engine: HybridRagEngine,
    queries: list[RetrievalQuery],
    iterations: int = 200,
    max_p95_ms: float = 25.0,
) -> LoadBenchmarkReport:
    """Execute synthetic hybrid retrieval load and verify p95 latency SLA."""
    if not queries:
        raise ValueError("queries must contain at least one RetrievalQuery.")
    if iterations < 1:
        raise ValueError("iterations must be >= 1.")

    samples_ms: list[float] = []
    cache_hits = 0
    suite_start = time.perf_counter()
    for idx in range(iterations):
        q = queries[idx % len(queries)]
        t0 = time.perf_counter()
        outcome = engine.retrieve(q)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        samples_ms.append(elapsed_ms)
        if outcome.cache_hit:
            cache_hits += 1

    total_ms = max((time.perf_counter() - suite_start) * 1000.0, 1e-6)
    ordered = sorted(samples_ms)
    p95 = _percentile(ordered, 95.0)
    if p95 > max_p95_ms:
        raise TimeoutError(f"Hybrid RAG p95 latency {p95:.3f}ms exceeded budget {max_p95_ms:.3f}ms.")

    return LoadBenchmarkReport(
        iterations=iterations,
        cache_hit_ratio=cache_hits / iterations,
        p50_ms=_percentile(ordered, 50.0),
        p95_ms=p95,
        p99_ms=_percentile(ordered, 99.0),
        throughput_qps=(iterations * 1000.0) / total_ms,
    )
