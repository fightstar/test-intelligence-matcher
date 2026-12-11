"""Okapi BM25 ranking with deterministic tokenization and tie-breaking."""

from __future__ import annotations

import math
import re
from collections import Counter

TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def tokenize(text: str) -> list[str]:
    """Unicode word tokens, case-folded. No stemming and no camelCase splitting."""
    return [token.casefold() for token in TOKEN_RE.findall(text)]


class BM25Index:
    def __init__(self, documents: list[tuple[str, str]], *, k1: float = 1.5, b: float = 0.75):
        """documents: (document id, text) pairs. IDs must be unique."""
        ids = [doc_id for doc_id, _ in documents]
        if len(set(ids)) != len(ids):
            raise ValueError("document ids must be unique")
        self.k1 = k1
        self.b = b
        self.ids = ids
        self.term_freqs = [Counter(tokenize(text)) for _, text in documents]
        self.lengths = [sum(tf.values()) for tf in self.term_freqs]
        self.n = len(documents)
        self.avgdl = (sum(self.lengths) / self.n) if self.n else 0.0
        df: Counter = Counter()
        for tf in self.term_freqs:
            df.update(tf.keys())
        self.doc_freq = df

    def idf(self, term: str) -> float:
        """Non-negative BM25 idf: ln(1 + (N - df + 0.5) / (df + 0.5))."""
        df = self.doc_freq.get(term, 0)
        return math.log(1.0 + (self.n - df + 0.5) / (df + 0.5))

    def scores(self, query: str) -> list[float]:
        terms = sorted(set(tokenize(query)))
        result = []
        for tf, length in zip(self.term_freqs, self.lengths):
            score = 0.0
            norm = self.k1 * (1.0 - self.b + self.b * (length / self.avgdl if self.avgdl else 0.0))
            for term in terms:
                f = tf.get(term, 0)
                if f:
                    score += self.idf(term) * (f * (self.k1 + 1.0)) / (f + norm)
            result.append(score)
        return result

    def top_k(self, query: str, k: int) -> list[tuple[str, float]]:
        """Strict top-k: highest score first, ties by document id; zero scores are included."""
        ranked = sorted(zip(self.ids, self.scores(query)), key=lambda item: (-item[1], item[0]))
        return ranked[:k]
