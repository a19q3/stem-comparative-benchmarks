"""Collect a fixed-window signed AMM workload and reconcile its common ledger."""

from bisect import bisect_left
from collections import Counter
import json
import subprocess
import time

def measure(args, config, driver_path, funded, sample_replicas):
    from sui_seed import DRIVER_CPUS, ready, stop

    settings = args.work / "driver-config.json"
    with settings.open("x") as output:
        json.dump(config, output)
    command = ["taskset", "-c", DRIVER_CPUS, "node", driver_path]
    with (args.work / "driver.log").open("x") as log:
        process = subprocess.Popen([*command, "drive", settings], stdout=log, stderr=subprocess.STDOUT)
        try:
            setup_path = args.work / "setup.json"

            def setup_ready():
                if process.poll() is not None:
                    raise RuntimeError(f"cohort setup exited {process.returncode}; inspect {log.name}")
                try:
                    return json.loads(setup_path.read_text())
                except (FileNotFoundError, json.JSONDecodeError):
                    return None

            setup = ready(setup_ready, "funded AMM cohort", timeout=70)
            initial = funded(setup)
            (args.work / "start").touch(exist_ok=False)
            timeout = time.monotonic() + args.seconds + args.drain + 60
            rows = []
            trace_path = args.work / "driver.json"
            driver = None
            with (args.work / "visibility.jsonl").open("x", buffering=1) as trace:
                while time.monotonic() < timeout:
                    before_ns = time.time_ns()
                    replicas = sample_replicas()
                    if len(replicas) != 4:
                        raise ValueError("exactly four executed ledger watermarks are required")
                    sample = {"start_ns": before_ns, "end_ns": time.time_ns(), "replicas": replicas}
                    trace.write(json.dumps(sample) + "\n")
                    rows.append(sample)
                    if process.poll() is not None:
                        if process.returncode or not trace_path.is_file():
                            raise RuntimeError(f"AMM driver exited {process.returncode}; inspect {log.name}")
                        if driver is None:
                            driver = json.loads(trace_path.read_text())
                        if sample["start_ns"] >= driver["end_wall_us"] * 1000 + args.drain * 10**9:
                            break
                    time.sleep(1)
                else:
                    raise TimeoutError(f"offer or drain did not finish; inspect {log.name}")
        finally:
            stop(process)
    return setup, initial, driver, rows


def replay(config, ledger_rows):
    pool = [1_000_000, 1_000_000]
    positions = [[40_000, 0] for _ in range(config["positions"])]
    amount = config["amount"]
    for row in ledger_rows:
        if row["outcome"] != "applied":
            continue
        old_x, old_y = pool
        new_x = old_x + amount
        new_y = (old_x * old_y + new_x - 1) // new_x
        bought = old_y - new_y
        trader = positions[row["slot"]]
        if trader[0] < amount or bought < config["minimum"]:
            raise ValueError("chain applied a swap rejected by the reserve model")
        pool[:] = [new_x, new_y]
        trader[0] -= amount
        trader[1] += bought
    return {"pool": pool, "positions": positions}


def stem_reserves(heads, positions):
    reserves = []
    for ordinal, head in enumerate(heads[:1 + positions]):
        cell = bytes.fromhex(head["cell"])
        # Market records end with length-prefixed 65-byte reserve data.
        data = cell[-65:]
        if int.from_bytes(cell[-69:-65], "little") != 65 or data[32] != (0 if ordinal == 0 else 1):
            raise ValueError("unexpected Stem market or position record")
        reserves.append([int.from_bytes(data[:16], "little"), int.from_bytes(data[16:32], "little")])
    if len(reserves) != 1 + positions:
        raise ValueError("incomplete Stem reserve records")
    return {"pool": reserves[0], "positions": reserves[1:]}


def stem_not_offered(deliveries):
    return dict(Counter(row["error"] or "unspecified" for row in deliveries if row["offered_us"] is None))


def percentiles(samples):
    ordered = sorted(samples)
    if not ordered:
        return {}
    last = len(ordered) - 1
    return {"p50": ordered[last * 50 // 100], "p99": ordered[last * 99 // 100]}


def audit(chain, config, driver, samples, initial, observed, scan):
    arrivals = driver["rows"]
    planned = config["rate"] * config["seconds"]
    if len(arrivals) != planned or any(
        row["ordinal"] != ordinal or row["slot"] != ordinal % config["positions"] or
        row["planned_us"] != ordinal * 1_000_000 // config["rate"] for ordinal, row in enumerate(arrivals)
    ):
        raise ValueError("driver trace does not cover the offer plan")
    offer_us = config["seconds"] * 1_000_000
    if driver["end_wall_us"] - driver["start_wall_us"] != offer_us or any(
        not 0 <= row["dispatched_us"] < offer_us for row in arrivals if "dispatched_us" in row
    ):
        raise ValueError("driver dispatched outside its declared offer window")
    cohort = {row["digest"]: row for row in arrivals if "dispatched_us" in row}
    if len(cohort) != sum("dispatched_us" in row for row in arrivals):
        raise ValueError("duplicate transaction digest in the driver trace")
    deadline = driver["end_wall_us"] * 1000
    lower = min([s for s in samples if s["end_ns"] <= deadline][-1]["replicas"])
    upper = min(next(s for s in samples if s["start_ns"] >= deadline)["replicas"])
    final = min(samples[-1]["replicas"])
    if not initial <= lower <= upper <= final:
        raise ValueError("inconsistent four-replica watermarks")
    seen = scan(cohort, initial, final)
    for digest, row in cohort.items():
        if "response" in row and (digest not in seen or row["response"] != seen[digest]["outcome"]):
            raise ValueError("execution reply differs from the common ledger")
    if observed != replay(config, seen.values()):
        raise ValueError("reserve model differs from the drained chain state")

    def counts(height):
        return dict(Counter(row["outcome"] for row in seen.values() if row["watermark"] <= height))

    if any(len(sample["replicas"]) != 4 for sample in samples) or any(
        current["start_ns"] < last["end_ns"] or
        any(after < before for after, before in zip(current["replicas"], last["replicas"]))
        for current, last in zip(samples[1:], samples)
    ):
        raise ValueError("replica watermarks regressed during the trial")
    checkpoints = [min(sample["replicas"]) for sample in samples]

    first_sample_latencies, lower_latencies, upper_latencies = [], [], []
    for row in seen.values():
        index = bisect_left(checkpoints, row["watermark"])
        dispatched = driver["start_wall_us"] + cohort[row["digest"]]["dispatched_us"]
        first_common_end = samples[index]["end_ns"]
        first_sample_latencies.append(first_common_end // 1000 - dispatched)
        upper_latencies.append((first_common_end + 999) // 1000 - dispatched)
        # At least one replica was below the watermark during the preceding
        # sample. Its start is a conservative lower bound across all replicas.
        previous_start = samples[index - 1]["start_ns"] // 1000 if index else dispatched
        lower_latencies.append(max(0, previous_start - dispatched))

    minutes = []
    for elapsed in range(60, config["seconds"] + 1, 60):
        cut = (driver["start_wall_us"] + elapsed * 10**6) * 1000
        height = min([s for s in samples if s["end_ns"] <= cut][-1]["replicas"])
        sent = sum(row["dispatched_us"] <= elapsed * 10**6 for row in cohort.values())
        common = counts(height)
        minutes.append({"elapsed_seconds": elapsed, "dispatched": sent, "common_lower": common,
                        "pending_upper": sent - sum(common.values())})
    return {
        "chain": chain, "validators": 4, "configured_rate": config["rate"], "positions": config["positions"],
        "offer_seconds": config["seconds"], "start_wall_us": driver["start_wall_us"], "end_wall_us": driver["end_wall_us"],
        "planned": planned, "dispatched_in_window": len(cohort), "driver_peak_in_flight": driver["peak_in_flight"],
        "driver_drops": dict(Counter(row["drop"] for row in arrivals if "drop" in row)),
        "driver_errors": sum("error" in row for row in arrivals),
        "submission_replies": sum("admitted_us" in row for row in cohort.values()) if chain == "Aptos" else None,
        "driver_reply_latency_us": percentiles([row["response_us"] - row["dispatched_us"] for row in cohort.values() if "response_us" in row]),
        "sampled_common_visibility_latency_us": percentiles(first_sample_latencies),
        "common_visibility_latency_bounds_us": {"lower": percentiles(lower_latencies),
                                                "upper": percentiles(upper_latencies)},
        "common_watermark_bounds": [lower, upper], "common_watermark_after_drain": final,
        "common_at_end_lower": counts(lower), "common_at_end_upper": counts(upper),
        "common_after_drain": counts(final), "pending_after_drain": len(cohort) - len(seen),
        "minute_boundaries": minutes, "replayed_reserves": observed,
    }
