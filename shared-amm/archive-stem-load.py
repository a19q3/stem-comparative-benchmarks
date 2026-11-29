"""Extract the matched AMM cohort and resource samples from a Stem load archive."""

import argparse
import hashlib
import json
import lzma
import os
from pathlib import Path

from amm_load import stem_not_offered, stem_reserves


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("summary", type=Path)
    args = parser.parse_args()
    with lzma.open(args.archive, "rt") as source:
        archive = json.load(source)
    report = archive["report.json"]
    audit = archive["lineage-audit.json"]
    funding = archive["payment-funding.json"]
    load = report["load"]
    if (archive["exit"] or report["mode"] != "hotspot_amm" or load["replicas"] != 4 or
            audit["market_active"] != 1 or report["observation_errors"]):
        raise ValueError("expected a successful four-validator single-pool load archive")
    # The fixture registers the measured pool and a spare position beside
    # the funded trading positions. The pacing sender count is independent.
    positions = audit["registered_heads"] - 2
    trace = {field: report[field] for field in (
        "blocks", "deliveries", "driver_clock", "agreed_height", "header", "finality",
        "network", "load", "limits", "observation_errors",
    )}
    trace["samples"] = [{"at_us": row["at_us"], "validators": row["resources"]} for row in report["samples"]]
    trace.update(lineage_audit=audit, funding=funding, history_proof=archive["history-index-proof.json"])
    data = json.dumps(trace, separators=(",", ":")).encode()
    arrivals = {row["id"]: row for row in report["deliveries"]}
    minutes = []
    for elapsed in range(60, load["seconds"] + 1, 60):
        cut = elapsed * 10**6
        sent = sum(row["offered_us"] is not None and 0 <= row["offered_us"] <= cut for row in arrivals.values())
        common = {tx for block in report["blocks"] if block["seen_us"] <= cut
                  for tx in block["ids"] if tx in arrivals}
        minutes.append({"elapsed_seconds": elapsed, "dispatched": sent, "common_lower": {"applied": len(common)},
                        "pending_upper": sent - len(common)})
    offer_samples = [row for row in trace["samples"] if row["at_us"] <= load["seconds"] * 10**6]
    first, last = offer_samples[0], offer_samples[-1]
    ticks = sum(row["cpu_ticks"] for row in last["validators"]) - sum(row["cpu_ticks"] for row in first["validators"])
    rss = [[node["resident_kib"] for node in row["validators"]] for row in offer_samples]
    summary = {
        "chain": "Stem", "positions": positions, "background_live_cells": funding["outputs"],
        "configured_rate": load["rate"], "offer_seconds": load["seconds"], "summary": report["summary"],
        "driver_not_offered": stem_not_offered(arrivals.values()),
        "minute_boundaries": minutes, "audit": {key: value for key, value in audit.items() if key not in ("heads", "clob")},
        "measurements": {
            "validator_sample_seconds": (last["at_us"] - first["at_us"]) / 10**6,
            "aggregate_validator_cpu_seconds": ticks / os.sysconf("SC_CLK_TCK"),
            "peak_sampled_validator_resident_kib": max(map(sum, rss)),
            "peak_resident_kib_by_validator": [max(values) for values in zip(*rss)],
        },
        "identity": {name: archive[name] for name in (
            "binary_sha256", "harness_sha256", "genesis.json_sha256", "workload.bin_sha256",
        )},
        "raw_trace_sha256": hashlib.sha256(data).hexdigest(),
        "replayed_reserves": stem_reserves(audit["heads"], positions),
    }
    with args.summary.with_name(args.summary.stem + "-trace.json.xz").open("xb") as output:
        output.write(lzma.compress(data, preset=2))
    with args.summary.open("x") as output:
        output.write(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
