"""Run and independently reconcile the signed Aptos shared-pool cohort."""

import json
from urllib.parse import quote

from amm_load import audit, measure
from aptos_ledger import common_transaction
from sui_seed import ready


def drive(args, module, publisher, key_file, validators, ledger, fetch, pair):
    target = validators[0]
    config = {"output": str(args.work), "module": module, "publisher": publisher,
              "key_file": str(key_file), "fullnode": target + "/v1", "positions": args.positions,
              "amount": 10, "minimum": 1, "rate": args.rate, "seconds": args.seconds,
              "response_mode": args.aptos_observer, "position_window": args.aptos_position_window}

    def sample():
        return [ledger(node) for node in validators]

    def funded(setup):
        return ready(lambda: setup["initial"] if min(sample()) >= setup["initial"] else None,
                     "funded balances on all Aptos validators")

    setup, initial, driver, samples = measure(args, config, args.aptos_driver, funded, sample)
    final = min(samples[-1]["replicas"])

    def balance(node, owner, type_name):
        resource = quote(f"{module}::{type_name}")
        value = fetch(node, f"/v1/accounts/{owner}/resource/{resource}?ledger_version={final}")
        return pair(value["data"])

    states = [{"pool": balance(node, publisher, "Pool"),
               "positions": [balance(node, owner, "Position") for owner in setup["addresses"]]}
              for node in validators]
    if any(state != states[0] for state in states):
        raise ValueError("Aptos reserve state differs across the four replicas")

    def checked_ledger(cohort, start, end):
        return scan(config, fetch, target, setup["addresses"], cohort, start, end, args.work / "ledger.jsonl")

    report = audit("Aptos", config, driver, samples, initial, states[0], checked_ledger)
    report["completion_observer"] = args.aptos_observer
    report["position_window"] = args.aptos_position_window
    report["ledger_boundary_commitments"] = {
        height: common_transaction(validators, height)
        for height in sorted({*report["common_watermark_bounds"], final})
    }
    return report


def scan(config, fetch, target, addresses, cohort, initial, final, trace_path):
    seen = {}
    cursor = initial + 1
    with trace_path.open("x") as trace:
        while cursor <= final:
            limit = min(100, final - cursor + 1)
            page = fetch(target, f"/v1/transactions?start={cursor}&limit={limit}")
            if not 1 <= len(page) <= limit:
                raise ValueError(f"missing Aptos ledger data at {cursor}")
            for transaction in page:
                if int(transaction["version"]) != cursor:
                    raise ValueError(f"Aptos ledger is not contiguous at {cursor}")
                digest = transaction["hash"]
                if digest in cohort:
                    if digest in seen:
                        raise ValueError("signed Aptos swap appears twice in the ledger")
                    slot = cohort[digest]["slot"]
                    payload = transaction["payload"]
                    expected = [False, str(config["amount"]), str(config["minimum"])]
                    if (int(transaction["sender"], 16) != int(addresses[slot], 16) or
                        payload["function"] != config["module"] + "::swap" or payload["arguments"] != expected):
                        raise ValueError("ledger transaction differs from the expected signed swap")
                    row = {"watermark": cursor, "outcome": "applied" if transaction["success"] else "rejected",
                           "slot": slot, "digest": digest}
                    trace.write(json.dumps(row) + "\n")
                    seen[digest] = row
                cursor += 1
    return seen
