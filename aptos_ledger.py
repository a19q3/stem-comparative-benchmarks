"""Count the pinned Aptos coin-transfer workload on all four validators."""

from collections import Counter
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import re
from threading import Event, Thread
import time
from urllib.request import urlopen


@contextmanager
def sample_ledger(targets, ledger, path):
    stopped = Event()
    errors = []

    def sample():
        try:
            with path.open("x", buffering=1) as trace:
                while not stopped.is_set():
                    start = time.time_ns()
                    versions = [ledger(target) for target in targets]
                    trace.write(json.dumps({"wall_time_ns": start, "ledger_versions": versions,
                                            "visibility_completed_wall_time_ns": time.time_ns()}) + "\n")
                    stopped.wait(1)
        except (OSError, ValueError) as error:
            errors.append(error)

    worker = Thread(target=sample)
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        worker.join()
    if errors:
        raise RuntimeError("incomplete Aptos visibility capture") from errors[0]


def emitter_start(log):
    events = re.findall(r"^\[(\S+) INFO\s+aptos_transaction_emitter_lib::emitter\] Starting emitting txns for ",
                        log.read_text(), re.MULTILINE)
    if len(events) != 1:
        raise ValueError("expected exactly one Aptos Emitter timing event")
    return int(datetime.fromisoformat(events[0]).timestamp()) * 1_000_000_000


def checkpoint_counts(target, first, boundaries, start, trace_path):
    counts = Counter()
    results = []
    cursor = first
    with trace_path.open("x") as trace:
        for boundary in boundaries:
            while cursor <= boundary:
                limit = min(100, boundary - cursor + 1)
                with urlopen(f"{target}/v1/transactions?start={cursor}&limit={limit}", timeout=15) as response:
                    page = json.load(response)
                if not 1 <= len(page) <= limit:
                    raise ValueError(f"Aptos ledger page missing version {cursor}")
                current = Counter()
                digests = hashlib.sha256()
                for version, transaction in enumerate(page, cursor):
                    if int(transaction["version"]) != version:
                        raise ValueError(f"Aptos ledger page is not contiguous at version {version}")
                    payload = transaction.get("payload", {})
                    payment = (transaction["type"] == "user_transaction" and
                               payload.get("function") == "0x1::coin::transfer" and
                               payload.get("type_arguments") == ["0x1::aptos_coin::AptosCoin"])
                    if not payment or int(transaction["timestamp"]) * 1_000 < start:
                        current["other_ledger_entries"] += 1
                        continue
                    category = "payments_ok" if transaction["success"] else "payments_failed"
                    current[category] += 1
                    if int(transaction["timestamp"]) * 1_000 < start + 1_000_000_000:
                        current[f"start_second_{category}"] += 1
                    if transaction["success"]:
                        digests.update(transaction["hash"].encode("ascii") + b"\n")
                counts.update(current)
                trace.write(json.dumps({"first_version": cursor, "last_version": cursor + len(page) - 1,
                                        "counts": dict(current),
                                        "successful_payment_digests_sha256": digests.hexdigest()}) + "\n")
                cursor += len(page)
            results.append(dict(counts))
    return results


def common_transaction(targets, version):
    identities = set()
    for target in targets:
        with urlopen(f"{target}/v1/transactions/by_version/{version}", timeout=15) as response:
            transaction = json.load(response)
        if int(transaction["version"]) != version:
            raise ValueError(f"Aptos validator returned a different version for {version}")
        identities.add((transaction["hash"], transaction["accumulator_root_hash"]))
    if len(identities) != 1:
        raise ValueError(f"Aptos validators disagree on ledger version {version}")
    digest, root = identities.pop()
    return {"transaction_hash": digest, "accumulator_root_hash": root}


def audit_ledger(output, targets, before, after, seconds):
    start = emitter_start(output / "emitter.log")
    end = start + seconds * 1_000_000_000
    # The released Emitter logs only whole seconds for the start event.
    end_latest = end + 1_000_000_000
    with (output / "active-ledger.jsonl").open() as trace:
        samples = list(map(json.loads, trace))
    lower = [row for row in samples if row["visibility_completed_wall_time_ns"] <= end][-1]
    upper = next(row for row in samples if row["wall_time_ns"] >= end_latest)
    lo, hi = (min(row["ledger_versions"]) for row in (lower, upper))
    first, final = min(before) + 1, min(after)
    if not first <= lo <= hi <= final:
        raise ValueError("inconsistent Aptos ledger visibility bounds")
    commitments = {version: common_transaction(targets, version) for version in sorted({lo, hi, final})}
    low, high, drained = checkpoint_counts(targets[0], first, [lo, hi, final], start, output / "ledger-pages.jsonl")
    return {
        "start_wall_time_ns_lower": start, "start_wall_time_ns_upper": start + 1_000_000_000,
        "end_wall_time_ns_lower": end, "end_wall_time_ns_upper": end_latest, "configured_window_seconds": seconds,
        "lower_sample_lead_seconds": (end - lower["visibility_completed_wall_time_ns"]) / 1e9,
        "upper_sample_lag_seconds": (upper["wall_time_ns"] - end_latest) / 1e9,
        "final_ledger_version_lower": lo, "final_ledger_version_upper": hi,
        "common_counts_at_end_lower": low, "common_counts_at_end_upper": high,
        "successful_payments_per_second_lower": (low.get("payments_ok", 0) - low.get("start_second_payments_ok", 0)) / seconds,
        "successful_payments_per_second_upper": high.get("payments_ok", 0) / seconds,
        "common_version_after_drain": final, "common_counts_after_drain": drained,
        "ledger_boundary_commitments": commitments,
    }
