# Stem, Sui and Aptos on one host

## What the comparison measures

Each arm runs four independent validator processes on the same Ryzen 9 7950X3D with equal voting power. Start from 1.44 million live application objects and state the exact shape, ownership and byte footprint for each chain. Use fresh copies of the same per-chain funded fixture across repeats. Commit data and keep the normal durable-write configuration. Record the genesis digest, all binary digests, runtime settings, and initial and final disk usage for each run.

Give the validators logical CPUs `2-7,10-15,18-23,26-31` and the transaction driver `0-1,16-17`. Reserve `8-9,24-25` for collection. Keep the same CPU placement pattern across both CCDs. Enforce a total 24 GiB memory budget without swap. Place any required full node, faucet or execution proxy inside the arm's budget. Stop seeding and funding work before the measurement window. Match the NVMe, filesystem and peer topology.

## Workload order

| Workload | Required equivalence |
| --- | --- |
| Independent payments | One authorized transfer per transaction with independent spendable state. The primary Sui run includes certified checkpoint visibility on all four validators. |
| Shared-state contention | One pool with identical reserve and swap behavior, fees and minimum output semantics. A shared counter can diagnose serialization under contention. |
| Independent markets | Use 1, 4, 16, 64 and 256 identical pools. Match arrival distribution, operation mix and accounts or objects in use. |
| Composed constraints | One matching multi-asset conservation, limit and authorization scenario. Include contract costs and equivalent rejection outcomes. |

Record offered, actual sent, admitted, rejected and pending separately. Offer 1K, 2K, 4K, 6K, 8K, 12K and 20K transactions per second with 180-second measurement windows. Run 600-second confirmations around the sustainable boundary. Use at least three repeats per key point and vary chain order to expose host and SSD drift. Use the same counting window regardless of drain. Retain accepted transaction counts, queue drift, drain completion, rejection rate and transaction latency populations.

Distinguish finalized transactions, executed success or failure, business operations, visibility on all replicas and persisted state after reopen. For Sui record PTB commands independently of transactions. For Aptos record full cluster results from Forge/Emitter independently of Block-STM execution-only tests. Collect p99 at 4K offers/s, confirmed throughput at 20K offers/s, CPU seconds per 10,000 verified transactions, peak RSS by replica, and physical disk writes per transaction. A shared NVMe requires run-isolated device counters or explicit attribution to the arm's cgroup. Record missing, pending or unverified observations alongside completed work.

## Source pins

The current research manifest pins the Stem Native V1 source and official upstream releases. Fetch the releases over HTTPS and verify the asset digests before extracting. Keep build and database scratch outside the tracked repository and run `cargo clean --target-dir <study-target>` after copying any binaries used in evidence.

- Stem uses its [external driver and independent replay](https://github.com/a19q3/stem/blob/a960b6d8340c80073e30f8b1be0c738b3e64349b/research/storage/external/README.md) with [the Native V1 profile](https://github.com/a19q3/stem/blob/a960b6d8340c80073e30f8b1be0c738b3e64349b/research/storage/native-residency-integration/README.md). Historical Stem reports use their own measurement windows.
- Sui uses `sui-node` and official `stress` from the same commit. Use transfer and shared-counter scenarios for startup checks. The one-shot genesis allocation hit the transaction's new-ID bound. Use regular finalized split and transfer transactions to fund a larger fixture and verify the resulting object inventory before driving load. [Release](https://github.com/MystenLabs/sui/releases/tag/mainnet-v1.84.2) · [Benchmark crate](https://github.com/MystenLabs/sui/tree/fdbc1e0e2ed8626677abc33ce00afa1f23cdfe98/crates/sui-benchmark)
- Aptos uses its released node binary, Forge and Transaction Emitter built from the same locked source revision. Forge local mode supports the four-validator count and physical CPU affinity. Track the actual validator processes and pinned binary separately from the parent Forge process. [Release](https://github.com/aptos-labs/aptos-core/releases/tag/aptos-node-v1.50.1) · [Forge CLI](https://github.com/aptos-labs/aptos-core/tree/d7852a260780ff32200e7557895a43fe9f9e5918/testsuite/forge-cli) · [Emitter](https://github.com/aptos-labs/aptos-core/tree/d7852a260780ff32200e7557895a43fe9f9e5918/crates/transaction-emitter)

Sui's four-validator small-state transfer and shared-counter runs exercised checkpoint visibility and one validator's disk reopen. Aptos's released node came up and served local REST. The original trial files are currently unavailable. These observations establish no matched performance point. A million-object dataset, full Aptos four-node trial and matched sustained throughput remain to be measured.
