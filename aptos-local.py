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
from tempfile import TemporaryDirectory
import subprocess
from threading import Event, Thread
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


def storage_metrics(port):
    try:
        with urlopen(f"http://127.0.0.1:{port}/metrics", timeout=0.75) as response:
            lines = response.read().decode().splitlines()
    except OSError:
        return None
    samples = {}
    for line in lines:
        metric, _, value = line.rpartition(" ")
        if (metric.startswith("aptos_jemalloc_stats{")
                or metric.startswith('aptos_storage_gauge{name="hot_state_')
                or (metric.startswith(("aptos_rocksdb_properties{", "aptos_rocksdb_shard_properties{"))
                    and any(field in metric for field in ("block-cache-usage", "block-cache-capacity", "size-all-mem-tables")))):
            samples[metric] = int(float(value))
    return samples


@contextmanager
def sample_storage_metrics(swarm, path):
    ports = []
    for config in sorted(swarm.glob("*/node.yaml")):
        match = re.search(r"^inspection_service:\n  port: (\d+)$", config.read_text(), re.M)
        if not match:
            raise ValueError(f"missing inspection port for validator {config.parent.name}")
        ports.append(int(match[1]))
    if len(set(ports)) != 4:
        raise ValueError("storage metrics require four different inspection ports")
    stop = Event()
    with path.open("x", buffering=1) as trace:
        def collect():
            while not stop.is_set():
                for index, port in enumerate(ports):
                    if stop.is_set():
                        return
                    at = time.time_ns()
                    print(json.dumps({"wall_time_ns": at, "validator": index, "samples": storage_metrics(port)}), file=trace)
                stop.wait(5)

        sampler = Thread(target=collect, name="aptos-storage-metrics")
        sampler.start()
        try:
            yield
        finally:
            stop.set()
            sampler.join()


@contextmanager
def running_swarm(node, forge, swarm, group, *, reopen, logs=None):
    output = swarm.parent
    processes = []
    with ExitStack() as files:
        if reopen:
            configs = sorted(swarm.glob("*/node.yaml"))
            if len(configs) != 4 or not (swarm / "root_key.bin").is_file():
                raise ValueError("resume needs the original four Forge node configurations and root key")
            for config in configs:
                log_path = config.parent / "resume.log" if logs is None else logs / f"validator-{config.parent.name}.log"
                stream = files.enter_context(log_path.open("a"))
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
                for index, process in enumerate(processes):
                    code = process.poll()
                    if code is not None:
                        raise RuntimeError(f"Aptos launcher {index} stopped before readiness (exit {code})")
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



def payment_statistics(log_path):
    with log_path.open() as log:
        totals, rate = None, None
        for line in log:
            if line.startswith("Total stats: "):
                totals = line.removeprefix("Total stats: ").strip()
            elif line.startswith("Average rate: "):
                rate = line.removeprefix("Average rate: ").strip()
    if totals is None or rate is None:
        raise RuntimeError("Aptos emitter did not report completed workload statistics")
    counters = re.fullmatch(r"submitted: (\d+), committed: (\d+), expired: (\d+), failed submission: (\d+)", totals)
    if counters is None:
        raise ValueError("unexpected Aptos emitter total statistics format")
    submitted, committed, expired, failed = map(int, counters.groups())
    if not 0 < committed <= submitted:
        raise RuntimeError("Aptos emitter did not confirm any valid workload transactions")
    return {
        "submitted": submitted,
        "committed": committed,
        "expired": expired,
        "failed_submission": failed,
        "emitter_rates_and_latency": rate,
    }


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
    parser.add_argument("--seed", type=Path, help="clone a completed Aptos fixture for a payment run")
    parser.add_argument("--drain", type=int, default=45)
    parser.add_argument("--shared-block-cache-mib", type=int,
                        help="override the AptosDB shared RocksDB cache in each cloned validator")
    parser.add_argument("--sample-storage-metrics", action="store_true",
                        help="capture allocator and database counters for a diagnostic payment run")
    parser.add_argument("--ledger-audit", action="store_true",
                        help="count successful payment transactions through the common ledger version")

    parser.add_argument("--seed-batch", type=int, default=60_000,
                        help="max accounts per minter invocation")

    parser.add_argument("--resume", action="store_true", help="reopen a stopped seed fixture")
    parser.add_argument("--restart-gib", type=int, default=16,
                        help="restart nodes between seed batches once the cgroup reaches this size")

    args = parser.parse_args()
    if min(args.seed_count if args.seed_count is not None else args.offer, args.seconds, args.seed_batch, args.drain) < 1:
        parser.error("count, offer and duration must be positive")

    if not 1 <= args.restart_gib < 24:
        parser.error("restart threshold must be below the 24 GiB cgroup limit")
    if args.resume and args.seed_count is None:
        parser.error("--resume requires a seed plan")
    if args.seed and args.offer is None:
        parser.error("--seed requires a payment run")
    if args.shared_block_cache_mib is not None and (args.seed is None or args.shared_block_cache_mib < 1):
        parser.error("--shared-block-cache-mib requires a payment fixture and a positive size")
    if args.sample_storage_metrics and args.seed is None:
        parser.error("--sample-storage-metrics requires a payment fixture")
    if args.ledger_audit and args.seed is None:
        parser.error("--ledger-audit requires a payment fixture")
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
        seed_accounts = None
        if args.seed:
            source = args.seed.resolve(strict=True)
            seed_plan = json.loads((source / "observation.json").read_text())
            seed_accounts = seed_plan["seed_requested"]
            seeded, ledger_floor = seed_progress(
                source / "seed-batches.jsonl", seed_accounts, seed_plan["seed_batch"],
            )
            if seeded != seed_accounts:
                raise ValueError("the supplied seed inventory did not finish")
            original = source / "swarm"
            scratch = Path(scope.enter_context(TemporaryDirectory(prefix="aptos-stores-", dir=output)))
            swarm = scratch / "swarm"
            subprocess.run(["cp", "-a", "--reflink=always", original, swarm], check=True)
            for config in swarm.glob("*/node.yaml"):
                config_text = config.read_text().replace(str(original), str(swarm))
                if args.shared_block_cache_mib is not None:
                    storage = re.search(r"^storage:\n(?:^[ \t][^\n]*\n)*", config_text, re.M)
                    if not storage or re.search(r"^  rocksdb_configs:", storage[0], re.M):
                        raise ValueError("expected a seeded storage section using default RocksDB configuration")
                    size = args.shared_block_cache_mib * 1024**2
                    settings = f"  rocksdb_configs:\n    shared_block_cache_size: {size}\n"
                    config_text = config_text[:storage.end()] + settings + config_text[storage.end():]
                config.write_text(config_text)
        if args.sample_storage_metrics:
            scope.enter_context(sample_storage_metrics(swarm, output / "storage-metrics.jsonl"))
        targets, before = scope.enter_context(
            running_swarm(node, forge, swarm, group, reopen=args.resume or args.seed is not None,
                          logs=output if args.seed else None)
        )
        if min(before) < ledger_floor:
            raise ValueError("reopened swarm is behind the last recorded seed batch")

        def emit(subcommand, log, *, confirm=None, timeout):
            common = ["--targets", *targets, "--chain-id", "4", "--mint-file", swarm / "root_key.bin"]
            env = None
            if args.ledger_audit:
                env = dict(os.environ, RUST_LOG="warn,aptos_transaction_emitter_lib::emitter=info", RUST_LOG_STYLE="never")
            result = subprocess.run(
                ["taskset", "-c", DRIVER_CPUS, emitter, subcommand[0], *common, *subcommand[1:]],
                input=confirm, text=True, stdout=log, stderr=subprocess.STDOUT,
                timeout=timeout, check=False, env=env,
            )
            if result.returncode:
                raise RuntimeError(f"Aptos emitter exited with status {result.returncode}")

        restart_count = 0
        stats = None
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
            accounts = ["--max-transactions-per-account", "10"] if args.seed else ["--num-accounts", "256"]
            with ExitStack() as measurement:
                if args.ledger_audit:
                    from aptos_ledger import audit_ledger, sample_ledger

                    measurement.enter_context(sample_ledger(targets, ledger, output / "active-ledger.jsonl"))
                with (output / "emitter.log").open("w") as log:
                    emit([
                        "emit-tx", "--target-tps", str(args.offer), "--duration", str(args.seconds),
                        *accounts, "--expected-max-txns", str(max(10000, args.offer * args.seconds)),
                        "--transaction-type", "coin-transfer",
                    ], log, timeout=args.seconds + 150)
                stats = payment_statistics(output / "emitter.log")
                with (output / "drain.jsonl").open("w") as trace:
                    for elapsed in range(args.drain + 1):
                        trace.write(json.dumps({
                            "elapsed_seconds": elapsed,
                            "ledger_versions": [ledger(target) for target in targets],
                        }) + "\n")
                        trace.flush()
                        if elapsed < args.drain:
                            time.sleep(1)
        after = [ledger(target) for target in targets]
        if any(new <= old for old, new in zip(before, after, strict=True)):
            raise RuntimeError("at least one validator did not advance during the trial")
        report = {
            "validators": 4, "ledger_versions_before": before, "ledger_versions_after": after,
            "seed_requested": args.seed_count, "offered_rate": args.offer,
            "seed_batch": args.seed_batch if args.seed_count else None, "resumed_offset": offset,
            "node_restarts": restart_count, "emitter_seconds": args.seconds if args.offer else None,
            "seeded_accounts_before_driver": seed_accounts,
            "shared_rocksdb_block_cache_mib": args.shared_block_cache_mib,
            "transactions_per_account_batch": 10 if args.seed else None,
            "drain_seconds": args.drain if args.offer else None,
            "workload_statistics": stats,
        }
        if args.ledger_audit:
            report["ledger_audit"] = audit_ledger(output, targets, before, after, args.seconds)
        (output / "observation.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report))


if __name__ == "__main__":
    main()
