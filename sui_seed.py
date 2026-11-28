#!/usr/bin/env python3
"""Seed fresh Sui validator databases using confirmed native coin splits."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen

IPS = ("127.0.0.11", "127.0.0.12", "127.0.0.13", "127.0.0.14")
VALIDATOR_CPUS = "2-7,10-15,18-23,26-31"
DRIVER_CPUS = "0-1,16-17"


def run(*command, env=None, timeout=60):
    return subprocess.check_output(command, text=True, timeout=timeout, env=env)


def ready(check, label, timeout=60):
    cutoff = time.monotonic() + timeout
    while time.monotonic() < cutoff:
        try:
            result = check()
            if result is not None:
                return result
        except (OSError, subprocess.CalledProcessError):
            pass
        time.sleep(0.25)
    raise TimeoutError(label)


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@contextmanager
def cluster(node, directory, *, logs=None):
    configs = sorted(directory.glob("127.*.yaml"))
    if len(configs) != 4:
        raise ValueError("expected four independent validator configurations")
    log_dir = directory if logs is None else logs
    with ExitStack() as cleanup:
        for config in [*configs, directory / "fullnode.yaml"]:
            logfile = cleanup.enter_context((log_dir / f"{config.stem}.log").open("w"))
            proc = subprocess.Popen(
                ["taskset", "-c", VALIDATOR_CPUS, node, "--config-path", config],
                stdout=logfile, stderr=subprocess.STDOUT,
            )
            cleanup.callback(stop, proc)
        yield configs


def validator_metrics(config):
    match = re.search(r'^metrics-address: "(?:127\.0\.0\.1|0\.0\.0\.0):(\d+)"', config.read_text(), re.M)
    with urlopen(f"http://127.0.0.1:{match[1]}/metrics", timeout=2) as response:
        metrics = response.read().decode()
    result = {}
    for line in metrics.splitlines():
        if not line or line.startswith("#"):
            continue
        name, _, value = line.partition(" ")
        if name in {
            "last_executed_checkpoint", "last_certified_checkpoint",
            "highest_synced_checkpoint", "checkpoint_transaction_count_sum",
            "checkpoint_transaction_count_count",
        }:
            result[name] = int(float(value))
    return result


def last_checkpoint(config):
    return validator_metrics(config).get("last_executed_checkpoint")


def benchmark_genesis(sui, directory, primary_gas_mist):
    if primary_gas_mist is None:
        run(sui, "genesis", "--working-dir", directory, "--benchmark-ips", *IPS)
        return

    with TemporaryDirectory(prefix="sui-genesis-", dir=directory.parent) as scratch:
        work = Path(scratch)
        config = work / "genesis.yaml"
        run(sui, "genesis", "--working-dir", work, "--benchmark-ips", *IPS, "--write-config", config)
        separator = "\naccounts:\n"
        prefix, accounts = config.read_text().split(separator, 1)
        entries = list(re.finditer(r'^  - address: "(0x[0-9a-f]{64})"\n', accounts, re.M))
        if len(entries) != len(IPS):
            raise ValueError("unexpected Sui benchmark account configuration")
        position, primary = min(enumerate(entries), key=lambda pair: pair[1][1])
        end = entries[position + 1].start() if position + 1 < len(entries) else len(accounts)
        raw = accounts[primary.end():end]
        amounts = re.fullmatch(r"    gas_amounts:\n((?:      - [0-9]+\n)+)", raw)
        if not amounts:
            raise ValueError("unexpected gas allocation for the primary benchmark sponsor")
        funded = re.sub(r"(?m)^(      - )[0-9]+$", rf"\g<1>{primary_gas_mist}", raw)
        config.write_text(prefix + separator + accounts[:primary.end()] + funded + accounts[end:])
        run(sui, "genesis", "--working-dir", directory, "--from-config", config)
        for name in ("benchmark.keystore", "benchmark.aliases"):
            shutil.copy2(work / name, directory / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--sui-bin", type=Path, default=Path("artifacts/sui-bin"))
    parser.add_argument("--objects", type=int, default=2048, help="additional live coin objects")
    parser.add_argument("--batch-size", type=int, default=511)
    parser.add_argument("--primary-gas-sui", type=int, help="fund every genesis gas object of the primary sponsor")
    args = parser.parse_args()
    if args.objects < 4 or not 1 <= args.batch_size <= 511:
        parser.error("use at least four objects and a batch size between 1 and 511")

    primary_gas_mist = None if args.primary_gas_sui is None else args.primary_gas_sui * 1_000_000_000
    if primary_gas_mist is not None and not 0 < primary_gas_mist < 2**64:
        parser.error("--primary-gas-sui must represent a positive u64 in MIST")

    directory = args.out.resolve()
    directory.mkdir(mode=0o700, parents=True)
    sui = args.sui_bin.resolve() / "sui"
    node = sui.with_name("sui-node")
    benchmark_genesis(sui, directory, primary_gas_mist)
    with (directory / "genesis.blob").open("rb") as genesis:
        genesis_digest = hashlib.file_digest(genesis, "sha256").hexdigest()
    keystore = directory / "benchmark.keystore"
    key_config = dict(os.environ, SUI_CONFIG_DIR=str(directory))
    keys = json.loads(run(sui, "keytool", "--keystore-path", keystore, "--json", "list", env=key_config))
    owners = sorted(item["suiAddress"] for item in keys)
    if len(owners) != 4:
        raise ValueError("expected one funded benchmark sponsor per validator")

    client_config = directory / "client.yaml"
    client_config.write_text(json.dumps({
        "keystore": {"File": str(keystore)},
        "envs": [{"alias": "localnet", "rpc": "http://127.0.0.1:9000"}],
        "active_env": "localnet", "active_address": owners[0],
    }))

    def client(*command, timeout=60, config=client_config):
        format_flag = () if command[0] == "ptb" else ("--json",)
        return json.loads(run(
            "taskset", "-c", DRIVER_CPUS, sui, "client", "--client.config", config,
            *format_flag, *command, timeout=timeout,
        ))

    with cluster(node, directory) as configs:
        ready(lambda: client("chain-identifier", timeout=5), "fullnode gRPC readiness")
        coins = [client("gas", owner)["gasCoins"] for owner in owners]
        if not all(coins):
            raise ValueError("every sponsor needs a funded genesis gas object")
        sources = [
            max(objects, key=lambda coin: int(coin["mistBalance"]))["gasCoinId"]
            for objects in coins
        ]

        # Each CLI process can rewrite its config while upgrading the RPC settings.
        configs_for_sponsors = [directory / f"sponsor-{slot}.yaml" for slot in range(len(owners))]
        for path in configs_for_sponsors:
            path.write_bytes(client_config.read_bytes())

        def seed_sponsor(slot):
            config = configs_for_sponsors[slot]
            count = (args.objects + len(owners) - 1 - slot) // len(owners)
            owner, gas = owners[slot], sources[slot]
            with (directory / f"inventory-{slot}.jsonl").open("w") as rows:
                while count:
                    batch = min(args.batch_size, count)
                    values = "[" + ",".join(["100000000"] * batch) + "]"
                    outputs = "[" + ",".join(f"minted.{i}" for i in range(batch)) + "]"
                    try:
                        submission = client(
                            "ptb", "--summary", "--json", "--sender", "@" + owner, "--gas-coin", "@" + gas,
                            "--gas-budget", "2000000000", "--split-coins", "gas", values,
                            "--assign", "minted", "--transfer-objects", outputs, "@" + owner, config=config,
                        )
                    except subprocess.CalledProcessError as error:
                        raise RuntimeError(f"Sui split for sponsor {slot} failed: {error.output[:800]}") from None
                    digest = submission["digest"]

                    def checkpointed_split():
                        receipt = client("tx-block", digest, timeout=8, config=config)
                        return None if receipt.get("checkpoint") is None else receipt

                    receipt = ready(checkpointed_split, f"checkpoint containing {digest}", timeout=30)
                    if receipt["digest"] != digest or receipt["effects"]["status"]["status"] != "success":
                        raise ValueError("unexpected transaction in the checkpoint response")
                    created = [entry for entry in receipt["objectChanges"] if entry["type"] == "created"]
                    objects = [entry["objectId"] for entry in created]
                    if len(set(objects)) != batch or any(
                        entry["owner"] != {"AddressOwner": owner} for entry in created
                    ):
                        raise ValueError("split did not create the requested inventory")
                    rows.write(json.dumps({
                        "digest": digest, "checkpoint": int(receipt["checkpoint"]), "objects": objects,
                    }) + "\n")
                    rows.flush()
                    count -= batch

        with ThreadPoolExecutor(max_workers=len(owners)) as seeds:
            list(seeds.map(seed_sponsor, range(len(owners))))

        inventory = set()
        checkpoint = 0
        transactions = 0
        for slot in range(len(owners)):
            with (directory / f"inventory-{slot}.jsonl").open() as rows:
                for row in rows:
                    entry = json.loads(row)
                    before = len(inventory)
                    inventory.update(entry["objects"])
                    if len(inventory) - before != len(entry["objects"]):
                        raise ValueError("duplicate object in split inventory")
                    checkpoint = max(checkpoint, entry["checkpoint"])
                    transactions += 1

        def all_executed():
            heights = [last_checkpoint(config) for config in configs]
            return heights if all(value is not None and value >= checkpoint for value in heights) else None

        heights = ready(all_executed, f"checkpoint {checkpoint} executed on all validators")
        if len(inventory) != args.objects:
            raise ValueError("unexpected split inventory size")
        report = {
            "sui": run(node, "--version").strip(),
            "seeded_objects": len(inventory), "split_transactions": transactions,
            "primary_gas_mist": primary_gas_mist, "genesis_sha256": genesis_digest,
            "highest_inventory_checkpoint": checkpoint, "validator_executed_checkpoints": heights,
            "sponsor_count": len(owners), "maximum_split_outputs": args.batch_size,
        }
        (directory / "seed.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report))


if __name__ == "__main__":
    main()
