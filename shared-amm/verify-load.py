"""Recount the published AMM traces without a validator or database."""

import argparse
import hashlib
import json
import lzma
from pathlib import Path

from amm_load import audit, replay, stem_not_offered, stem_reserves


def verify_stem(summary, trace):
    expected = summary["summary"]
    arrivals = {row["id"]: row for row in trace["deliveries"]}
    assert len(arrivals) == expected["planned"]
    in_window = {tx for block in trace["blocks"] if block["seen_us"] <= summary["offer_seconds"] * 10**6
                 for tx in block["ids"] if tx in arrivals}
    drained = {tx for block in trace["blocks"] for tx in block["ids"] if tx in arrivals}
    assert len(in_window) == expected["visible_during_offer"]
    assert len(drained) == expected["visible"] == trace["lineage_audit"]["applied"]
    offered = {tx for tx, row in arrivals.items() if row["offered_us"] is not None}
    assert drained <= offered
    in_offer = sum(0 <= arrivals[tx]["offered_us"] <= summary["offer_seconds"] * 10**6 for tx in offered)
    acknowledged = sum(row["acknowledged_us"] is not None for row in arrivals.values())
    assert in_offer == expected["offered_during_window"]
    if "driver_not_offered" in summary:
        assert stem_not_offered(arrivals.values()) == summary["driver_not_offered"]
    assert acknowledged == expected["admitted"]
    assert summary["background_live_cells"] == trace["funding"]["outputs"]
    reserves = stem_reserves(trace["lineage_audit"]["heads"], summary["positions"])
    assert summary["replayed_reserves"] == reserves
    # Every applied command has the same trade size and direction. The archive
    # does not need a command-to-position mapping to check the reserve curve.
    config = {"positions": summary["positions"], "amount": 10, "minimum": 1}
    swaps = ({"outcome": "applied", "slot": ordinal % summary["positions"]}
             for ordinal in range(len(drained)))
    assert replay(config, swaps)["pool"] == reserves["pool"]
    pool, positions = reserves["pool"], reserves["positions"]
    assert pool[0] + sum(x for x, _ in positions) == 1_000_000 + 40_000 * summary["positions"]
    assert pool[1] + sum(y for _, y in positions) == 1_000_000
    return len(drained)


def verify_move(summary, trace):
    ledger = trace["ledger"]
    config = {"rate": summary["configured_rate"], "seconds": summary["offer_seconds"],
              "positions": summary["positions"], "amount": 10, "minimum": 1}

    def scan(cohort, _, final):
        commits = {row["digest"]: row for row in ledger}
        assert len(commits) == len(ledger) and commits.keys() <= cohort.keys()
        assert all(row["watermark"] <= final and row["slot"] == cohort[row["digest"]]["slot"] for row in ledger)
        return commits

    samples = trace["visibility"]
    derived = audit(summary["chain"], config, trace["driver"], samples, min(samples[0]["replicas"]),
                    trace["reserves"], scan)
    if "common_visibility_latency_bounds_us" not in summary:
        # Before the interval was reported, the archive stored the first
        # common sample time alone.
        del derived["common_visibility_latency_bounds_us"]
    assert all(summary[key] == value for key, value in derived.items())
    return len(ledger)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summaries", nargs="+", type=Path)
    for path in parser.parse_args().summaries:
        data = lzma.decompress(path.with_name(path.stem + "-trace.json.xz").read_bytes())
        summary = json.loads(path.read_bytes())
        assert hashlib.sha256(data).hexdigest() == summary["raw_trace_sha256"]
        verifier = verify_stem if summary["chain"] == "Stem" else verify_move
        count = verifier(summary, json.loads(data))
        print(f"{summary['chain']} {summary['configured_rate']}/s: verified {count} common executions")


if __name__ == "__main__":
    main()
