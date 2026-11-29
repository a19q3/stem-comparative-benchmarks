"""Replay the common bounded, zero-pool-fee AMM workload."""

import argparse
import json
import lzma
from pathlib import Path


MAX_BALANCE = 2**64 - 1


def replay(fixture):
    pool = fixture["pool"].copy()
    position = fixture["position"].copy()
    supply = [reserve + balance for reserve, balance in zip(pool, position, strict=True)]
    results = []
    for action in fixture["actions"]:
        sell = int(action["sell_y"])
        buy = 1 - sell
        amount, minimum = action["amount"], action["minimum"]
        if not all(0 <= value <= MAX_BALANCE for value in (amount, minimum)):
            raise ValueError("workload arguments must fit u64")
        candidate = pool[sell] + amount
        # Preserve the constant product by rounding the remaining reserve up.
        outcome = "rejected"
        if amount and min(pool) > 0 and position[sell] >= amount and candidate <= MAX_BALANCE:
            product = pool[sell] * pool[buy]
            remainder = (product + candidate - 1) // candidate
            received = pool[buy] - remainder
            if received > 0 and received >= minimum and position[buy] + received <= MAX_BALANCE:
                pool[sell], pool[buy] = candidate, remainder
                position[sell] -= amount
                position[buy] += received
                outcome = "applied"
        if [reserve + balance for reserve, balance in zip(pool, position, strict=True)] != supply:
            raise AssertionError("fixture lost asset conservation")
        results.append({"label": action["label"], "outcome": outcome, "pool": pool.copy(), "position": position.copy()})
    return results


def verify(fixture, observation):
    expected = replay(fixture)
    observed = [
        {name: row[name] for name in ("label", "outcome", "pool", "position")}
        for row in observation["rows"]
    ]
    if observed != expected:
        for index, (model, result) in enumerate(zip(expected, observed), 1):
            if model != result:
                raise ValueError(f"AMM mismatch at action {index}: expected {model}, observed {result}")
        raise ValueError(f"expected {len(expected)} AMM actions, observed {len(observed)}")
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path(__file__).with_name("cases.json"))
    parser.add_argument("observations", type=Path, nargs="*")
    args = parser.parse_args()
    fixture = json.loads(args.cases.read_text())
    if not args.observations:
        print(json.dumps(replay(fixture), indent=2))
    for path in args.observations:
        data = lzma.decompress(path.read_bytes()) if path.suffix == ".xz" else path.read_bytes()
        rows = verify(fixture, json.loads(data))
        print(f"{path}: verified {len(rows)} execution outcomes and reserves")


if __name__ == "__main__":
    main()
