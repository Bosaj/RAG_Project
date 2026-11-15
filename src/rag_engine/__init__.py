"""Clean-architecture Hybrid RAG core modules with DI and latency telemetry."""

from src.rag_engine.contracts import (
    ChunkSpec,
    DocumentChunk,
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
from src.rag_engine.pipeline import (
    HybridRagEngine,
    InMemoryMetricsRecorder,
    QueryCache,
    ServiceContainer,
    run_synthetic_load_test,
)

__all__ = [
    "BM25InvertedIndex",
    "ChunkSpec",
    "DocumentChunk",
    "GraphFactProvider",
    "HybridRagEngine",
    "HybridRetrievalResult",
    "InMemoryMetricsRecorder",
    "LexicalIndex",
    "LoadBenchmarkReport",
    "MetricsRecorder",
    "QueryCache",
    "RankedChunk",
    "RetrievalQuery",
    "ServiceContainer",
    "SlidingWindowChunker",
    "TextChunker",
    "run_synthetic_load_test",
]
