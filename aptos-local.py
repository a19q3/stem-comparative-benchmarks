#!/usr/bin/env python3
"""Run a private four-validator Aptos fixture with the pinned Forge and emitter."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
from urllib.request import urlopen

from sui_seed import DRIVER_CPUS, VALIDATOR_CPUS, ready


def node_group():
    group = next(row[3:] for row in Path("/proc/self/cgroup").read_text().splitlines() if row.startswith("0::"))
    path = Path("/sys/fs/cgroup") / group.lstrip("/")
    if (path / "memory.max").read_text().strip() != str(24 * 1024**3):
        raise ValueError("run the Aptos arm in its own 24 GiB cgroup")
    return path


def validator_processes(cgroup, node):
    result = {}
    for pid in (cgroup / "cgroup.procs").read_text().splitlines():
        process = Path("/proc") / pid
        try:
            if not (process / "exe").samefile(node):
                continue
            status = (process / "status").read_text()
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
        result[pid] = re.search(r"^Cpus_allowed_list:\s*(\S+)", status, re.M)[1]
    return result


def ledger(target):
    with urlopen(target + "/v1", timeout=1) as response:
        result = json.load(response)
    if result["chain_id"] != 4 or result["node_role"] != "validator":
        raise ValueError("expected the private Aptos chain and validator role")
    return int(result["ledger_version"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--node", type=Path, default=Path("artifacts/aptos-bin/aptos-node"))
    parser.add_argument("--forge", type=Path, default=Path("artifacts/aptos-tools/forge"))
    parser.add_argument("--emitter", type=Path, default=Path("artifacts/aptos-tools/aptos-transaction-emitter"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--seed-count", type=int, help="create accounts using the test genesis mint")
    mode.add_argument("--offer", type=int, help="target payment submits per second")
    parser.add_argument("--seconds", type=int, default=20)
    args = parser.parse_args()
    if min(args.seed_count if args.seed_count is not None else args.offer, args.seconds) < 1:
        parser.error("count, offer and duration must be positive")

    output = args.out.resolve()
    output.mkdir(mode=0o700, parents=True)
    node = args.node.resolve(strict=True)
    forge = args.forge.resolve(strict=True)
    emitter = args.emitter.resolve(strict=True)
    wrapper = Path(__file__).with_name("aptos-loopback-node.py").resolve(strict=True)
    swarm = output / "swarm"
    group = node_group()
    command = [
        forge, "--suite", "run_forever", "--num-validators", "4",
        "--num-validator-fullnodes", "0", "test", "local-swarm", "--aptos-node-binary", wrapper,
        "--swarmdir", swarm, "--cpu-affinity", ":".join([VALIDATOR_CPUS] * 4), "--concurrency-level", "2",
    ]
    with (output / "forge.log").open("w") as log:
        # Keep Forge logs and generated synthetic credentials in the private run.
        process = subprocess.Popen(
            command, env=dict(os.environ, RUST_LOG="info", STEM_BENCHMARK_APTOS_NODE=str(node)),
            stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            def cluster_ready():
                if process.poll() is not None:
                    raise RuntimeError("Forge stopped before the private swarm was ready")
                configs = sorted(swarm.glob("*/node.yaml"))
                if len(configs) != 4 or not (swarm / "root_key.bin").is_file():
                    return None
                targets = [
                    "http://127.0.0.1:" + re.search(
                        r'^api:\n  address: "127\.0\.0\.1:(\d+)"', config.read_text(), re.M,
                    )[1] for config in configs
                ]
                observed = validator_processes(group, node)
                if len(observed) != 4:
                    return None
                if set(observed.values()) != {VALIDATOR_CPUS}:
                    raise ValueError("a validator is outside the expected CPU mask")
                versions = [ledger(target) for target in targets]
                return (targets, versions) if min(versions) > 1 else None

            targets, before = ready(cluster_ready, "no committing four-validator Aptos swarm")
            common = ["--targets", *targets, "--chain-id", "4", "--mint-file", swarm / "root_key.bin"]
            if args.seed_count is not None:
                seed = hashlib.sha256(b"stem-aptos-fixture-v1").digest()
                subcommand = [
                    "create-accounts", *common, "--count", str(args.seed_count),
                    "--max-gas-per-txn", "200000", "--account-minter-seed", ",".join(map(str, seed)),
                ]
                confirm = "yes\n"
            else:
                subcommand = [
                    "emit-tx", *common, "--target-tps", str(args.offer), "--duration", str(args.seconds),
                    "--num-accounts", "256", "--expected-max-txns", str(max(10000, args.offer * args.seconds)),
                    "--transaction-type", "coin-transfer",
                ]
                confirm = None
            with (output / "emitter.log").open("w") as emitter_log:
                result = subprocess.run(
                    ["taskset", "-c", DRIVER_CPUS, emitter, *subcommand],
                    input=confirm, text=True, stdout=emitter_log, stderr=subprocess.STDOUT,
                    timeout=7200 if args.seed_count else args.seconds + 150, check=False,
                )
                if result.returncode:
                    raise RuntimeError(f"Aptos emitter exited with status {result.returncode}")
            after = [ledger(target) for target in targets]
            if any(new <= old for old, new in zip(before, after, strict=True)):
                raise RuntimeError("at least one validator did not advance during the trial")
            report = {
                "validators": 4, "ledger_versions_before": before, "ledger_versions_after": after,
                "seed_requested": args.seed_count, "offered_rate": args.offer,
                "emitter_seconds": args.seconds if args.offer else None,
            }
            (output / "observation.json").write_text(json.dumps(report, indent=2) + "\n")
            print(json.dumps(report))
        finally:
            if process.poll() is None:
                # The launcher also owns all validator processes in this cgroup.
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            for pid in validator_processes(group, node):
                try:
                    os.kill(int(pid), signal.SIGTERM)
                except ProcessLookupError:
                    pass


if __name__ == "__main__":
    main()
