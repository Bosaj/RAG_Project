"""Typed domain schemas, DTOs, and service interfaces for Hybrid RAG."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Protocol


def _non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")
    return value.strip()


def _finite(value: float, field_name: str, minimum: float | None = None, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be numeric.")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{field_name} must be finite.")
    if minimum is not None and num < minimum:
        raise ValueError(f"{field_name} must be >= {minimum}.")
    if maximum is not None and num > maximum:
        raise ValueError(f"{field_name} must be <= {maximum}.")
    return num


@dataclass(frozen=True)
class ChunkSpec:
    """Validated window parameters for document segmentation."""

    chunk_size: int = 80
    chunk_overlap: int = 16

    def __post_init__(self) -> None:
        if self.chunk_size < 1:
            raise ValueError("chunk_size must be >= 1.")
        if self.chunk_overlap < 0:
            raise ValueError("chunk_overlap must be >= 0.")
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap must be strictly less than chunk_size.")


@dataclass(frozen=True)
class DocumentChunk:
    """Immutable indexed text segment with source provenance."""

    doc_id: str
    chunk_index: int
    text: str
    metadata: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "doc_id", _non_empty(self.doc_id, "doc_id"))
        object.__setattr__(self, "text", _non_empty(self.text, "text"))
        if self.chunk_index < 0:
            raise ValueError("chunk_index must be >= 0.")


@dataclass(frozen=True)
class RetrievalQuery:
    """Validated hybrid retrieval query request DTO."""

    query_text: str
    top_k: int = 5
    lexical_weight: float = 0.65
    graph_weight: float = 0.35

    def __post_init__(self) -> None:
        object.__setattr__(self, "query_text", _non_empty(self.query_text, "query_text"))
        if self.top_k < 1 or self.top_k > 100:
            raise ValueError("top_k must be between 1 and 100.")
        lw = _finite(self.lexical_weight, "lexical_weight", minimum=0.0, maximum=1.0)
        gw = _finite(self.graph_weight, "graph_weight", minimum=0.0, maximum=1.0)
        if lw + gw <= 0.0:
            raise ValueError("Sum of lexical_weight and graph_weight must be > 0.")


@dataclass(frozen=True)
class RankedChunk:
    """Scored candidate returned from hybrid fusion ranking."""

    doc_id: str
    chunk_index: int
    text: str
    score: float
    source: str

    def __post_init__(self) -> None:
        _finite(self.score, "score", minimum=0.0)


@dataclass(frozen=True)
class HybridRetrievalResult:
    """Structured hybrid RAG retrieval payload."""

    query_text: str
    chunks: tuple[RankedChunk, ...]
    graph_triples: tuple[str, ...]
    cache_hit: bool
    latency_ms: float


@dataclass(frozen=True)
class LoadBenchmarkReport:
    """Latency percentile report from synthetic load verification."""

    iterations: int
    cache_hit_ratio: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    throughput_qps: float


class TextChunker(Protocol):
    """Protocol for deterministic document chunking."""

    def chunk(self, doc_id: str, text: str, spec: ChunkSpec) -> list[DocumentChunk]:
        ...


class LexicalIndex(Protocol):
    """Protocol for sparse lexical retrieval indices."""

    def add_chunks(self, chunks: list[DocumentChunk]) -> int:
        ...

    def search(self, query_text: str, top_k: int) -> list[tuple[DocumentChunk, float]]:
        ...


class GraphFactProvider(Protocol):
    """Protocol for optional knowledge-graph triple lookup."""

    def query_facts(self, query_text: str) -> list[str]:
        ...


class MetricsRecorder(Protocol):
    """Protocol for decoupled telemetry emission."""

    def record(self, operation: str, latency_ms: float, cache_hit: bool) -> None:
        ...
