"""Reconcile Sui checkpoint transactions with four execution watermarks."""

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import re

import grpc
from google.protobuf import descriptor_pool, message_factory
from grpc_reflection.v1alpha.proto_reflection_descriptor_database import ProtoReflectionDescriptorDatabase


LEDGER = "sui.rpc.v2.LedgerService"
MASK = [
    "summary.sequence_number", "summary.timestamp", "summary.digest", "summary.previous_digest",
    "summary.total_network_transactions", "transactions.digest", "transactions.effects.status.success",
    "transactions.transaction.kind", "contents.transactions.transaction",
]


def benchmark_start(log):
    starts = re.findall(r"^(\S+).*Starting benchmark!", log.read_text(), re.MULTILINE)
    if len(starts) != 1:
        raise ValueError("expected one explicit Sui clock start in the driver log")
    start = datetime.fromisoformat(starts[0]).astimezone(timezone.utc)
    return int(start.timestamp() * 1_000_000) * 1_000


def common_checkpoint(validators):
    if len(validators) != 4:
        raise ValueError("expected execution watermarks from four Sui validators")
    return min(node["last_executed_checkpoint"] for node in validators)


def classify(transaction):
    kind = transaction.transaction.kind
    if not kind.HasField("kind"):
        raise ValueError("checkpoint transaction is missing its kind")
    if not kind.HasField("programmable_transaction"):
        return "system", None
    ptb = kind.programmable_transaction
    if len(ptb.commands) != 1:
        return "other_programmable", None
    command = ptb.commands[0]
    counter = None
    if command.HasField("transfer_objects") and len(command.transfer_objects.objects) == 1:
        operation = "payments"
    elif command.HasField("move_call") and (command.move_call.module, command.move_call.function) == ("counter", "increment"):
        inputs = [item for item in ptb.inputs if item.kind == item.SHARED and item.mutable]
        if len(inputs) != 1 or not inputs[0].object_id:
            raise ValueError("counter increment lacks its single mutable shared input")
        counter = inputs[0].object_id
        operation = "counter_increments"
    else:
        return "other_programmable", None
    status = transaction.effects.status
    if not status.HasField("success"):
        raise ValueError(f"{operation} transaction is missing its execution status")
    return f"{operation}_{'ok' if status.success else 'failed'}", counter


@contextmanager
def checkpoint_client(endpoint):
    with grpc.insecure_channel(endpoint, options=[("grpc.max_receive_message_length", 32 * 1024**2)]) as channel:
        pool = descriptor_pool.DescriptorPool(ProtoReflectionDescriptorDatabase(channel))
        method = pool.FindServiceByName(LEDGER).methods_by_name["GetCheckpoint"]
        request = message_factory.GetMessageClass(method.input_type)
        response = message_factory.GetMessageClass(method.output_type)
        get_checkpoint = channel.unary_unary(
            f"/{LEDGER}/{method.name}", request_serializer=request.SerializeToString,
            response_deserializer=response.FromString,
        )
        yield request, get_checkpoint


def scan_checkpoints(endpoint, lower, upper, path):
    with checkpoint_client(endpoint) as (request, get_checkpoint):
        prior = None
        with path.open("x") as trace:
            for sequence in range(lower, upper + 1):
                query = request(sequence_number=sequence)
                query.read_mask.paths.extend(MASK if prior is not None else ["summary"])
                checkpoint = get_checkpoint(query, timeout=20).checkpoint
                summary = checkpoint.summary
                if not summary.HasField("sequence_number") or summary.sequence_number != sequence or not summary.digest:
                    raise ValueError(f"incorrect checkpoint summary for sequence {sequence}")
                timestamp_ns = summary.timestamp.seconds * 1_000_000_000 + summary.timestamp.nanos
                if not timestamp_ns or not summary.HasField("total_network_transactions"):
                    raise ValueError(f"incomplete checkpoint summary for sequence {sequence}")
                counts = Counter()
                payment_digests = hashlib.sha256()
                counter_digests = hashlib.sha256()
                counter_ids = set()
                if prior is not None:
                    if summary.previous_digest != prior["digest"] or timestamp_ns < prior["timestamp_ns"]:
                        raise ValueError(f"checkpoint {sequence} does not extend the preceding summary")
                    total = summary.total_network_transactions - prior["total_network_transactions"]
                    if len(checkpoint.transactions) != total or len(checkpoint.contents.transactions) != total:
                        raise ValueError(f"incomplete transaction population for checkpoint {sequence}")
                    for executed, entry in zip(checkpoint.transactions, checkpoint.contents.transactions):
                        if not executed.digest or executed.digest != entry.transaction:
                            raise ValueError(f"transaction order mismatch in checkpoint {sequence}")
                        category, counter = classify(executed)
                        counts[category] += 1
                        if category == "payments_ok":
                            payment_digests.update(executed.digest.encode("ascii") + b"\n")
                        if counter is not None:
                            counter_ids.add(counter)
                        if category == "counter_increments_ok":
                            counter_digests.update(executed.digest.encode("ascii") + b"\n")
                prior = {"sequence_number": sequence, "digest": summary.digest, "timestamp_ns": timestamp_ns,
                         "total_network_transactions": summary.total_network_transactions, "counts": dict(counts),
                         "successful_payment_digests_sha256": payment_digests.hexdigest(),
                         "successful_counter_digests_sha256": counter_digests.hexdigest(),
                         "counter_ids": sorted(counter_ids)}
                trace.write(json.dumps(prior) + "\n")


def summarize_audit(trace, visibility, start, seconds, workload="payments"):
    end = start + seconds * 1_000_000_000
    # The last sample before the boundary proves a lower bound. At least one
    # validator is sampled before its end time, so use the start of the first
    # entirely post-boundary sample for the upper bound.
    before = [row for row in visibility if row["visibility_completed_wall_time_ns"] <= end]
    after = [row for row in visibility if row["wall_time_ns"] >= end]
    if not before or not after:
        raise ValueError("no four-validator visibility samples bracket the offer deadline")
    lo = common_checkpoint(before[-1]["validators"])
    hi = common_checkpoint(after[0]["validators"])
    if hi < lo or hi > trace[-1]["sequence_number"]:
        raise ValueError("inconsistent checkpoint watermarks across the end of the offer")
    if trace[0]["timestamp_ns"] >= start:
        raise ValueError("checkpoint scan lacks a pre-offer ledger baseline")

    def count(limit):
        result = Counter()
        for row in trace:
            if row["sequence_number"] <= limit and row["timestamp_ns"] >= start:
                result.update(row["counts"])
        return dict(result)

    low, high = count(lo), count(hi)
    if workload == "counter_increments":
        counter_ids = sorted({key for row in trace if row["timestamp_ns"] >= start for key in row["counter_ids"]})
        if len(counter_ids) != 1:
            raise ValueError("shared-counter run must use exactly one mutable counter object")
    else:
        counter_ids = []
    successful = f"{workload}_ok"
    return {
        "workload_operation": workload, "counter_ids": counter_ids,
        "start_wall_time_ns": start, "configured_window_seconds": seconds, "end_wall_time_ns": end,
        "lower_sample_lead_seconds": (end - before[-1]["visibility_completed_wall_time_ns"]) / 1e9,
        "upper_sample_lag_seconds": (after[0]["wall_time_ns"] - end) / 1e9,
        "common_checkpoint_at_end_lower": lo, "common_checkpoint_at_end_upper": hi,
        "checkpoint_counts_at_end_lower": low, "checkpoint_counts_at_end_upper": high,
        "successful_operations_per_second_lower": low.get(successful, 0) / seconds,
        "successful_operations_per_second_upper": high.get(successful, 0) / seconds,
        "checkpoint_after_drain": trace[-1]["sequence_number"],
        "checkpoint_counts_after_drain": count(trace[-1]["sequence_number"]),
    }
