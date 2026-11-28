#!/usr/bin/env python3
"""Measure and replay a pinned Stem payment trial on cloned four-node stores."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import lzma
from pathlib import Path
import shutil
import subprocess
import time
from tempfile import TemporaryDirectory

from sui_seed import DRIVER_CPUS, VALIDATOR_CPUS, stop


def sha256(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-kit", required=True, type=Path,
                        help="qualified Native V1 binaries, original trial and supported funded stores")
    parser.add_argument("--contracts", required=True, type=Path)
    parser.add_argument("--trial", required=True, type=Path,
                        help="external driver trial generated using the same genesis")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--bindings", type=Path, default=Path("evidence/stem-funded-bindings.json"),
                        help="recorded funded store, validator key and retention mapping")
    args = parser.parse_args()
    kit = args.native_kit.resolve(strict=True)
    contracts = args.contracts.resolve(strict=True)
    trial = args.trial.resolve(strict=True)
    output = args.out.resolve()
    plan = json.loads((trial / "trial.json").read_text())
    source = kit / "source"
    recorded = json.loads((source / "research/storage/native-residency-integration/results.json").read_text())
    native = kit / "bin/native"
    harness = kit / "bin/harness"
    funding = kit / "results/seed/funded.json"
    assets = {"native": sha256(native), "harness": sha256(harness)}
    if any(assets[name] != recorded["binary_sha256"][name] for name in assets):
        raise ValueError("Native binaries differ from the independently replayed kit")
    if sha256(funding) != recorded["funding_proof_sha256"]:
        raise ValueError("unexpected funding proof")
    if plan["genesis_sha256"] != recorded["plan"]["genesis_sha256"]:
        raise ValueError("the requested workload must use the funded genesis")
    if plan["topology_sha256"] != recorded["plan"]["topology_sha256"]:
        raise ValueError("the requested workload must use the same topology")
    settings = plan["storage_settings"]
    if settings["REPLICAS"] != 4 or settings["FUNDED_CELLS"] != 1_440_000:
        raise ValueError("expected a four-validator, 1.44 million payment fixture")
    bindings = json.loads(args.bindings.read_text())
    if sorted(entry["store"] for entry in bindings) != list(range(4)):
        raise ValueError("expected a binding for each funded store")
    if sorted(entry["key"] for entry in bindings) != list(range(4)):
        raise ValueError("expected a different validator key for each store")
    if sum(entry["archive"] for entry in bindings) != 1:
        raise ValueError("expected one retained archive")
    output.mkdir(mode=0o700, parents=True)

    driver = ["taskset", "-c", DRIVER_CPUS, "python3", source / "research/storage/external/drive.py",
              "--harness", harness, "--contracts", contracts]
    measurement = output / "measurement"
    with TemporaryDirectory(prefix="stem-stores-", dir=output) as scratch, ExitStack() as cleanup:
        nodes = []
        for binding in bindings:
            home = Path(scratch) / f"node-{binding['store']}"
            role = ["--archive"] if binding["archive"] else ["--history-window", str(binding["history_window"])]
            subprocess.run(["cp", "-a", "--reflink=always", kit / "funded" / home.name, home], check=True)
            stream = cleanup.enter_context((output / f"{home.name}.log").open("w"))
            process = subprocess.Popen([
                "taskset", "-c", VALIDATOR_CPUS, native, "run", "--home", home,
                "--configuration", trial / "replicas.json", "--genesis", trial / "genesis.json",
                "--key-file", kit / "keys" / f"key-{binding['key']}", *role, "--storage-metrics",
                "--rocksdb-block-cache-mib", "256", "--live-cell-index-mib", "1536",
                "--cell-node-index-mib", "768",
            ], stdout=stream, stderr=subprocess.STDOUT)
            nodes.append(process)
            cleanup.callback(stop, process)

        readiness = [kit / "bin/v1-product", "jolteon-readiness", "--genesis", trial / "genesis.json",
                     "--min-height", str(json.loads(funding.read_text())["height"])]
        for peer in json.loads((trial / "replicas.json").read_text())["peers"]:
            readiness += ["--replica", peer["address"]]
        deadline = time.monotonic() + 100
        while True:
            if any(process.poll() is not None for process in nodes):
                raise RuntimeError("a Stem validator exited before measurement")
            check = subprocess.run(readiness, capture_output=True, text=True, timeout=15, check=False)
            if check.returncode == 0:
                (output / "readiness.json").write_text(check.stdout + "\n")
                break
            if time.monotonic() >= deadline:
                raise RuntimeError(f"the funded Stem validators did not become ready: {check.stderr.strip()}")
            time.sleep(1)

        with (output / "measure.log").open("w") as log:
            duration = settings["SECONDS"] + settings["DRAIN"] + 180
            subprocess.run(driver + ["measure", "--trial", trial, "--output", measurement,
                                     "--reuse-funding", funding],
                           stdout=log, stderr=subprocess.STDOUT, timeout=duration, check=True)

    report, = measurement.glob("stem-storage-*/report.json")
    with (output / "verify.log").open("w") as log:
        subprocess.run(driver + ["verify", "--trial", trial, "--report", report],
                       stdout=log, stderr=subprocess.STDOUT, timeout=240, check=True)
    with report.open("rb") as raw, lzma.open(output / "report.json.xz", "wb", preset=3) as archive:
        shutil.copyfileobj(raw, archive)
    report_hash = sha256(report)
    shutil.rmtree(measurement)
    descriptor = {
        "prepared_trial": plan, "binary_sha256": assets, "report_sha256": report_hash,
        "independent_replay": "pass",
        "validator_cpu_mask": VALIDATOR_CPUS, "driver_cpu_mask": DRIVER_CPUS,
        "retention": [entry["history_window"] for entry in bindings],
    }
    (output / "verified.json").write_text(json.dumps(descriptor, indent=2) + "\n")
    print(json.dumps(descriptor))


if __name__ == "__main__":
    main()
