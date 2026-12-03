"""Per-patient note index (Layer E) with BM25 keyword retrieval.

Notes are split into sentence-level spans that keep character offsets, so a
citation can point at the exact words in the source DocumentReference.
Production: add pgvector embeddings and fuse the two rankings (hybrid search).
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

TOKEN = re.compile(r"[a-z0-9]+")
STOP = set("the a an of and or to in on for with is was are be been by at as it this that from his her she he".split())


def tokens(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP]


@dataclass
class Span:
    span_id: str
    doc_ref: str
    text: str
    start: int
    end: int
    date: str | None


class NoteIndex:
    def __init__(self) -> None:
        self.spans: list[Span] = []
        self._tf: list[Counter] = []
        self._df: Counter = Counter()

    def add_document(self, doc_ref: str, text: str, date: str | None) -> list[Span]:
        added = []
        for i, m in enumerate(re.finditer(r"[^.\n]+[.\n]?", text)):
            chunk = m.group().strip()
            if len(chunk) < 3:
                continue
            span = Span(f"{doc_ref}~s{i}", doc_ref, chunk, m.start(), m.end(), date)
            tf = Counter(tokens(chunk))
            self.spans.append(span)
            self._tf.append(tf)
            self._df.update(tf.keys())
            added.append(span)
        return added

    def search(self, query: str, k: int = 5) -> list[tuple[Span, float]]:
        q = tokens(query)
        n = len(self.spans) or 1
        avg = sum(sum(t.values()) for t in self._tf) / n if self._tf else 1
        scored = []
        for span, tf in zip(self.spans, self._tf):
            length = sum(tf.values()) or 1
            s = 0.0
            for term in q:
                if term not in tf:
                    continue
                idf = math.log(1 + (n - self._df[term] + 0.5) / (self._df[term] + 0.5))
                s += idf * tf[term] * 2.2 / (tf[term] + 1.2 * (0.25 + 0.75 * length / avg))
            if s > 0:
                scored.append((span, s))
        return sorted(scored, key=lambda x: -x[1])[:k]
