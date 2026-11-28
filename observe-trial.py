#!/usr/bin/env python3
"""Sample a running benchmark service without joining the validator CPU budget."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import time


CGROUP = Path("/sys/fs/cgroup")
MEMORY_FIELDS = ("anon", "file", "kernel", "slab", "active_file", "inactive_file")
RSS_FIELDS = ("VmRSS", "VmHWM", "RssAnon", "RssFile")


def service_info(unit):
    output = subprocess.check_output([
        "systemctl", "--user", "show", "-p", "ActiveState", "-p", "MainPID",
        "-p", "Result", "-p", "ControlGroup", "--", unit,
    ], text=True)
    return dict(line.split("=", 1) for line in output.splitlines())


def table(path):
    return {key: int(value) for key, value in (line.split() for line in path.read_text().splitlines())}


def node_rows(group, executable, auxiliary_config):
    validators = []
    auxiliary = []
    for pid in (group / "cgroup.procs").read_text().splitlines():
        proc = Path("/proc") / pid
        try:
            if not (proc / "exe").samefile(executable):
                continue
            fields = (proc / "stat").read_text().rpartition(") ")[2].split()
            status = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines() if ":" in line)
            nodes = validators
            if auxiliary_config is not None:
                arguments = (proc / "cmdline").read_bytes().split(b"\0")
                for flag, value in zip(arguments, arguments[1:]):
                    if flag == b"--config-path" and Path(os.fsdecode(value)).name == auxiliary_config:
                        nodes = auxiliary
                        break
            nodes.append({
                "pid": int(pid),
                "start_ticks": int(fields[19]),
                "user_ticks": int(fields[11]),
                "system_ticks": int(fields[12]),
                "rss_bytes": {name: int(status[name].split()[0]) * 1024 for name in RSS_FIELDS if name in status},
            })
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    validators.sort(key=lambda row: row["pid"])
    auxiliary.sort(key=lambda row: row["pid"])
    return validators, auxiliary


def sample(group, executable, auxiliary_config=None):
    memory = table(group / "memory.stat")
    io_stats = group / "io.stat"
    devices = None
    if io_stats.is_file():
        devices = {}
        for line in io_stats.read_text().splitlines():
            device, *counters = line.split()
            devices[device] = {key: int(value) for key, value in (field.split("=", 1) for field in counters)}
    validators, auxiliary = node_rows(group, executable, auxiliary_config)
    result = {
        "kind": "sample",
        "wall_time_ns": time.time_ns(),
        "monotonic_time_ns": time.monotonic_ns(),
        "memory_current_bytes": int((group / "memory.current").read_text()),
        "memory_peak_bytes": int((group / "memory.peak").read_text()),
        "memory_stat_bytes": {key: memory[key] for key in MEMORY_FIELDS if key in memory},
        "memory_events": table(group / "memory.events"),
        "cpu_stat": table(group / "cpu.stat"),
        "device_io_stat": devices,
        "validators": validators,
    }
    if auxiliary_config is not None:
        result["auxiliary_nodes"] = auxiliary
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unit")
    parser.add_argument("--node", type=Path, required=True)
    parser.add_argument("--auxiliary-config", help="basename of the --config-path for an auxiliary read node")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    node = args.node.resolve(strict=True)
    with args.output.open("x", buffering=1) as output:
        print(json.dumps({"kind": "observer", "clock_ticks_per_second": os.sysconf("SC_CLK_TCK"),
                          "cpu_affinity": sorted(os.sched_getaffinity(0))}), file=output)
        while True:
            info = service_info(args.unit)
            if info["ActiveState"] in {"failed", "inactive"}:
                print(json.dumps({"kind": "terminal", "state": info["ActiveState"], "result": info["Result"]}),
                      file=output)
                break
            if info["ControlGroup"]:
                group = (CGROUP / info["ControlGroup"].lstrip("/")).resolve()
                if not group.is_relative_to(CGROUP):
                    raise ValueError("unexpected systemd cgroup path")
                try:
                    print(json.dumps(sample(group, node, args.auxiliary_config)), file=output)
                except FileNotFoundError:
                    pass  # The service can terminate between the state and counter reads.
            time.sleep(1)


if __name__ == "__main__":
    main()
