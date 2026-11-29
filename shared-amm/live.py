#!/usr/bin/env python3
"""Execute the shared AMM conformance fixture on a private four-validator network."""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote
from urllib.request import urlopen

from oracle import verify


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sui_seed import DRIVER_CPUS, cluster, last_checkpoint, ready


STUDY = Path(__file__).resolve().parent


def fetch(target, path):
    with urlopen(target + path, timeout=4) as response:
        return json.load(response)


def cli(command, *, env=None, check=True):
    result = subprocess.run(["taskset", "-c", DRIVER_CPUS, *command], env=env, text=True,
                            capture_output=True, timeout=180, check=False)
    if check and result.returncode:
        raise RuntimeError(f"client exited {result.returncode}\n{result.stderr[-4000:]}\n{result.stdout[-4000:]}")
    return result


def json_result(result):
    # The compiler can print status lines before the JSON command response.
    for line in result.stdout.splitlines(keepends=True):
        if line.lstrip().startswith(("{", "[")):
            start = result.stdout.index(line)
            try:
                return json.loads(result.stdout[start:])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"client returned no JSON result\n{result.stderr[-3500:]}\n{result.stdout[-3500:]}")


def pair(fields):
    return [int(fields["x"]), int(fields["y"])]


def copy_directory(source, target):
    target.mkdir()
    subprocess.run(["cp", "-a", "--reflink=always", str(source) + "/.", str(target)], check=True)


def sui_trial(args, cases, data):
    source = args.seed.resolve()
    fixture = data / "fixture"
    copy_directory(source, fixture)
    for config in fixture.glob("*.yaml"):
        config.write_text(config.read_text().replace(str(source), str(fixture)))
    client_config = fixture / "client.yaml"
    package = args.work / "market"
    shutil.copytree(STUDY / "sui", package)
    (args.work / "sui-framework").symlink_to(args.framework, target_is_directory=True)
    (args.work / "move-stdlib").symlink_to(args.framework.with_name("move-stdlib"), target_is_directory=True)
    sui = ROOT / "artifacts/sui-bin/sui"
    environment = dict(os.environ, SUI_CONFIG_DIR=str(fixture), MOVE_HOME=str(args.work / "move-cache"))
    seed_tip = json.loads((source / "seed.json").read_text())["highest_inventory_checkpoint"]

    def command(*parameters, check=True):
        return cli([sui, "client", "--client.config", client_config, "--json", *parameters], env=environment, check=check)

    owner = min(row["suiAddress"] for row in json_result(cli([
        sui, "keytool", "--keystore-path", fixture / "benchmark.keystore", "--json", "list",
    ], env=environment)))
    rows = []

    def common(configs, height):
        current = [last_checkpoint(config) for config in configs]
        if all(watermark is not None and watermark >= height for watermark in current):
            return current
        return None

    def rpc_ready():
        result = command("chain-identifier", check=False)
        return json_result(result) if result.returncode == 0 else None

    def certify(configs, result):
        digest = result["digest"]

        def fetch_transaction():
            result = command("tx-block", digest, check=False)
            if result.returncode:
                return None
            value = json_result(result)
            return value if value.get("checkpoint") is not None else None

        receipt = ready(fetch_transaction, f"checkpoint for {digest}", timeout=45)
        checkpoint = int(receipt["checkpoint"])
        nodes = ready(lambda: common(configs, checkpoint), "checkpoint execution on all Sui validators")
        return receipt, checkpoint, nodes

    def object_id(receipt, typename):
        matches = [value["objectId"] for value in receipt["objectChanges"]
                   if value["type"] == "created" and value["objectType"].endswith(f"::market::{typename}")]
        if len(matches) != 1:
            raise ValueError(f"expected one {typename} in fixture creation")
        return matches[0]

    def reserves(key):
        value = json_result(command("object", key))
        return pair(value["content"])

    def call(package_id, function, *arguments):
        result = command("call", "--package", package_id, "--module", "market", "--function", function,
                         "--sender", owner, "--gas-budget", "30000000", "--args", *arguments, check=False)
        if result.returncode == 0:
            return json_result(result)
        # The pinned CLI exits with the digest after an on-chain abort. Fetch
        # that checkpointed transaction and validate its effects as usual.
        output = result.stdout + result.stderr
        committed = re.search(r"Error executing transaction '([1-9A-HJ-NP-Za-km-z]+)'", output)
        if committed:
            return {"digest": committed[1]}
        raise RuntimeError(f"Sui call did not return a committed digest\n{output[-3500:]}")

    with cluster(sui.with_name("sui-node"), fixture, logs=args.work) as configs:
        ready(lambda: common(configs, seed_tip), "funded Sui fixture readiness")
        ready(rpc_ready, "Sui private RPC readiness")
        gas = []
        if args.sui_driver:
            last_split = json.loads((source / "inventory-0.jsonl").read_text().splitlines()[-1])
            funding = json_result(command("tx-block", last_split["digest"]))
            payer = funding["effects"]["gasObject"]["reference"]["objectId"]
            gas = ["--gas", payer]
        publication = json_result(command("test-publish", package, "--build-env", "testnet",
                                          "--pubfile-path", args.work / "publication.toml",
                                          "--gas-budget", "1000000000", *gas))
        published, _, _ = certify(configs, publication)
        package_id, = [item["packageId"] for item in published["objectChanges"] if item["type"] == "published"]
        pool = object_id(published, "Pool")
        inventory = object_id(published, "Inventory")
        if args.sui_driver:
            from sui_load import drive

            config = {"output": str(args.work), "pool": pool, "inventory": inventory, "package": package_id,
                      "owner": owner, "keystore": str(fixture / "benchmark.keystore"), "gas": payer,
                      "positions": args.positions, "amount": 10, "minimum": 1,
                      "rate": args.rate, "seconds": args.seconds}
            return drive(args, config, lambda result: certify(configs, result), configs)
        opened, _, _ = certify(configs, call(package_id, "open_position", inventory, owner))
        position = object_id(opened, "Position")
        if reserves(pool) != cases["pool"] or reserves(position) != cases["position"]:
            raise ValueError("incorrect Sui initial reserve or position")
        for action in cases["actions"]:
            result = call(package_id, "swap", pool, position, str(action["sell_y"]).lower(),
                          str(action["amount"]), str(action["minimum"]))
            receipt, height, nodes = certify(configs, result)
            status = receipt["effects"]["status"]
            if status["status"] == "success":
                outcome = "applied"
            elif status["status"] == "failure" and "MoveAbort" in status.get("error", ""):
                outcome = "rejected"
            else:
                raise ValueError(f"unexpected Sui swap status {status}")
            rows.append({"label": action["label"], "outcome": outcome, "digest": result["digest"],
                         "checkpoint": height, "replica_checkpoints": nodes, "status": status,
                         "pool": reserves(pool), "position": reserves(position)})

    restart = args.work / "restart"
    restart.mkdir()
    with cluster(sui.with_name("sui-node"), fixture, logs=restart) as configs:
        ready(lambda: common(configs, rows[-1]["checkpoint"]), "Sui recovery at the common checkpoint")
        ready(rpc_ready, "Sui recovered private RPC")
        if (reserves(pool), reserves(position)) != (rows[-1]["pool"], rows[-1]["position"]):
            raise ValueError("reopened Sui reserve state differs from the last transaction")
    return {"chain": "Sui", "validators": 4, "restart": "pass", "package": package_id, "rows": rows}


def aptos_trial(args, cases, data):
    aptos = runpy.run_path(ROOT / "aptos-local.py")
    source = args.seed.resolve() / "swarm"
    fixture = data / "swarm"
    copy_directory(source, fixture)
    for config in fixture.glob("*/node.yaml"):
        config.write_text(config.read_text().replace(str(source), str(fixture)))
    package = args.work / "market"
    shutil.copytree(STUDY / "aptos", package)
    # The pool imports only std::signer. Copy that pinned module unchanged so
    # the compiler need not process unrelated modules from the standard library.
    stdlib = args.work / "move-stdlib"
    (stdlib / "sources").mkdir(parents=True)
    shutil.copyfile(args.framework / "Move.toml", stdlib / "Move.toml")
    shutil.copyfile(args.framework / "sources/signer.move", stdlib / "sources/signer.move")
    key = (fixture / "root_key.bin").read_bytes()
    if len(key) != 33 or key[0] != 32:
        raise ValueError("unexpected Forge Ed25519 test key encoding")
    key_file = data / "test-key.hex"
    key_file.touch(mode=0o600, exist_ok=False)
    key_file.write_text(key[1:].hex())
    publisher = "0xa550c18"
    module = f"{publisher}::market"
    node = ROOT / "artifacts/aptos-bin/aptos-node"
    forge = ROOT / "artifacts/aptos-tools/forge"
    group = aptos["node_group"]()
    rows = []

    @contextmanager
    def validators(logs):
        with aptos["running_swarm"](node, forge, fixture, group, reopen=True, logs=logs) as (targets, _):
            yield targets

    def reserves(target, typename, version=None):
        at = "" if version is None else f"?ledger_version={version}"
        resource = fetch(target, f"/v1/accounts/{publisher}/resource/{quote(module + '::' + typename)}{at}")
        return pair(resource["data"])

    with validators(args.work) as targets:
        primary = targets[0]
        options = ["--url", primary, "--sender-account", publisher, "--private-key-file", key_file,
                   "--encoding", "hex", "--assume-yes", "--gas-unit-price", "100", "--max-gas", "200000"]
        cli([args.aptos_cli, "move", "publish", "--package-dir", package, "--included-artifacts", "none",
             "--named-addresses", f"shared_amm={publisher}", *options])
        if args.aptos_driver:
            from aptos_load import drive

            return drive(args, module, publisher, key_file, targets, aptos["ledger"], fetch, pair)
        cli([args.aptos_cli, "move", "run", "--function-id", f"{module}::open_position", *options])
        if reserves(primary, "Pool") != cases["pool"] or reserves(primary, "Position") != cases["position"]:
            raise ValueError("incorrect Aptos initial reserve or position")
        for action in cases["actions"]:
            sequence = int(fetch(primary, f"/v1/accounts/{publisher}")["sequence_number"])
            first_version = aptos["ledger"](primary) + 1
            arguments = [f"bool:{str(action['sell_y']).lower()}", f"u64:{action['amount']}", f"u64:{action['minimum']}"]
            result = cli([args.aptos_cli, "move", "run", "--function-id", f"{module}::swap", "--args", *arguments,
                          *options], check=False)
            tip = aptos["ledger"](primary)
            if tip - first_version > 4096:
                raise ValueError("Aptos fixture exceeded its bounded transaction search")
            txn = None
            cursor = first_version
            while cursor <= tip and txn is None:
                page = fetch(primary, f"/v1/transactions?start={cursor}&limit=100")
                if not page or int(page[0]["version"]) != cursor:
                    raise ValueError("Aptos transaction page missed the requested version")
                txn = next((item for item in page if "sender" in item and int(item["sender"], 16) == int(publisher, 16) and
                            int(item["sequence_number"]) == sequence), None)
                cursor = int(page[-1]["version"]) + 1
            if txn is None:
                raise ValueError(f"Aptos swap has no committed transaction\n{result.stderr[-2500:]}\n{result.stdout[-2500:]}")
            if txn["payload"]["function"] != f"{module}::swap" or txn["payload"]["arguments"] != [
                action["sell_y"], str(action["amount"]), str(action["minimum"]),
            ]:
                raise ValueError("unexpected Aptos transaction at the swap sequence number")
            if not txn["success"] and not txn["vm_status"].startswith("Move abort"):
                raise ValueError(f"unexpected Aptos swap outcome {txn['vm_status']}")
            version = int(txn["version"])
            ready(lambda: True if min(aptos["ledger"](node) for node in targets) >= version else None,
                  "Aptos swap on all four validators")
            confirmations = [fetch(target, f"/v1/transactions/by_version/{version}") for target in targets]
            if any((item["hash"], item["accumulator_root_hash"]) != (txn["hash"], txn["accumulator_root_hash"])
                   for item in confirmations):
                raise ValueError("Aptos replicas disagree on the swap commitment")
            pools = [reserves(target, "Pool", version) for target in targets]
            positions = [reserves(target, "Position", version) for target in targets]
            if any(state != pools[0] for state in pools) or any(state != positions[0] for state in positions):
                raise ValueError("Aptos replicas disagree on market state")
            rows.append({"label": action["label"], "outcome": "applied" if txn["success"] else "rejected",
                         "version": version, "hash": txn["hash"], "root": txn["accumulator_root_hash"],
                         "vm_status": txn["vm_status"], "pool": pools[0], "position": positions[0]})

    restart = args.work / "restart"
    restart.mkdir()
    with validators(restart) as targets:
        for target in targets:
            if (reserves(target, "Pool"), reserves(target, "Position")) != (rows[-1]["pool"], rows[-1]["position"]):
                raise ValueError("reopened Aptos reserve state differs from the last transaction")
    return {"chain": "Aptos", "validators": 4, "restart": "pass", "package": module, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chain", choices=("sui", "aptos"))
    parser.add_argument("--seed", type=Path, required=True)
    parser.add_argument("--framework", type=Path, required=True)
    parser.add_argument("--aptos-cli", type=Path)
    parser.add_argument("--sui-driver", type=Path, help="enable the paced Sui load arm with this SDK driver")
    parser.add_argument("--aptos-driver", type=Path, help="enable the paced Aptos load arm with this SDK driver")
    parser.add_argument("--aptos-observer", choices=("sdk", "ledger", "rest-ledger"), default="sdk")
    parser.add_argument("--aptos-position-window", type=int, choices=(1, 2), default=1)
    parser.add_argument("--rate", type=int, default=100, help="scheduled swaps per second")
    parser.add_argument("--positions", type=int, default=32, help="funded positions in the paced cohort")
    parser.add_argument("--seconds", type=int, default=180, help="fixed offer window in seconds")
    parser.add_argument("--drain", type=int, default=45, help="observe for this long after the offer")
    parser.add_argument("--work", type=Path, required=True)
    args = parser.parse_args()
    args.framework = args.framework.resolve(strict=True)
    args.work = args.work.resolve()
    if args.chain == "aptos" and args.aptos_cli is None:
        parser.error("the Aptos arm needs --aptos-cli")
    if (args.sui_driver and args.chain != "sui") or (args.aptos_driver and args.chain != "aptos"):
        parser.error("the load driver must match the selected chain")
    load = args.sui_driver or args.aptos_driver
    if load and not 1 <= args.positions <= 256:
        parser.error("the load arm requires 1 to 256 funded positions")
    if load and (min(args.rate, args.seconds, args.drain) < 1 or args.rate * args.seconds > 100_000):
        parser.error("the load arm requires a positive bounded offer and drain")
    if load and args.rate * args.seconds > args.positions * 4000:
        parser.error("the round-robin cohort exceeds its funding of 4,000 swaps per position")
    args.work.mkdir(mode=0o700)
    cases = json.loads((STUDY / "cases.json").read_text())
    trial = sui_trial if args.chain == "sui" else aptos_trial
    with TemporaryDirectory(prefix="stores-", dir=args.work) as directory:
        observation = trial(args, cases, Path(directory))
    if not load:
        verify(cases, observation)
    else:
        source = args.work / "market/sources/market.move"
        bytecode, = (args.work / "market/build").glob("*/bytecode_modules/market.mv")
        observation["identity"] = {"market_source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                                   "market_bytecode_sha256": hashlib.sha256(bytecode.read_bytes()).hexdigest()}
    (args.work / "observation.json").write_text(json.dumps(observation, indent=2) + "\n")


if __name__ == "__main__":
    main()
