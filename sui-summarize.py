#!/usr/bin/env python3
"""Archive a completed Sui trial and summarize its sampled driver interval."""

import argparse
import hashlib
import json
import lzma
from pathlib import Path


def rows(data):
    return [json.loads(line) for line in data.splitlines()]


def latency_percentiles(path):
    for line in path.read_text().splitlines():
        columns = [column.strip() for column in line.strip().strip("|").split("|")]
        if len(columns) == 10 and columns[0].isdigit():
            return {"driver_p50_ms": int(columns[6]), "driver_p99_ms": int(columns[7])}
    raise ValueError("official Sui benchmark report does not contain a workload row")


def summarize(observation, visibility, resources, percentiles):
    stats = observation["driver_statistics"]
    duration = stats["duration"]["secs"] + stats["duration"]["nanos"] / 1e9
    driver = [row for row in visibility if "in_flight_attempts" in (row.get("driver_counters") or {})]
    if not resources or resources[-1].get("kind") != "terminal" or resources[-1].get("result") != "success":
        raise ValueError("resource trace has no successful service exit")
    if len(driver) < 2:
        raise ValueError("visibility trace did not capture a driver interval")

    start = driver[0]["wall_time_ns"]
    end = driver[-1]["wall_time_ns"]
    active = [row for row in resources if row["kind"] == "sample" and len(row["validators"]) == 4
              and len(row["auxiliary_nodes"]) == 1 and start <= row["wall_time_ns"] <= end]
    if len(active) < 2:
        raise ValueError("resource trace did not capture four validators and the read fullnode during the driver interval")
    first, last = active[0], active[-1]
    coverage = (last["monotonic_time_ns"] - first["monotonic_time_ns"]) / 1e9
    cpu_seconds = (last["cpu_stat"]["usage_usec"] - first["cpu_stat"]["usage_usec"]) / 1e6
    io_start, io_end = first["device_io_stat"], last["device_io_stat"]
    device_deltas = None if io_start is None or io_end is None else {
        device: {field: counters[field] - io_start.get(device, {}).get(field, 0) for field in ("rbytes", "wbytes")}
        for device, counters in io_end.items()
    }
    series = [row["driver_counters"] for row in driver]
    checkpoints = [row["last_executed_checkpoint"] for row in observation["validator_metrics_after_drain"]]
    return {
        "seeded_objects": observation["seeded_objects"],
        "fixture_genesis_sha256": observation["fixture_genesis_sha256"],
        "target_qps": observation["target_qps"], "driver_seconds": duration,
        "in_flight_ratio": observation["in_flight_ratio"], "transfer_accounts": observation["transfer_accounts"],
        "driver_success_txns": stats["num_success_txes"], "driver_success_commands": stats["num_success_cmds"],
        "driver_errors": stats["num_error_txes"], "official_report_success_per_second": stats["num_success_txes"] / duration,
        **percentiles,
        "driver_in_flight_peak_observed": max(counters["in_flight_attempts"] for counters in series),
        "prometheus_samples": len(series),
        "prometheus_near_minute_boundaries": [
            min(series, key=lambda counters: abs(counters["benchmark_elapsed_seconds"] - second))
            for second in range(60, observation["configured_driver_seconds"], 60)
        ],
        "last_prometheus_sample": series[-1],
        "executed_checkpoints_after_drain": checkpoints,
        "resource_interval_covers_observed_driver_only": True,
        "resource_interval_seconds": coverage, "cgroup_cpu_seconds": cpu_seconds,
        "cgroup_mean_cpu_cores": cpu_seconds / coverage,
        "cgroup_lifetime_memory_peak_at_last_active_sample": last["memory_peak_bytes"],
        "validator_rss_high_water_bytes": [row["rss_bytes"]["VmHWM"] for row in last["validators"]],
        "read_fullnode_rss_high_water_bytes": last["auxiliary_nodes"][0]["rss_bytes"]["VmHWM"],
        "cgroup_device_deltas": device_deltas,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("resources", type=Path)
    parser.add_argument("output_prefix", type=Path)
    args = parser.parse_args()
    observation_path = args.trial / "payment-trial.json"
    if not observation_path.is_file():
        observation_path = args.trial / "shared-counter-trial.json"
    observation = observation_path.read_bytes()
    visibility = (args.trial / "visibility.jsonl").read_bytes()
    resources = args.resources.read_bytes()
    summary = summarize(json.loads(observation), rows(visibility), rows(resources),
                        latency_percentiles(args.trial / "stress.log"))
    raw = {"observation.json": observation, "visibility.jsonl": visibility, "resources.jsonl": resources}
    audit = args.trial / "checkpoint-audit.json"
    if audit.is_file():
        raw[audit.name] = audit.read_bytes()
        raw["checkpoints.jsonl"] = (args.trial / "checkpoints.jsonl").read_bytes()
        summary["checkpoint_audit"] = json.loads(raw[audit.name])
    summary["raw_sha256"] = {}
    for label, data in raw.items():
        summary["raw_sha256"][label] = hashlib.sha256(data).hexdigest()
        Path(f"{args.output_prefix}-{label}.xz").write_bytes(lzma.compress(data, preset=1))
    Path(f"{args.output_prefix}.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
