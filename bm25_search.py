#!/usr/bin/env python3
"""
BM25 Fuzzy Error-Symptom Search & Related Record Recommender (pure Python stdlib).
"""

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

ASCII_TOKEN_RE = re.compile(r"[a-z0-9_./:-]+")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")


def tokenize(text: str) -> list[str]:
    """Tokenize mixed Chinese/English error messages, file paths, and error codes."""
    if not text:
        return []
    lowered = str(text).lower()
    tokens: list[str] = []

    for m in ASCII_TOKEN_RE.finditer(lowered):
        tok = m.group(0).strip("._:/-")
        if not tok:
            continue
        tokens.append(tok)
        parts = [p for p in re.split(r"[_./:-]+", tok) if p]
        if len(parts) > 1:
            tokens.extend(parts)

    for m in CJK_RUN_RE.finditer(lowered):
        run = m.group(0)
        for ch in run:
            tokens.append(ch)
        for i in range(len(run) - 1):
            tokens.append(run[i : i + 2])

    return tokens


def _record_text(rec: dict) -> str:
    title = str(rec.get("title") or "")
    tags = " ".join(str(x) for x in (rec.get("tags") or []))
    aliases = " ".join(str(x) for x in (rec.get("aliases") or []))
    parts = [
        str(rec.get("id") or ""),
        title,
        title,
        str(rec.get("trigger_conditions") or rec.get("trigger") or ""),
        str(rec.get("solutions") or rec.get("action") or ""),
        str(rec.get("tech") or ""),
        str(rec.get("category") or ""),
        tags,
        aliases,
    ]
    return " ".join(parts)


class BM25Index:
    """Okapi BM25 index over knowledge-tree records."""

    def __init__(self, records: list[dict], k1: float = 1.5, b: float = 0.75):
        self.records = list(records)
        self.k1 = k1
        self.b = b
        self.n_docs = len(self.records)
        self.doc_tfs: list[Counter] = []
        self.doc_lens: list[int] = []
        self.df: Counter = Counter()
        self.by_id: dict[str, dict] = {}

        total_len = 0
        for rec in self.records:
            rid = str(rec.get("id") or "")
            if rid:
                self.by_id[rid] = rec
                self.by_id[rid.lower()] = rec
            toks = tokenize(_record_text(rec))
            tf = Counter(toks)
            self.doc_tfs.append(tf)
            dlen = len(toks)
            self.doc_lens.append(dlen)
            total_len += dlen
            for term in tf.keys():
                self.df[term] += 1

        self.avgdl = (total_len / self.n_docs) if self.n_docs > 0 else 0.0

    def _idf(self, term: str) -> float:
        df = self.df.get(term, 0)
        return math.log((self.n_docs - df + 0.5) / (df + 0.5) + 1.0)

    def score_all(self, query: str) -> list[tuple[float, dict]]:
        q_tokens = tokenize(query)
        if not q_tokens or self.n_docs == 0:
            return []

        q_counts = Counter(q_tokens)
        scored: list[tuple[float, dict]] = []
        avgdl = self.avgdl or 1.0

        for idx, rec in enumerate(self.records):
            tf = self.doc_tfs[idx]
            dlen = self.doc_lens[idx]
            score = 0.0
            for term, qf in q_counts.items():
                f = tf.get(term, 0)
                if f == 0:
                    continue
                idf = self._idf(term)
                denom = f + self.k1 * (1.0 - self.b + self.b * (dlen / avgdl))
                score += idf * ((f * (self.k1 + 1.0)) / denom) * (1.0 + 0.1 * (qf - 1))
            if score > 0.0:
                scored.append((score, rec))

        scored.sort(key=lambda item: (-item[0], str(item[1].get("id") or "")))
        return scored

    def search(self, query: str, top_k: int = 5) -> list[dict]:
        results = []
        for score, rec in self.score_all(query)[: max(0, top_k)]:
            results.append(
                {
                    "id": rec.get("id"),
                    "title": rec.get("title"),
                    "score": round(score, 4),
                    "tech": rec.get("tech"),
                    "category": rec.get("category"),
                    "trigger_conditions": rec.get("trigger_conditions") or rec.get("trigger"),
                    "solutions": rec.get("solutions") or rec.get("action"),
                }
            )
        return results

    def recommend_related(self, record_id: str, top_k: int = 3) -> list[dict]:
        rec = self.by_id.get(record_id) or self.by_id.get(str(record_id).lower())
        if not rec:
            raise KeyError(f"Record not found: {record_id}")
        target_id = str(rec.get("id") or "")
        query_text = " ".join(
            [
                str(rec.get("title") or ""),
                str(rec.get("trigger_conditions") or rec.get("trigger") or ""),
                " ".join(str(x) for x in (rec.get("tags") or [])),
                str(rec.get("tech") or ""),
            ]
        )
        related = []
        for score, cand in self.score_all(query_text):
            if str(cand.get("id") or "") == target_id:
                continue
            related.append(
                {
                    "id": cand.get("id"),
                    "title": cand.get("title"),
                    "score": round(score, 4),
                    "tech": cand.get("tech"),
                    "category": cand.get("category"),
                }
            )
            if len(related) >= max(0, top_k):
                break
        return related


def load_records(records_dir: Path | None = None) -> list[dict]:
    base = records_dir or (Path(__file__).resolve().parent / "database" / "records")
    records: list[dict] = []
    for path in sorted(base.glob("*.json")):
        with path.open("r", encoding="utf-8") as fh:
            records.append(json.load(fh))
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BM25 fuzzy search over ai-knowledge-tree records")
    parser.add_argument("query", nargs="?", default="", help="Search query (Chinese/English/error code)")
    parser.add_argument("--related", help="Recommend related records for a given record ID")
    parser.add_argument("--top-k", type=int, default=5, help="Max results to return")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args(argv)

    records = load_records()
    index = BM25Index(records)

    if args.related:
        hits = index.recommend_related(args.related, top_k=args.top_k)
        payload = {"mode": "related", "record_id": args.related, "results": hits}
    else:
        if not args.query.strip():
            parser.error("query is required unless --related is specified")
        hits = index.search(args.query, top_k=args.top_k)
        payload = {"mode": "search", "query": args.query, "results": hits}

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for i, h in enumerate(hits, 1):
            print(f"{i}. [{h['id']}] {h['title']} (score={h['score']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
