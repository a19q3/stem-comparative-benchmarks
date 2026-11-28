#!/usr/bin/env python3
"""Run a private four-validator Aptos fixture with the pinned Forge and emitter."""

import argparse
from contextlib import ExitStack, contextmanager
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


def ledger_info(target):
    with urlopen(target + "/v1", timeout=1) as response:
        result = json.load(response)
    if result["chain_id"] != 4 or result["node_role"] != "validator":
        raise ValueError("expected the private Aptos chain and validator role")
    return result


def ledger(target):
    return int(ledger_info(target)["ledger_version"])


@contextmanager
def running_swarm(node, forge, swarm, group, *, reopen):
    output = swarm.parent
    processes = []
    with ExitStack() as files:
        if reopen:
            configs = sorted(swarm.glob("*/node.yaml"))
            if len(configs) != 4 or not (swarm / "root_key.bin").is_file():
                raise ValueError("resume needs the original four Forge node configurations and root key")
            for config in configs:
                stream = files.enter_context((config.parent / "resume.log").open("a"))
                processes.append(subprocess.Popen(
                    ["taskset", "-c", VALIDATOR_CPUS, node, "-f", config],
                    cwd=config.parent, env=dict(os.environ, RUST_LOG="warn"),
                    stdout=stream, stderr=subprocess.STDOUT,
                ))
        else:
            wrapper = Path(__file__).with_name("aptos-loopback-node.py").resolve(strict=True)
            command = [
                forge, "--suite", "run_forever", "--num-validators", "4",
                "--num-validator-fullnodes", "0", "test", "local-swarm", "--aptos-node-binary", wrapper,
                "--swarmdir", swarm, "--cpu-affinity", ":".join([VALIDATOR_CPUS] * 4),
                "--concurrency-level", "2",
            ]
            # Forge logs and synthetic credentials remain private to the run directory.
            stream = files.enter_context((output / "forge.log").open("w"))
            processes.append(subprocess.Popen(
                command, env=dict(os.environ, RUST_LOG="info", STEM_BENCHMARK_APTOS_NODE=str(node)),
                stdout=stream, stderr=subprocess.STDOUT,
            ))
        try:
            def cluster_ready():
                if any(process.poll() is not None for process in processes):
                    raise RuntimeError("Aptos node launcher stopped before the swarm was ready")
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
                states = [ledger_info(target) for target in targets]
                versions = [int(state["ledger_version"]) for state in states]
                # An open database can serve its old tip before quorum catches up.
                # The official emitter excludes endpoints more than ten seconds stale.
                fresh_since = (time.time_ns() // 1000) - 5_000_000
                if min(versions) > 1 and all(int(state["ledger_timestamp"]) >= fresh_since for state in states):
                    return targets, versions
                return None

            yield ready(cluster_ready, "no fresh committed tip on all four Aptos validators", timeout=90)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.send_signal(signal.SIGTERM if reopen else signal.SIGINT)
            for process in processes:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if not reopen:
                for pid in validator_processes(group, node):
                    try:
                        os.kill(int(pid), signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                for _ in range(40):
                    if not validator_processes(group, node):
                        break
                    time.sleep(0.25)
                else:
                    raise RuntimeError("Forge validator processes did not stop")


def seed_progress(path, target, batch):
    offset = 0
    ledger_floor = 0
    for line in path.read_text().splitlines():
        row = json.loads(line)
        count = min(batch, target - offset)
        if row["offset"] != offset or row["requested_accounts"] != count or count < 1:
            raise ValueError("seed progress does not match this account plan")
        if len(row["ledger_versions"]) != 4 or min(row["ledger_versions"]) <= ledger_floor:
            raise ValueError("seed progress has a regressed ledger version")
        ledger_floor = min(row["ledger_versions"])
        offset += count
    return offset, ledger_floor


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
    parser.add_argument("--seed-batch", type=int, default=60_000,
                        help="max accounts per minter invocation")

    parser.add_argument("--resume", action="store_true", help="reopen a stopped seed fixture")
    parser.add_argument("--restart-gib", type=int, default=16,
                        help="restart nodes between seed batches once the cgroup reaches this size")

    args = parser.parse_args()
    if min(args.seed_count if args.seed_count is not None else args.offer, args.seconds, args.seed_batch) < 1:
        parser.error("count, offer and duration must be positive")

    if not 1 <= args.restart_gib < 24:
        parser.error("restart threshold must be below the 24 GiB cgroup limit")
    if args.resume and args.seed_count is None:
        parser.error("--resume requires a seed plan")
    output = args.out.resolve()
    if not args.resume:
        output.mkdir(mode=0o700, parents=True)
    node = args.node.resolve(strict=True)
    forge = args.forge.resolve(strict=True)
    emitter = args.emitter.resolve(strict=True)
    swarm = output / "swarm"
    group = node_group()
    progress_path = output / "seed-batches.jsonl"
    offset, ledger_floor = seed_progress(progress_path, args.seed_count, args.seed_batch) if args.resume else (0, 0)
    with ExitStack() as scope:
        targets, before = scope.enter_context(running_swarm(node, forge, swarm, group, reopen=args.resume))
        if min(before) < ledger_floor:
            raise ValueError("reopened swarm is behind the last recorded seed batch")

        def emit(subcommand, log, *, confirm=None, timeout):
            common = ["--targets", *targets, "--chain-id", "4", "--mint-file", swarm / "root_key.bin"]
            result = subprocess.run(
                ["taskset", "-c", DRIVER_CPUS, emitter, subcommand[0], *common, *subcommand[1:]],
                input=confirm, text=True, stdout=log, stderr=subprocess.STDOUT,
                timeout=timeout, check=False,
            )
            if result.returncode:
                raise RuntimeError(f"Aptos emitter exited with status {result.returncode}")

        restart_count = 0
        if args.seed_count is not None:
            mode = "a" if args.resume else "x"
            with progress_path.open(mode) as progress:
                for start in range(offset, args.seed_count, args.seed_batch):
                    count = min(args.seed_batch, args.seed_count - start)
                    seed = hashlib.sha256(f"stem-aptos-fixture-v1:{start}".encode()).digest()
                    started = time.monotonic()
                    with (output / f"seed-{start:08}.log").open("a") as log:
                        emit([
                            "create-accounts", "--count", str(count),
                            "--max-gas-per-txn", "200000",
                            "--account-minter-seed", ",".join(map(str, seed)),
                        ], log, confirm="yes\n", timeout=1800)
                    versions = [ledger(target) for target in targets]
                    row = {
                        "offset": start, "requested_accounts": count,
                        "duration_seconds": time.monotonic() - started,
                        "ledger_versions": versions,
                        "memory_current_bytes": int((group / "memory.current").read_text()),
                        "memory_peak_bytes": int((group / "memory.peak").read_text()),
                        "node_restarts": restart_count,
                    }
                    progress.write(json.dumps(row) + "\n")
                    progress.flush()
                    print(json.dumps(row), flush=True)
                    if start + count < args.seed_count and row["memory_current_bytes"] >= args.restart_gib * 1024**3:
                        scope.close()
                        targets, reopened = scope.enter_context(running_swarm(node, forge, swarm, group, reopen=True))
                        if min(reopened) < min(versions):
                            raise RuntimeError("ledger regressed after recycling the seed workers")
                        restart_count += 1
        else:
            with (output / "emitter.log").open("w") as log:
                emit([
                    "emit-tx", "--target-tps", str(args.offer), "--duration", str(args.seconds),
                    "--num-accounts", "256",
                    "--expected-max-txns", str(max(10000, args.offer * args.seconds)),
                    "--transaction-type", "coin-transfer",
                ], log, timeout=args.seconds + 150)
        after = [ledger(target) for target in targets]
        if any(new <= old for old, new in zip(before, after, strict=True)):
            raise RuntimeError("at least one validator did not advance during the trial")
        report = {
            "validators": 4, "ledger_versions_before": before, "ledger_versions_after": after,
            "seed_requested": args.seed_count, "offered_rate": args.offer,
            "seed_batch": args.seed_batch if args.seed_count else None, "resumed_offset": offset,
            "node_restarts": restart_count, "emitter_seconds": args.seconds if args.offer else None,
        }
        (output / "observation.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report))


if __name__ == "__main__":
    main()
