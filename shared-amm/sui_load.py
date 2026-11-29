"""Run and independently reconcile the signed Sui shared-pool cohort."""

import json
import subprocess

from amm_load import audit, measure
from sui_checkpoints import MASK, checkpoint_client
from sui_seed import DRIVER_CPUS, last_checkpoint


def drive(args, config, certify, configs):
    def funded(setup):
        _, _, nodes = certify(setup)
        return min(nodes)

    def sample():
        return [last_checkpoint(item) for item in configs]

    _, initial, driver, rows = measure(args, config, args.sui_driver, funded, sample)
    settings = args.work / "driver-config.json"
    subprocess.run(["taskset", "-c", DRIVER_CPUS, "node", args.sui_driver, "state", settings],
                   timeout=20, check=True)
    observed = json.loads((args.work / "reserve-read.json").read_text())

    def ledger(cohort, start, final):
        return scan(config, cohort, start, final, args.work / "ledger.jsonl")

    return audit("Sui", config, driver, rows, initial, observed, ledger)


def scan(config, cohort, initial, final, trace_path):
    seen = {}
    with checkpoint_client("127.0.0.1:9000") as (request, fetch), trace_path.open("x") as trace:
        prior = None
        for index in range(initial, final + 1):
            query = request(sequence_number=index)
            query.read_mask.paths.extend(MASK if prior is not None else ["summary"])
            checkpoint = fetch(query, timeout=20).checkpoint
            summary = checkpoint.summary
            if summary.sequence_number != index or not summary.digest:
                raise ValueError(f"unexpected checkpoint at {index}")
            if prior is not None:
                size = summary.total_network_transactions - prior.total_network_transactions
                if summary.previous_digest != prior.digest or len(checkpoint.transactions) != size or len(checkpoint.contents.transactions) != size:
                    raise ValueError(f"checkpoint {index} does not extend the scanned ledger")
                for transaction, entry in zip(checkpoint.transactions, checkpoint.contents.transactions, strict=True):
                    digest = transaction.digest
                    if digest != entry.transaction:
                        raise ValueError(f"incorrect transaction order at checkpoint {index}")
                    if digest not in cohort:
                        continue
                    if digest in seen:
                        raise ValueError("a signed swap appears twice on the ledger")
                    commands = transaction.transaction.kind.programmable_transaction.commands
                    if (len(commands) != 1 or not commands[0].HasField("move_call") or
                        (commands[0].move_call.module, commands[0].move_call.function) != ("market", "swap") or
                        int(commands[0].move_call.package, 16) != int(config["package"], 16)):
                        raise ValueError("signed cohort contains a different Move call")
                    status = transaction.effects.status
                    if not status.HasField("success"):
                        raise ValueError("swap receipt is missing its execution status")
                    row = {"watermark": index, "outcome": "applied" if status.success else "rejected",
                           "slot": cohort[digest]["slot"], "digest": digest}
                    seen[digest] = row
                    trace.write(json.dumps(row) + "\n")
            prior = summary
    return seen
