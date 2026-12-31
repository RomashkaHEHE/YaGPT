"""Offline checks for YaGPT seed data. No production DB, network or model calls."""
import argparse
from collections import Counter
import datetime
import json
from pathlib import Path
import re
import sqlite3
import sys

HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate(cards, cases):
    ids = {card["id"] for card in cards}
    require(len(ids) == len(cards) > 0, "missing or duplicate card")
    for card in cards:
        key = card["id"]
        require(re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+", key), key)
        for field in ("title", "summary", "body"):
            require(isinstance(card[field], str) and card[field].strip(), f"{key}.{field}")
        for field in ("aliases", "sources", "related"):
            values = card[field]
            require(isinstance(values, list) and values and
                    all(isinstance(s, str) and s.strip() for s in values) and
                    len(set(values)) == len(values), f"{key}.{field}")
        require(set(card["related"]) <= ids - {key}, f"dangling link or self link: {key}")
        require(card["status"] in ("experimental", "verified"), key)
        datetime.date.fromisoformat(card["verified_at"])
    unique, covered = set(), set()
    for case in cases:
        query, targets = case["query"], case["expected"]
        norm = " ".join(query.casefold().split())
        require(norm and norm not in unique, f"invalid or duplicate query: {query}")
        unique.add(norm)
        require(case["split"] in ("dev", "holdout"), query)
        require(isinstance(targets, list) and set(targets) <= ids, query)
        if case["split"] == "dev":
            covered.update(targets)
    require(covered == ids, f"missing dev queries for {sorted(ids - covered)}")
    for split in ("dev", "holdout"):
        require({bool(c["expected"]) for c in cases if c["split"] == split} == {True, False},
                f"{split} needs positive and negative queries")


def baseline(cards, cases):
    # A deliberately simple lexical baseline. Only cards enter the index.
    with sqlite3.connect(":memory:") as db:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("CREATE VIRTUAL TABLE docs USING fts5(id UNINDEXED,title,aliases,summary,body)")
        db.executemany("INSERT INTO docs VALUES(?,?,?,?,?)", [
            (c["id"], c["title"], " ".join(c["aliases"]), c["summary"], c["body"]) for c in cards
        ])
        result = {}
        for case in cases:
            query = case["query"]
            tokens = dict.fromkeys(re.findall(r"[^\W_]{3,}", query.casefold()))
            match = " OR ".join('"' + word + '"' for word in tokens)
            result[query] = [row[0] for row in db.execute(
                "SELECT id FROM docs WHERE docs MATCH ? "
                "ORDER BY bm25(docs,0,3,2,2,1), id LIMIT 10", (match,)
            )] if match else []
        return result


def score(cases, predictions, show=False):
    """One or more acceptable alternatives per positive query, counted once."""
    ranks = []
    negatives = fp = 0
    for case in cases:
        q, expected = case["query"], case["expected"]
        hits = predictions[q]
        require(isinstance(hits, list) and all(isinstance(i, str) and i for i in hits)
                and len(set(hits)) == len(hits), f"expected distinct ranked ids: {q}")
        if expected:
            rank = next((i for i, key in enumerate(hits[:10], 1) if key in expected), 0)
            ranks.append(rank)
            failed = not rank or rank > 3
        else:
            negatives += 1
            fp += bool(hits)
            failed = bool(hits)
        if show and failed:
            print(json.dumps(dict(query=q, expected=expected, retrieved=hits[:3]), ensure_ascii=False))
    return dict(positive=len(ranks), negative=negatives,
                **{f"hit@{k}": sum(0 < r <= k for r in ranks) / len(ranks) for k in (1, 3, 10)},
                **{"mrr@10": sum(1/r for r in ranks if r) / len(ranks),
                   "false_injections": fp, "false_injection_rate": fp/negatives})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "holdout"), default="dev")
    parser.add_argument("--errors", action="store_true", help="show misses at 3 and false positives")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--baseline", action="store_true", help="in-memory FTS5 lexical baseline")
    source.add_argument("--stdin", action="store_true", help="read a UTF-8 JSON object {query: [id,...]} on stdin")
    args = parser.parse_args()
    cards, cases = read("cards.json"), read("cases.json")
    validate(cards, cases)
    print(len(cards), "cards", dict(Counter(c["split"] for c in cases)), "valid")
    if args.baseline or args.stdin:
        selected = [c for c in cases if c["split"] == args.split]
        results = json.load(sys.stdin.buffer) if args.stdin else baseline(cards, selected)
        print(json.dumps(score(selected, results, args.errors), indent=2))


if __name__ == "__main__":
    main()
