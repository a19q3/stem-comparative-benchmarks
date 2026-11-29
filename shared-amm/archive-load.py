"""Package an audited Move run and its resource samples for offline recounting."""

import argparse
import hashlib
import json
import lzma
from pathlib import Path


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def validator_resources(samples, clock_ticks):
    def identities(sample):
        return [(node["pid"], node["start_ticks"]) for node in sample["validators"]]

    first, last = samples[0], samples[-1]
    if any(identities(sample) != identities(first) for sample in samples):
        raise ValueError("validator process changed during measurement")

    def cpu_ticks(sample):
        return sum(node["user_ticks"] + node["system_ticks"] for node in sample["validators"])

    rss = [[node["rss_bytes"]["VmRSS"] for node in sample["validators"]] for sample in samples]
    return {
        "aggregate_validator_cpu_seconds": (cpu_ticks(last) - cpu_ticks(first)) / clock_ticks,
        "peak_sampled_validator_resident_bytes": max(map(sum, rss)),
        "peak_resident_bytes_by_validator": [max(values) for values in zip(*rss)],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("resources", type=Path)
    parser.add_argument("summary", type=Path)
    args = parser.parse_args()
    trial = args.trial
    report = json.loads((trial / "observation.json").read_bytes())
    resources = rows(args.resources)
    if resources[-1].get("result") != "success":
        raise ValueError("resource observer did not record a successful exit")
    start, end = report["start_wall_us"] * 1000, report["end_wall_us"] * 1000
    samples = [row for row in resources if row["kind"] == "sample" and len(row["validators"]) == 4 and
               start <= row["wall_time_ns"] <= end]
    if len(samples) < 2 or any(len(row.get("auxiliary_nodes", [])) != int(report["chain"] == "Sui") for row in samples):
        raise ValueError("resource trace does not cover all expected validator and read processes")
    first, last = samples[0], samples[-1]
    elapsed = (last["monotonic_time_ns"] - first["monotonic_time_ns"]) / 1e9
    cpu = (last["cpu_stat"]["usage_usec"] - first["cpu_stat"]["usage_usec"]) / 1e6
    report["resources"] = {"sampled_window_seconds": elapsed, "cgroup_cpu_seconds": cpu,
                           "mean_cgroup_cpu_cores": cpu / elapsed,
                           "cgroup_lifetime_memory_peak_at_last_offer_sample": last["memory_peak_bytes"],
                           **validator_resources(samples, resources[0]["clock_ticks_per_second"])}
    trace = {
        "setup": json.loads((trial / "setup.json").read_bytes()),
        "driver": json.loads((trial / "driver.json").read_bytes()),
        "visibility": rows(trial / "visibility.jsonl"), "ledger": rows(trial / "ledger.jsonl"),
        "reserves": report["replayed_reserves"], "resources": resources,
    }
    data = json.dumps(trace, separators=(",", ":")).encode()
    report["raw_trace_sha256"] = hashlib.sha256(data).hexdigest()
    with args.summary.with_name(args.summary.stem + "-trace.json.xz").open("xb") as output:
        output.write(lzma.compress(data, preset=2))
    with args.summary.open("x") as output:
        output.write(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
