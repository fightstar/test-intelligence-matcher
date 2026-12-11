"""Candidate retrieval: BM25 over all matcher-eligible tests, strict TOP-K per requirement."""

from __future__ import annotations

from dataclasses import dataclass

from .bm25 import BM25Index, tokenize
from .inventory import Requirement, TestCase

# Diagnostics only: a test ranked below the cut-off whose score is at least this share of the score at
# rank K is reported as "near the cut-off". It changes neither the candidates nor any verdict.
NEAR_CUTOFF_RATIO = 0.95


@dataclass(frozen=True)
class Candidate:
    label: str
    rank: int
    score: float
    test: TestCase


class Retriever:
    def __init__(self, tests: tuple[TestCase, ...], *, k1: float, b: float, top_k: int):
        self.tests = {t.stable_id: t for t in tests if t.matcher_eligible}
        self.index = BM25Index([(t.stable_id, t.document_text()) for t in self.tests.values()], k1=k1, b=b)
        self.top_k = top_k

    def cutoff_diagnostics(self, requirement: Requirement) -> dict:
        """How close the strict top-K cut-off is to the tests it leaves out, and which query terms occur in
        no test at all (vocabulary the inventory does not use). Read-only: no effect on retrieval."""
        query = requirement.query_text()
        ranked = sorted(zip(self.index.ids, self.index.scores(query)), key=lambda item: (-item[1], item[0]))
        kept = ranked[:self.top_k]
        at_cutoff = kept[-1][1] if kept else 0.0
        beyond = ranked[self.top_k:]
        near = [s for _, s in beyond if s > 0 and at_cutoff > 0 and s >= NEAR_CUTOFF_RATIO * at_cutoff]
        terms = sorted(set(tokenize(query)))
        return {
            "topK": self.top_k,
            "eligibleTests": len(ranked),
            "scoreAtCutoff": round(at_cutoff, 6),
            "nextScore": round(beyond[0][1], 6) if beyond else None,
            "nearCutoffRatio": NEAR_CUTOFF_RATIO,
            "nearCutoff": len(near),
            "unmatchedQueryTerms": [t for t in terms if not self.index.doc_freq.get(t)],
        }

    def candidates(self, requirement: Requirement) -> list[Candidate]:
        ranked = self.index.top_k(requirement.query_text(), self.top_k)
        return [
            Candidate(label=f"C{rank:02d}", rank=rank, score=round(score, 6), test=self.tests[test_id])
            for rank, (test_id, score) in enumerate(ranked, start=1)
        ]
