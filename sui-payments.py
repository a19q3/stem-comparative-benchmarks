#!/usr/bin/env python3
"""Exercise the pinned Sui transfer or shared-counter workload from a cloned state fixture."""

import argparse
import json
import os
from pathlib import Path
import shutil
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
    parser.add_argument("--shared-counter", action="store_true",
                        help="use one shared counter instead of independent transfers")
    parser.add_argument("--shared-counter-source", type=Path,
                        help="pinned Sui tree with Basics and both Move framework dependencies")
    parser.add_argument("--checkpoint-audit", action="store_true",
                        help="audit every checkpoint after drain; requires grpcio-reflection")
    args = parser.parse_args()
    if min(args.offer, args.seconds, args.drain, args.in_flight_ratio) < 1:
        parser.error("offer, duration, drain and in-flight ratio must be positive")
    if not args.shared_counter and args.transfer_accounts < 2:
        parser.error("transfers require at least two accounts")
    if args.shared_counter != (args.shared_counter_source is not None):
        parser.error("--shared-counter and --shared-counter-source must be supplied together")
    if args.checkpoint_audit:
        from sui_checkpoints import benchmark_start, common_checkpoint, scan_checkpoints, summarize_audit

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
        workload_flags = ["--shared-counter", "1", "--num-shared-counters", "1", "--transfer-object", "0"]
        if not args.shared_counter:
            workload_flags = ["--shared-counter", "0", "--transfer-object", "1",
                              "--num-transfer-accounts", str(args.transfer_accounts)]
        command = ["taskset", "-c", DRIVER_CPUS]
        if args.shared_counter:
            # The released stress binary compiles Basics from /sui at runtime.
            # Present a per-run source copy there without modifying the host root.
            source = fixture / "sui-source"
            shutil.copytree(args.shared_counter_source.resolve(strict=True), source)
            (source / "crates/sui-test-transaction-builder").mkdir(exist_ok=True)
            command.extend([
                "bwrap", "--die-with-parent", "--ro-bind", "/usr", "/usr",
                "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
                "--ro-bind", "/etc", "/etc", "--dev", "/dev", "--proc", "/proc", "--ro-bind", "/sys", "/sys",
                "--ro-bind", "/home", "/home", "--bind", output, output, "--tmpfs", "/tmp",
                "--setenv", "MOVE_HOME", "/tmp/stem-benchmark-move", "--bind", source, "/sui",
            ])
        command.extend([
            stress, "--committee-size", "4",
            "--genesis-blob-path", fixture / "genesis.blob", "--keystore-path", keystore,
            "--primary-gas-owner-id", owner, "--fullnode-rpc-addresses", "http://127.0.0.1:9000",
            "--use-fullnode-for-execution", "false", "--run-duration", f"{args.seconds}s",
            "--benchmark-stats-path", driver_stats,
            "bench", *workload_flags, "--target-qps", str(args.offer),
            "--in-flight-ratio", str(args.in_flight_ratio),
        ])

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
                env = None
                if args.checkpoint_audit:
                    env = dict(os.environ, RUST_LOG="warn,sui_benchmark::drivers::bench_driver=info", NO_COLOR="1")
                process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, env=env)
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
                        row["visibility_completed_wall_time_ns"] = time.time_ns()
                        trace.write(json.dumps(row) + "\n")
                        trace.flush()
                        time.sleep(1)
                finally:
                    stop(process)
            final = [validator_metrics(config) for config in configs]
            if args.checkpoint_audit:
                start = benchmark_start(output / "stress.log")
                checkpoints = output / "checkpoints.jsonl"
                scan_checkpoints("127.0.0.1:9000", common_checkpoint(initial), common_checkpoint(final), checkpoints)
                with checkpoints.open() as audit, (output / "visibility.jsonl").open() as samples:
                    checkpoint_summary = summarize_audit(
                        list(map(json.loads, audit)), list(map(json.loads, samples)), start, args.seconds,
                        workload="counter_increments" if args.shared_counter else "payments",
                    )
                (output / "checkpoint-audit.json").write_text(json.dumps(checkpoint_summary, indent=2) + "\n")

    stats = json.loads(driver_stats.read_text())
    if int(stats["num_success_txes"]) <= 0:
        raise RuntimeError("stress reported no successful transactions")
    summary = {
        "workload": "sui-stress shared-counter" if args.shared_counter else "sui-stress transfer-object",
        "seeded_objects": metadata["seeded_objects"], "target_qps": args.offer,
        "fixture_primary_gas_mist": metadata.get("primary_gas_mist"),
        "fixture_genesis_sha256": metadata.get("genesis_sha256"),
        "configured_driver_seconds": args.seconds, "configured_drain_seconds": args.drain,
        "transfer_accounts": None if args.shared_counter else args.transfer_accounts,
        "in_flight_ratio": args.in_flight_ratio,
        "validator_metrics_before_driver": initial, "validator_metrics_after_drain": final,
        "driver_statistics": stats,
    }
    result_name = "shared-counter-trial.json" if args.shared_counter else "payment-trial.json"
    (output / result_name).write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({"target_qps": args.offer, "num_success_txes": stats["num_success_txes"],
                      "replica_executed_checkpoints": [r.get("last_executed_checkpoint") for r in final]}))


if __name__ == "__main__":
    main()
