#!/usr/bin/env python3
"""Run a pinned Aptos node with Forge's genesis peers on isolated loopback."""

import json
import os
from pathlib import Path
import re
import sys


def validator_port(config):
    _, section = config.read_text().split("\nvalidator_network:\n", 1)
    return re.search(r"^  listen_address: /ip4/(?:0\.0\.0\.0|127\.0\.0\.1)/tcp/(\d+)", section, re.M)[1]


def configure(path):
    """Keep the signed committee and its public Noise keys from Forge."""
    root = path.parent.parent
    seeds = {}
    for identity in sorted(root.glob("*/public-identity.yaml")):
        if identity.parent == path.parent:
            continue
        text = identity.read_text()
        peer = re.search(r"^account_address: (?:0x)?([0-9a-f]{64})$", text, re.M)[1]
        key = re.search(r"^validator_network_public_key: ['\"]?(0x[0-9a-fA-F]{64})", text, re.M)[1]
        port = validator_port(identity.parent / "node.yaml")
        address = f"/ip4/127.0.0.1/tcp/{port}/noise-ik/{key}/handshake/0"
        seeds[f"0x{peer}"] = {"addresses": [address], "keys": [key], "role": "Validator"}
    if len(seeds) != 3:
        raise ValueError("expected the other three Forge validators")
    base, section = path.read_text().split("\nvalidator_network:\n", 1)
    if "  discovery_method: onchain\n" not in section or "  seeds: {}\n" not in section:
        raise ValueError("expected a fresh Forge validator network template")
    section = section.replace("  discovery_method: onchain\n", "  discovery_method: none\n", 1)
    section = section.replace("  seeds: {}\n", "  seeds: " + json.dumps(seeds) + "\n", 1)
    temporary = path.with_suffix(".loopback.yaml")
    temporary.write_text(base + "\nvalidator_network:\n" + section)
    temporary.replace(path)


def main():
    node = os.environ["STEM_BENCHMARK_APTOS_NODE"]
    args = sys.argv[1:]
    if "-f" in args:
        configure(Path(args[args.index("-f") + 1]).resolve())
    os.execv(node, [node, *args])


if __name__ == "__main__":
    main()
