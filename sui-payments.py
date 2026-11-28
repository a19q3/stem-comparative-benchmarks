#!/usr/bin/env python3
"""Exercise the pinned Sui transfer workload from a cloned state fixture."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import time
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from sui_seed import DRIVER_CPUS, cluster, ready, run, stop, validator_metrics


def driver_metrics():
    try:
        with urlopen("http://127.0.0.1:8081/metrics", timeout=0.5) as response:
            metrics = response.read().decode()
    except OSError:
        return None  # The endpoint can be absent before startup and during drain.
    names = {
        "benchmark_duration": "benchmark_elapsed_seconds",
        "num_submitted": "completed_submit_attempts",
        "num_in_flight": "in_flight_attempts",
        "num_success": "successful_responses",
        "num_error": "error_responses",
    }
    observed = {}
    for line in metrics.splitlines():
        sample, _, value = line.partition(" ")
        field = names.get(sample.partition("{")[0])
        if field:
            observed[field] = observed.get(field, 0) + int(float(value))
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sui-bin", type=Path, default=Path("artifacts/sui-bin"))
    parser.add_argument("--stress", type=Path, default=Path("artifacts/stress"))
    parser.add_argument("--offer", type=int, default=1000)
    parser.add_argument("--seconds", type=int, default=180)
    parser.add_argument("--drain", type=int, default=45)
    parser.add_argument("--transfer-accounts", type=int, default=5)
    parser.add_argument("--in-flight-ratio", type=int, default=5)
    args = parser.parse_args()
    if min(args.offer, args.seconds, args.drain, args.in_flight_ratio) < 1:
        parser.error("offer, duration, drain and in-flight ratio must be positive")
    if args.transfer_accounts < 2:
        parser.error("transfers require at least two accounts")

    seed = args.seed.resolve(strict=True)
    output = args.out.resolve()
    metadata = json.loads((seed / "seed.json").read_text())
    output.mkdir(mode=0o700, parents=True)
    driver_stats = output / "driver.json"
    with TemporaryDirectory(prefix="sui-stores-", dir=output) as directory:
        fixture = Path(directory)
        subprocess.run(["cp", "-a", "--reflink=always", str(seed) + "/.", str(fixture)], check=True)
        # Every path in the genesis-generated configs points to the copied fixture.
        for config in fixture.glob("*.yaml"):
            config.write_text(config.read_text().replace(str(seed), str(fixture)))
        sui = args.sui_bin.resolve(strict=True) / "sui"
        node = sui.with_name("sui-node")
        stress = args.stress.resolve(strict=True)
        keystore = fixture / "benchmark.keystore"
        key_config = dict(os.environ, SUI_CONFIG_DIR=str(fixture))
        owners = json.loads(run(sui, "keytool", "--keystore-path", keystore, "--json", "list", env=key_config))
        owner = min(item["suiAddress"] for item in owners)
        command = [
            "taskset", "-c", DRIVER_CPUS, stress, "--committee-size", "4",
            "--genesis-blob-path", fixture / "genesis.blob", "--keystore-path", keystore,
            "--primary-gas-owner-id", owner, "--fullnode-rpc-addresses", "http://127.0.0.1:9000",
            "--use-fullnode-for-execution", "false", "--run-duration", f"{args.seconds}s",
            "--benchmark-stats-path", driver_stats,
            "bench", "--shared-counter", "0", "--transfer-object", "1", "--target-qps", str(args.offer),
            "--num-transfer-accounts", str(args.transfer_accounts),
            "--in-flight-ratio", str(args.in_flight_ratio),
        ]

        with cluster(node, fixture, logs=output) as configs:
            ready(lambda: run(sui, "client", "--client.config", fixture / "client.yaml",
                              "--json", "chain-identifier", timeout=5), "fullnode gRPC readiness")

            def at_seed():
                observed = [validator_metrics(config) for config in configs]
                if all(r.get("last_executed_checkpoint", -1) >= metadata["highest_inventory_checkpoint"]
                       or r.get("highest_synced_checkpoint", -1) >= metadata["highest_inventory_checkpoint"]
                       for r in observed):
                    return observed
                return None

            initial = ready(at_seed, "all validators ready on the seeded fixture")
            started = time.monotonic()
            with (output / "stress.log").open("w") as log, (output / "visibility.jsonl").open("w") as trace:
                process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
                drain_started = None
                try:
                    while True:
                        at = time.monotonic()
                        if at - started > args.seconds + args.drain + 180:
                            raise TimeoutError("Sui stress startup or execution timed out")
                        code = process.poll()
                        if code is not None:
                            if code:
                                raise RuntimeError(f"Sui stress exited with {code}; see {log.name}")
                            if drain_started is None:
                                drain_started = at
                            if at - drain_started >= args.drain:
                                break
                        row = {"elapsed_seconds": at - started, "wall_time_ns": time.time_ns(),
                               "phase": "driver" if drain_started is None else "drain",
                               "driver_counters": driver_metrics() if code is None else None,
                               "validators": [validator_metrics(config) for config in configs]}
                        trace.write(json.dumps(row) + "\n")
                        trace.flush()
                        time.sleep(1)
                finally:
                    stop(process)
            final = [validator_metrics(config) for config in configs]

    stats = json.loads(driver_stats.read_text())
    if int(stats["num_success_txes"]) <= 0:
        raise RuntimeError("stress reported no successful transactions")
    summary = {
        "workload": "sui-stress transfer-object",
        "seeded_objects": metadata["seeded_objects"], "target_qps": args.offer,
        "fixture_primary_gas_mist": metadata.get("primary_gas_mist"),
        "fixture_genesis_sha256": metadata.get("genesis_sha256"),
        "configured_driver_seconds": args.seconds, "configured_drain_seconds": args.drain,
        "transfer_accounts": args.transfer_accounts, "in_flight_ratio": args.in_flight_ratio,
        "validator_metrics_before_driver": initial, "validator_metrics_after_drain": final,
        "driver_statistics": stats,
    }
    (output / "payment-trial.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({"target_qps": args.offer, "num_success_txes": stats["num_success_txes"],
                      "replica_executed_checkpoints": [r.get("last_executed_checkpoint") for r in final]}))


if __name__ == "__main__":
    main()
