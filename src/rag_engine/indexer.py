"""Deterministic sliding-window chunker and BM25 inverted-index retriever."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

from src.rag_engine.contracts import ChunkSpec, DocumentChunk

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokenizer optimized for technical corpora."""
    return _TOKEN_RE.findall(text.lower())


class SlidingWindowChunker:
    """Token-window chunker preserving context continuity via controlled overlap."""

    def chunk(self, doc_id: str, text: str, spec: ChunkSpec | None = None) -> list[DocumentChunk]:
        cfg = spec or ChunkSpec()
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Input text must be a non-empty string.")
        words = text.split()
        step = cfg.chunk_size - cfg.chunk_overlap
        chunks: list[DocumentChunk] = []
        index = 0
        for start in range(0, len(words), step):
            segment = " ".join(words[start : start + cfg.chunk_size]).strip()
            if segment:
                chunks.append(DocumentChunk(doc_id=doc_id, chunk_index=index, text=segment))
                index += 1
            if start + cfg.chunk_size >= len(words):
                break
        return chunks


class BM25InvertedIndex:
    """Fast pure-Python Okapi BM25 inverted index with cached document frequencies."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        if k1 <= 0:
            raise ValueError("k1 must be > 0.")
        if b < 0 or b > 1:
            raise ValueError("b must be in [0, 1].")
        self._k1 = k1
        self._b = b
        self._chunks: list[DocumentChunk] = []
        self._doc_lengths: list[int] = []
        self._term_freqs: list[Counter[str]] = []
        self._postings: dict[str, list[int]] = defaultdict(list)
        self._total_tokens = 0

    @property
    def size(self) -> int:
        return len(self._chunks)

    def add_chunks(self, chunks: list[DocumentChunk]) -> int:
        added = 0
        for chunk in chunks:
            tokens = tokenize(chunk.text)
            if not tokens:
                continue
            doc_idx = len(self._chunks)
            tf = Counter(tokens)
            self._chunks.append(chunk)
            self._doc_lengths.append(len(tokens))
            self._term_freqs.append(tf)
            self._total_tokens += len(tokens)
            for term in tf:
                self._postings[term].append(doc_idx)
            added += 1
        return added

    def search(self, query_text: str, top_k: int) -> list[tuple[DocumentChunk, float]]:
        if top_k < 1:
            raise ValueError("top_k must be >= 1.")
        num_docs = len(self._chunks)
        if num_docs == 0:
            return []

        q_terms = tokenize(query_text)
        if not q_terms:
            return []

        avg_dl = self._total_tokens / num_docs
        scores: dict[int, float] = defaultdict(float)
        for term in set(q_terms):
            posting_list = self._postings.get(term)
            if not posting_list:
                continue
            df = len(posting_list)
            idf = math.log(1.0 + (num_docs - df + 0.5) / (df + 0.5))
            for doc_idx in posting_list:
                tf = self._term_freqs[doc_idx][term]
                dl = self._doc_lengths[doc_idx]
                denom = tf + self._k1 * (1.0 - self._b + self._b * (dl / avg_dl))
                scores[doc_idx] += idf * ((tf * (self._k1 + 1.0)) / denom)

        ranked_ids = sorted(scores.keys(), key=lambda i: (-scores[i], i))[:top_k]
        return [(self._chunks[i], float(scores[i])) for i in ranked_ids]
