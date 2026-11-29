# Stem, Sui and Aptos on one host

## First comparison on the fixed window

The payment observations below count successful transactions visible on
all four validators within a 180-second offer window. They use one
workstation, four equal-weight validators per network and a 24 GiB
limit per run. The Sui budget includes its read fullnode.

| Configured offers/s | Stem | Sui | Aptos |
| ---: | ---: | ---: | ---: |
| 2,000 | 1,993.20 | 1,918.60–1,928.47 | 1,976.35–2,000.33 |
| 4,000 | 3,986.76 | 2,293.37–2,315.82 | 24 GiB limit reached in two attempts |

The configured offer rates describe each driver. At 4,000/s Stem issued
720,000 requests, while Sui reached its 20,000 in-flight cap. The active
working sets and native transaction shapes differ. Report these as
observations on the pinned configurations and driver settings. Key
points still need repetitions, a 600-second sustainability test and a
matched shared-reserve AMM comparison. The separate one-counter Sui
diagnostic used a 1,000/s target.
[Stem 2K](evidence/stem-payments-2000-a1.json) ·
[Sui 2K](evidence/sui-audit-payments-2000-a1.json) ·
[Aptos 2K](evidence/aptos-audit-payments-2000-a1.json) ·
[Stem 4K](evidence/stem-payments-4000-a1.json) ·
[Sui 4K](evidence/sui-audit-payments-4000-a1.json) ·
[Aptos 4K repeat](evidence/aptos-payments-4000-a2-oom.json)

## What the comparison measures

Each arm runs four independent validator processes on the same Ryzen 9 7950X3D with equal voting power. Start from 1.44 million live application objects and state the exact shape, ownership and byte footprint for each chain. Use fresh copies of the same per-chain funded fixture across repeats. Commit data and keep the normal durable-write configuration. Record the genesis digest, all binary digests, runtime settings, and initial and final disk usage for each run.

Give the validators logical CPUs `2-7,10-15,18-23,26-31` and the transaction driver `0-1,16-17`. Reserve `8-9,24-25` for collection. Keep the same CPU placement pattern across both CCDs. Enforce a total 24 GiB memory budget without swap. Place any required full node, faucet or execution proxy inside the arm's budget. Stop seeding and funding work before the measurement window. Use the same filesystem and peer topology. This host uses a Btrfs volume spanning two NVMe SSDs. The placement of individual data extents can differ between copied fixture databases, so compare elapsed time on the shared volume and keep physical disk attribution separate. [Recorded host and resource budget](evidence/host-budget.json)

Use the reserved CPUs for the resource observer and enable systemd
`IOAccounting=yes` when collecting device counters. The observer ties
validator process counters to the pinned executable. Device counters
are byte counts reported for the whole cgroup. Compare exact captured
intervals and keep them distinct from driver-derived throughput.

```sh
taskset -c 8-9,24-25 python3 observe-trial.py NAMED_BENCHMARK_UNIT \
  --node /path/to/pinned-node-executable --output /path/to/resource-trace.jsonl
```

For the Sui arm, pass `--auxiliary-config fullnode.yaml` to record the
read fullnode separately from the four validators. Its CPU, memory and
I/O are still included in the service's cgroup totals.

## Workload order

| Workload | Required equivalence |
| --- | --- |
| Independent payments | One authorized transfer per transaction with independent spendable state. The primary Sui run includes certified checkpoint visibility on all four validators. |
| Shared-state contention | One pool with identical reserve and swap behavior, fees and minimum output semantics. A shared counter can diagnose serialization under contention. |
| Independent markets | Use 1, 4, 16, 64 and 256 identical pools. Match arrival distribution, operation mix and accounts or objects in use. |
| Composed constraints | One matching multi-asset conservation, limit and authorization scenario. Include contract costs and equivalent rejection outcomes. |

The shared-reserve AMM passed the same nine ordered actions across all
three networks, including five committed rejections with unchanged
reserves. The paced single-pool trials use those same swap semantics
at 100, 250 and 500 scheduled swaps/s. The 500/s trial uses 256 funded
positions and measures actual dispatch and common executions separately.
[AMM conformance](shared-amm/README.md) · [Paced AMM load](shared-amm/LOAD.md)

Record offered, actual sent, admitted, rejected and pending separately. Offer 1K, 2K, 4K, 6K, 8K, 12K and 20K transactions per second with 180-second measurement windows. Run 600-second confirmations around the sustainable boundary. Use at least three repeats per key point and vary chain order to expose host and SSD drift. Use the same counting window regardless of drain. Retain accepted transaction counts, queue drift, drain completion, rejection rate and transaction latency populations.

Distinguish finalized transactions, executed success or failure, business operations, visibility on all replicas and persisted state after reopen. For Sui record PTB commands independently of transactions. For Aptos record full cluster results from Forge/Emitter independently of Block-STM execution-only tests. Collect p99 at 4K offers/s, confirmed throughput at 20K offers/s, CPU seconds per 10,000 verified transactions, peak RSS by replica, and physical disk writes per transaction. A shared NVMe requires run-isolated device counters or explicit attribution to the arm's cgroup. Record missing, pending or unverified observations alongside completed work.

The current Sui payments driver leaves the 1.44 million seeded objects
as background state. It creates its own transfer objects and gas coins
and reuses each payload after a successful response. At 8,000/s and
20,000/s targets with an in-flight ratio of five, it configures 40,000
and 100,000 transfer payloads, respectively. The Stem arm consumes
independent prefunded Live Cells. Match the active state footprint and
access pattern in addition to the initial state scale before interpreting
cross-chain differences in CPU or disk work as protocol differences.
[Pinned Sui payload construction and reuse](https://github.com/MystenLabs/sui/blob/fdbc1e0e2ed8626677abc33ce00afa1f23cdfe98/crates/sui-benchmark/src/workloads/transfer_object.rs#L38-L125)

## Source pins

The current research manifest pins the Stem Native V1 source and official upstream releases. Fetch the releases over HTTPS and verify the asset digests before extracting. Keep build and database scratch outside the tracked repository and run `cargo clean --target-dir <study-target>` after copying any binaries used in evidence.

- Stem uses its [external driver and independent replay](https://github.com/a19q3/stem/blob/a960b6d8340c80073e30f8b1be0c738b3e64349b/research/storage/external/README.md) with [the Native V1 profile](https://github.com/a19q3/stem/blob/a960b6d8340c80073e30f8b1be0c738b3e64349b/research/storage/native-residency-integration/README.md). Historical Stem reports use their own measurement windows.
- Sui uses `sui-node` and official `stress` from the same commit. Use transfer and shared-counter scenarios for startup checks. The one-shot genesis allocation hit the transaction's new-ID bound. Use regular finalized split and transfer transactions to fund a larger fixture and verify the resulting object inventory before driving load. [Release](https://github.com/MystenLabs/sui/releases/tag/mainnet-v1.84.2) · [Benchmark crate](https://github.com/MystenLabs/sui/tree/fdbc1e0e2ed8626677abc33ce00afa1f23cdfe98/crates/sui-benchmark)
- Aptos uses its released node binary, Forge and Transaction Emitter built from the same locked source revision. Forge local mode supports the four-validator count and physical CPU affinity. Track the actual validator processes and pinned binary separately from the parent Forge process. [Release](https://github.com/aptos-labs/aptos-core/releases/tag/aptos-node-v1.50.1) · [Forge CLI](https://github.com/aptos-labs/aptos-core/tree/d7852a260780ff32200e7557895a43fe9f9e5918/testsuite/forge-cli) · [Emitter](https://github.com/aptos-labs/aptos-core/tree/d7852a260780ff32200e7557895a43fe9f9e5918/crates/transaction-emitter)

Sui's four-validator small-state transfer and shared-counter runs exercised checkpoint visibility and one validator's disk reopen. Aptos's released node first served local REST and later committed the small four-validator transfer fixture below. Earlier smoke artifacts are unavailable. These observations establish no matched performance point. The Sui fixture now has 1.44 million created coins. The large-state transfer trials below provide initial observations. Matched common-finality measurements are still in progress.

## Audit Sui all-validator execution

Use `--checkpoint-audit` with a Python environment containing `grpcio==1.81.0`,
`grpcio-reflection==1.81.0` and `protobuf==6.33.6`. The audit needs the
cloned fixture's private read fullnode. The workload and drain run first.
Then the audit reads each checkpoint through the minimum executed height
of the four validators. It checks summary linkage, the total transaction
count and the ordered transaction digests against checkpoint contents.
The recorded cohort counts separate successful single-object transfer
PTBs, failed operations, other PTBs and system transactions. A separate
digest covers the successful operation IDs in each checkpoint.
[Pinned ledger RPC implementation](https://github.com/MystenLabs/sui/blob/fdbc1e0e2ed8626677abc33ce00afa1f23cdfe98/crates/sui-rpc-api/src/grpc/v2/ledger_service/get_checkpoint.rs)

```sh
systemd-run --user --wait --unit=sui-payment-audit \
  -p MemoryMax=24G -p MemorySwapMax=0 -p IOAccounting=yes -p LimitNOFILE=65536 \
  unshare --user --map-root-user --net -- sh -eu -c '
    ip link set lo up
    sysctl -q -w net.ipv4.ip_local_port_range="49152 65535"
    exec "$1" sui-payments.py --seed runs/sui-state-funded-1440000 \
      --out runs/sui-audit-4000-a1 --offer 4000 --seconds 180 --drain 45 \
      --transfer-accounts 2 --checkpoint-audit
  ' sh /absolute/path/to/audit-env/bin/python
```

The counting window starts with the pinned driver's `Starting benchmark!`
event. Filter out checkpoints timestamped before it. Bracket the exact
offer deadline with the last complete sample taken before it and the
first sample started after it. The two minimum execution watermarks give
lower and upper bounds over the same 180 seconds. Count the post-drain
cohort on its own. The driver report still supplies response percentiles.
The local collector trusts the RPC node's certified checkpoint view and
each validator's execution watermark. It verifies checkpoint contents
against the RPC view and leaves independent committee signature
verification and a per-payment clock for future runs.
[Pinned driver clock](https://github.com/MystenLabs/sui/blob/fdbc1e0e2ed8626677abc33ce00afa1f23cdfe98/crates/sui-benchmark/src/drivers/bench_driver.rs#L245-L250)

For a contention diagnostic, replace `--transfer-accounts 2` with
`--shared-counter --shared-counter-source /absolute/path/to/sui-source`
and choose a fresh output directory. Extract `examples/move/basics`,
`crates/sui-framework/packages/sui-framework` and
`crates/sui-framework/packages/move-stdlib` from the pinned Sui source.
The released stress binary compiles Basics from a build-time path. The
runner uses Bubblewrap to present a writable per-run copy at `/sui`
inside the test namespace. Keep the runner, binaries and seed under
`/home` for this launch. The audit
requires exactly one mutable shared object for the benchmark's
`counter::increment` calls. Record successful increments and failed
execution separately. An AMM comparison requires matching reserves, swap
and fee rules, and outcome checks on all three chains.
[Pinned shared-counter workload](https://github.com/MystenLabs/sui/blob/fdbc1e0e2ed8626677abc33ce00afa1f23cdfe98/crates/sui-benchmark/src/workloads/shared_counter.rs)

### First audited transfer result

At the 4,000/s configured target, the 180-second offer window ended with
412,807–416,848 successful transfer PTBs executed by all four Sui
validators. The execution watermark was between checkpoints 2284 and
2289, with sample endpoints 0.338 s before and 0.662 s after the timer.
This bounds common execution at 2,293–2,316 successful transfers/s.
After the 45-second drain all four executed through checkpoint 2506,
which included 434,420 successful transfer PTBs in the scanned cohort.
The official report counted 398,892 replies at 2,216.04/s and p99 of
13.583 s. The driver reached its 20,000-request in-flight limit. Keep
the two counts distinct. The configured target is a scheduler setting
and the full in-flight pool can prevent further dispatch.
[Audit and resource summary](evidence/sui-audit-payments-4000-a1.json) ·
[Per-checkpoint count and digest trace](evidence/sui-audit-payments-4000-a1-checkpoints.jsonl.xz) ·
[Visibility samples](evidence/sui-audit-payments-4000-a1-visibility.jsonl.xz) ·
[Official driver report](evidence/sui-audit-payments-4000-a1-report.txt)

The audited 2,000/s run counted 345,348–347,125 successful transfers
in the 180-second window and 347,728 after drain. The official driver
reported 347,321 successes, 1,929.46/s and 6.663 s response p99. Its
sampled peak reached the 10,000-request limit, falling to 374 at the
last driver sample. The prior funded run had 1,742.44 driver replies/s
under the same nominal target. This repeat adds the common execution
measurement and shows run-to-run variation at that target.
[Audit and resource summary](evidence/sui-audit-payments-2000-a1.json) ·
[Per-checkpoint count and digest trace](evidence/sui-audit-payments-2000-a1-checkpoints.jsonl.xz) ·
[Earlier driver result](evidence/sui-payments-funded-2000-a1.json)

At the same nominal target, Stem's external driver offered 720,000
independent payments and independently replayed 717,616 common
confirmations within 180 seconds (3,986.76/s). Aptos's four-validator
configuration hit the 24 GiB cgroup limit twice at the 4,000/s setting.
These runs share the host and resource budget. The active read/write
sets, actual injection behavior and finality proof coverage differ,
which limits inference about the underlying protocol's capacity.
[Stem run](evidence/stem-payments-4000-a1.json) ·
[Aptos attempts](evidence/aptos-payments-4000-a1-oom.json) and
[repeat](evidence/aptos-payments-4000-a2-oom.json)

### First audited single-counter result

With the same funded fixture and a 1,000/s target, all four validators
executed 178,931–179,999 successful increments inside the 180-second
offer window (994–1,000/s), all against one mutable shared object. The
drained count was 179,999 with zero failed counter executions. The
driver reported 179,832 successes and 222 ms response p99. The sampled
in-flight peak was 217 of the 5,000 configured slots. This establishes
the one-counter diagnostic at that offer. The single target leaves the
contention saturation point and reserve-bearing swaps open.
[Audit and resource summary](evidence/sui-audit-single-counter-1000-a1.json) ·
[Per-checkpoint count and digest trace](evidence/sui-audit-single-counter-1000-a1-checkpoints.jsonl.xz) ·
[Official driver report](evidence/sui-audit-single-counter-1000-a1-report.txt)

The first driver launch failed during setup because the released binary
expected compiler inputs at `/sui`. A read-only home also prevented the
Move compiler from opening its cache lock. Supplying the pinned Move
sources and a per-process writable `MOVE_HOME` held the local network
and measured workload constant. These setup failures yielded no
timed observations.

## Populate the Sui fixture

Run from the research repository on the matched host. Both archive downloads
verify size and SHA-256 before the runner can consume them.

```sh
sui_archive=$(python3 fetch-release.py sui)
python3 fetch-release.py aptos
mkdir -p artifacts/sui-bin
tar -xzf "$sui_archive" -C artifacts/sui-bin ./sui ./sui-node ./sui-tool
systemd-run --user --scope -p AllowedCPUs=0-7,10-23,26-31 \
  -p MemoryMax=24G -p MemorySwapMax=0 -p LimitNOFILE=1048576 \
  unshare --user --map-root-user --net -- sh -eu -c '
    ip link set lo up
    exec python3 sui_seed.py --out runs/sui-state-1440000 --objects 1440000
  '
```

Four funded signers submit ordinary Sui split and transfer transactions.
Set up each CLI with a separate config file because the CLI can update RPC
metadata during a request. A split command carries the gas coin argument,
so the 512-argument limit bounds that command to 511 outputs. The runner
uses checkpointed transaction effects to count distinct live IDs and checks
the executed watermarks on all four validators. Setup bandwidth and
latency stay out of the eventual workload windows.

The checked-in pilot records 4,089 new coins from nine finalized setup
transactions. All four validators executed checkpoint 8. The auxiliary
read fullnode shares the validator CPU and memory budget. This verifies
the funding path and inventory accounting. The pilot yields no sustainable
throughput estimate. [Pilot outcome](evidence/sui-seed-pilot.json)


The same runner created 1,440,000 distinct coins in 2,820 checkpointed
transactions. All four validators passed the last inventory checkpoint at
height 1590 and reported executed checkpoint 1591. Keep this database
fixture immutable and reflink its stores for each payment run.
[Full-size seed result](evidence/sui-seed-1440000.json)


## First Stem payment run

Use `stem-payments.py` with a Native V1 qualification kit and external-driver
trial prepared from the same topology and genesis. The runner checks the
pinned node, harness and funding digests, then reflinks the four funded
databases and starts an isolated loopback network. The archive captures
signed transactions, committed Headers and the finality certificate. Offline
replay authenticates the archive and recomputes the common confirmation
counts. The runner retains the compressed report and discards the trial
database copies.

In the first 180-second trial, all 180,000 scheduled writes were admitted
and observed committed by all four validators. They observed 179,621 within
the offer window, or 997.89/s. Write-to-common-visibility p99 was 1,345.753 ms
including the drain population. Independent replay reproduced both counts
and authenticated the chain through height 2191. This is a single payment
rehearsal at a 1,000/s offer, below the rates needed to find saturation.
[Measurement and report digest](evidence/stem-payments-1000-a1.json)

The next trial used the same binary, genesis, topology and 1.44 million
prefunded Live Cells with an offer of 2,000/s. It admitted and eventually
observed all 360,000 writes on all validators. Of those, 358,776 were
visible within the 180-second offer window, or 1,993.20/s. The p99 across
acknowledged writes observed by the end of drain was 2,074.009 ms.
Offline replay reproduced both counts at certified height 2068.
[Measurement and report digest](evidence/stem-payments-2000-a1.json)

At 4,000/s offered, Stem admitted all 720,000 writes. All four validators
observed 717,616 within the 180-second window, or 3,986.76/s, and all 720,000
by drain. Offline replay reproduced both counts through height 1826.
[Measurement and report digest](evidence/stem-payments-4000-a1.json)

The 6,000/s trial used the same paid Cell inventory and block budget.
All 1,080,000 expected writes were admitted and eventually seen by every
validator. The offer window contained 1,029,671 common confirmations,
or 5,720.39/s. The remaining 50,329 confirmations arrived after the
window. The all-confirmed latency population gave a 33.358-second p99.
Offline replay reached certified height 1677 and reproduced the counts.
The three minute buckets confirmed 353,736, 354,352 and 321,583
payments. The acknowledged-minus-common count rose from 5,789 to 11,842
to 50,021 at the corresponding boundaries.
[Measurement and report digest](evidence/stem-payments-6000-a1.json)

At 8,000/s, the driver attempted 1,440,000 writes. It received 1,174,766
admissions and 265,234 explicit mempool-capacity rejections. All admitted
payments eventually became visible on all four validators. They shared
1,087,565 confirmations during the 180-second offer window, or
6,042.03/s, and independent replay authenticated both counts through
height 1621. The successive minute buckets were 407,629, 387,072 and
292,864 confirmations. The p99 among all commonly observed payments
was 168.039 s. These are overload results from one run.

The resource observer captured 136.9 seconds with all four validators
present from the middle of this trial through drain. Their average CPU
use over that interval was 4.13 cores. Their observed process high-water
RSS values were 2.40–2.47 GB and the group memory peak was 15.39 GB.
Device I/O accounting was disabled for this run.
[Offline replay and measurement](evidence/stem-payments-8000-a1.json) ·
[Resource trace](evidence/stem-payments-8000-a1-resource-trace.jsonl.xz)



## First Sui payment run

Keep the seed stores stopped while reflinking them. The official stress
client is the executable referenced by the pinned URL and digest in
`sources.json`. Its setup submits separate funding and object creation
transactions before the driver's measurement window.

```sh
systemd-run --user --scope -p AllowedCPUs=0-7,10-23,26-31 \
  -p MemoryMax=24G -p MemorySwapMax=0 -p LimitNOFILE=1048576 \
  unshare --user --map-root-user --net -- sh -eu -c '
    ip link set lo up
    exec python3 sui-payments.py --seed runs/sui-state-1440000 \
      --out runs/sui-payment-1000-a1 --offer 1000 --seconds 180 --drain 45
  '
```

At a 1,000/s target over 180 seconds the driver reported 178,187 successful
transactions and the same number of commands, with no reported transaction
errors. Driver throughput was 989.92/s and reported p99 was 263 ms.
All four validator execution watermarks reached checkpoint 2748 after
draining. The latency and success count describe stress replies. The
watermarks do not attribute individual workload transactions to a common
fixed-wall-clock window. Common finality throughput and tail latency still
require that attribution, with repeated paired Stem and Aptos runs.
[Driver report](evidence/sui-payments-1000-a1.json) ·
[Validator trace](evidence/sui-payments-1000-a1-visibility.jsonl.xz)


### Sui at a 2,000/s configured offer

The default five-account transfer workload stopped before timing in the gas
bank's initialization transaction. The upstream driver sizes its initial gas
request using the number of transfer accounts and in-flight payloads. The
retry used `--transfer-accounts 2` with the default in-flight ratio of five.
The driver reported 313,999 successful transactions and the same number of
commands, zero transaction errors, 1,744.32 successful replies/s, and a 6,719 ms
p99 over 180 seconds. All four validator execution watermarks reached
checkpoint 2672 after the drain. The successful-reply rate and checkpoint
watermarks describe different observations. This retry uses a different
transfer-account count from the first 1,000/s run.
[Driver report](evidence/sui-payments-2000-a2.json) ·
[Validator trace](evidence/sui-payments-2000-a2-visibility.jsonl.xz) ·
[Pinned gas bank](https://github.com/MystenLabs/sui/blob/fdbc1e0e2ed8626677abc33ce00afa1f23cdfe98/crates/sui-benchmark/src/bank.rs)

A fresh clone of the funded 1.44 million-object fixture used in the
4,000–20,000/s runs yielded 313,645 successful transactions and commands
at the 2,000/s target. The 180-second report gave 1,742.44 replies/s,
p99 of 6.679 s and zero errors. The driver reached its 10,000-request
in-flight limit. All validators executed checkpoint 2498 after drain.
The service averaged 8.93 CPU cores over the active resource samples
and reached 14.11 GB lifetime peak memory. The same rate under the
earlier genesis was 1,744.32 replies/s. This reproduces the driver
response range across two genesis funding setups.
[Funded run summary](evidence/sui-payments-funded-2000-a1.json) ·
[Official report](evidence/sui-payments-funded-2000-a1-report.txt) ·
[Driver observation](evidence/sui-payments-funded-2000-a1-observation.json.xz) ·
[Visibility and driver counters](evidence/sui-payments-funded-2000-a1-visibility.jsonl.xz) ·
[Resource trace](evidence/sui-payments-funded-2000-a1-resources.jsonl.xz)

## Aptos local fixture

Build Forge and Transaction Emitter from the pinned revision with the
repository's locked Rust toolchain. Use the pinned published `aptos-node`
release. On this host that executable needs the compatible OpenSSL 3
runtime. Keep the runtime libraries and CLI binaries outside tracked data.

```sh
cargo build --locked --release -p aptos-forge-cli -p aptos-transaction-emitter
```

Retain both helper binaries and run `cargo clean --target-dir` on the
temporary build target. Give the launcher access to the same private
loopback network as its four validators. Pass the release node and
helper paths explicitly if they differ from the defaults in the launcher.

```sh
systemd-run --user --scope -p AllowedCPUs=0-7,10-23,26-31 \
  -p MemoryMax=24G -p MemorySwapMax=0 -p LimitNOFILE=1048576 \
  unshare --user --map-root-user --net -- sh -eu -c '
    ip link set lo up
    exec python3 aptos-local.py --out runs/aptos-seed-4096 --seed-count 4096
  '
```

Forge's default advertised wildcard discovery did not connect in the
isolated run. The local wrapper uses the same four public validator
identities and Noise keys with explicit loopback addresses. It leaves the
genesis and release executable intact. The emitter sends test funds using
the root key generated by that private Forge run.

The standard Aptos emitter reported 790 submitted and committed transfers
in the smoke fixture. All four REST endpoints reported ledger version 1731
after the run. A separate account creation pilot requested 4,096 accounts
and reached ledger version 4388 on all four replicas. The smoke runs validate
the orchestration and preparation paths. Keep their measurements separate
from the sustained comparison. [Runtime evidence](evidence/aptos-loopback-smoke.json)


### Bound Aptos memory during account creation

A single 1.44 million account request hit the 24 GiB cgroup limit before
producing an inventory. Use `--seed-count 1440000 --seed-batch 60000` and
retain the dedicated 24 GiB, no-swap group. The runner records each
successful batch and the observed ledger versions in a compact JSONL
file. It recycles the four validator processes between batches when
group memory reaches 16 GiB. Reopened stores must retain the previous
ledger version and all four tips must satisfy the emitter's freshness
requirement. To continue a stopped fixture, use the same directory and
account plan with `--resume` in a fresh private network namespace. The
long seed run completed 23 batches before the restarted safety-rules TCP
listener failed with `EADDRINUSE`. The recorded cursor at that point was
1.38 million requested accounts and ledger version 1482553 on all four
validators. Resuming uses the remaining batch with its original seed.

A run under systemd's default 1,024 soft descriptor limit hit a validator
panic as the fixture grew. Set `LimitNOFILE=1048576` for the scoped study
service. A retried incomplete batch uses the same deterministic seed and
may add funding to addresses already created in that batch. Record the
replayed work separately from the requested account total.

The completed preparation trace includes 24 accepted batches of 60,000
account creation or funding requests. The last restart reopened all four
stores at ledger version 1482557 and finished at a common version of
1544040. Peak group memory across the bounded runs was 20,872,810,496 bytes.
The trace records successful minter batches and committed ledger
watermarks. Individual balances and addresses still need a separate
inventory check.
[Single-batch OOM](evidence/aptos-seed-single-batch-oom.json) ·
[Initial prefix](evidence/aptos-seed-bounded-prefix.json) ·
[Full fixture observation](evidence/aptos-seed-1440000.json) ·
[Raw batch trace](evidence/aptos-seed-1440000.jsonl)

On hosts without the release's OpenSSL 3 compatibility libraries in the
default path, explicitly pass the runtime directory to each new scope with
`--setenv=LD_LIBRARY_PATH=/path/to/compatibility/lib`. A retry that omitted
this environment stopped during dynamic loading. The successful final
resume used a fresh network namespace and set
`net.ipv4.ip_local_port_range="49152 65535"` in that namespace to keep
ephemeral ports away from the fixture's configured listeners.


### First Aptos payment run on the full fixture

Use the same four-validator resource scope and a fresh private loopback
namespace. Enter the scope with the OpenSSL runtime described above and
run the following command:

```sh
python3 aptos-local.py --seed runs/aptos-state-bounded-1440000 \
  --out runs/aptos-payment-1000-a2 --offer 1000 --seconds 180 --drain 45
```

The runner verifies the completed seed trace and ledger floor, reflinks the
four databases, and waits for a fresh committed tip on every endpoint.
Emitter uses its own test signing pool and schedules batches of ten
transactions per signer. An earlier launch omitted the account mode
parameter and stopped before timing. The cloned stores are removed
after each run and the validator logs and observation trace are retained.

The Emitter reported 180,020 submissions and the same number of commits,
with zero expired transactions and zero submission failures. Its measured
rate was 983.21/s and p99 was 2,400 ms across 3,510 sampled latencies. The
configured emission duration was 180 seconds. The Emitter's reported
rate uses its own elapsed interval. After the 45-second observation
period, all four validator endpoints reported ledger version 1739798.
That watermark includes other ledger activity. A matching transaction
cohort and confirmation clock are needed for a cross-chain ranking.
[Emitter and replica evidence](evidence/aptos-payments-1000-a2.json) ·
[Drain trace](evidence/aptos-payments-1000-a2-drain.jsonl.xz)


The 2,000/s Aptos trial reported 360,060 submissions and commits, no
expiry or submission failure, and 1,967.12 commits/s on the Emitter clock.
The p99 was 1,800 ms across 7,120 samples. At the end of drain, all four
validators reported ledger version 1925788. The 4,000/s attempt ended
with a cgroup OOM kill before the Emitter published complete results
under the same 24 GiB cap. A second run with the same settings and a
fresh database clone also reached the cap and ended before complete
driver results. These runs establish the resource-budget failure for
this release configuration and workload.
[2,000/s Emitter report](evidence/aptos-payments-2000-a1.json) ·
[2,000/s drain trace](evidence/aptos-payments-2000-a1-drain.jsonl.xz) ·
[First 4,000/s memory failure](evidence/aptos-payments-4000-a1-oom.json) ·
[4,000/s repeat](evidence/aptos-payments-4000-a2-oom.json)

### Audit Aptos all-validator execution

Add `--ledger-audit` to the funded payment command under the same 24 GiB
scope. It samples the four committed ledger versions during the driver
and drain. The pinned Emitter prints its start with whole-second
precision. The analysis accounts for that one-second uncertainty by
bracketing both possible ends of the window and excluding the uncertain
start-second transfers from the lower count. After drain, it pages the
common version range in order and counts successful `AptosCoin`
`coin::transfer` calls separately from failed calls and other ledger
entries. The REST view is trusted for execution results. The low-rate
preflight found 1,510 successful transfers after drain, exactly matching
the Emitter's 1,510 commits.
[Pinned Emitter timing](https://github.com/aptos-labs/aptos-core/blob/d7852a260780ff32200e7557895a43fe9f9e5918/crates/transaction-emitter-lib/src/emitter/mod.rs#L1021-L1054)

At the 2,000/s target over 180 seconds, the audited repeat counted
355,743–360,060 successful payments inside the offer window. This is
1,976–2,000/s in common ledger versions. All four nodes returned the same
transaction hash and accumulator root at both end bounds and after
drain. The drained 360,060 successful calls matched the Emitter's total.
The Emitter measured 1,959.58/s using its own elapsed interval, with
2.700 s p99 across 7,200 samples. The active resource samples averaged
14.25 cgroup CPU cores over 177.60 s, with a memory peak of 23.20 GiB.
An offline recount verified contiguous pages and reproduced all three
counts from the archive. The Emitter and ledger scan use the local
validator API and leave independent finality signature verification open.
[Audit and resource summary](evidence/aptos-audit-payments-2000-a1.json) ·
[Ledger page count and digest trace](evidence/aptos-audit-payments-2000-a1-ledger-pages.jsonl.xz) ·
[Visibility samples](evidence/aptos-audit-payments-2000-a1-active-ledger.jsonl.xz) ·
[Official Emitter report](evidence/aptos-audit-payments-2000-a1-report.txt)

At a 3,000/s target, another default-configuration run also ended at the
24 GiB cgroup ceiling without complete Emitter results. In the final
sample, the group held 25,545,744,384 anonymous bytes and 36,122,624
file-backed bytes. Four validator RSS counters ranged from roughly
6.11 to 6.21 GB. The kernel reported killing an Aptos validator.
AptosDB's default shared RocksDB cache capacity is 24 GiB per process.
The memory sample does not attribute anonymous allocations to that cache.
[Memory observation](evidence/aptos-payments-3000-a1-oom.json) ·
[Sample trace](evidence/aptos-payments-3000-a1-memory-tail.jsonl.xz) ·
[Pinned Aptos storage defaults](https://github.com/aptos-labs/aptos-core/blob/d7852a260780ff32200e7557895a43fe9f9e5918/config/src/config/storage_config.rs#L218)

Repeat the 3,000/s attempt with `--shared-block-cache-mib 512` to change
only the shared RocksDB block-cache capacity on each of four fresh
clones. This run also ended at the 24 GiB ceiling. The Emitter began
submitting and emitted two scheduling warnings before the kernel killed
an Aptos validator. The last sample contained 25,556,373,504 anonymous
bytes and 24,563,712 file-backed bytes. This setting alone did not clear
the memory limit. The run has no complete throughput or latency totals.
[Memory outcome](evidence/aptos-payments-3000-cache512-a1-oom.json) ·
[Resource trace](evidence/aptos-payments-3000-cache512-a1-resources.jsonl.xz)

An additional diagnostic reran the 512 MiB shared-cache setting with
`--sample-storage-metrics`. The option queries the four private Aptos
inspection endpoints and retains jemalloc, RocksDB block-cache and
memtable, and hot-state counters. An out-of-memory kill again stopped a
validator before the Emitter published totals. The final four-process
cgroup sample held about 25.56 GB of anonymous memory. The last usable
component samples arrived 21.2 to 26.5 seconds earlier. At those samples,
each validator reported about 4.77–4.84 GB allocated and 5.56–5.72 GB
resident in jemalloc. The highest reported usage of the shared cache was
about 313 MB per process. The reported hot-state key and value payloads
totaled about 9.5 MB per process. Shared-cache gauges can repeat across
column families. The two traces constrain the attribution and leave the
allocation sites and the final seconds near the cap unresolved.
[Diagnostic summary](evidence/aptos-payments-3000-diagnostic-a1.json) ·
[Allocator and storage metrics](evidence/aptos-payments-3000-diagnostic-a1-storage-metrics.jsonl.xz) ·
[Cgroup trace](evidence/aptos-payments-3000-diagnostic-a1-resources.jsonl.xz)


### Sui 4,000/s setup controls

The first Sui 4,000/s run stopped in the bank's setup transaction after
requesting 60,006,237,840,000,000 MIST for its initialization coin.
A follow-up completed checkpointed consolidation of three genesis gas
coins into a single coin. Stress again stopped on its initialization
transaction. The official direct validator driver chooses a random
genesis gas object owned by the configured sponsor. Gas consolidation
on one object did not guarantee that the driver would pick it.
[First setup trace](evidence/sui-payments-4000-a1-setup-failure.log) ·
[Consolidation](evidence/sui-payments-4000-a3-gas-setup.json) ·
[Follow-up trace](evidence/sui-payments-4000-a3-setup-failure.log) ·
[Pinned driver selection](https://github.com/MystenLabs/sui/blob/fdbc1e0e2ed8626677abc33ce00afa1f23cdfe98/crates/sui-benchmark/src/benchmark_setup.rs#L186)

A repeat used the unchanged seed fixture with
`--transfer-accounts 2 --in-flight-ratio 2`. The test bank initialized
and the 180-second driver reported 351,966 successful transactions,
1,955.12 replies/s and a 5,399 ms p99. The four validators reached
executed checkpoint 2656 after drain. The 4,000/s value is the driver
target. The smaller limit on in-flight payloads affects delivery, so
this point leaves the sustainable limit unqualified.
[Driver statistics](evidence/sui-payments-4000-a4.json) ·
[Full observation](evidence/sui-payments-4000-a4-observation.json.xz) ·
[Visibility trace](evidence/sui-payments-4000-a4-visibility.jsonl.xz)

A private genesis can fund every gas object of the official driver's
primary sponsor. Pass `--primary-gas-sui 150000000` when reproducing the
4,096-object pilot, then run the official driver with `--offer 8000
--seconds 20 --drain 15 --transfer-accounts 2 --in-flight-ratio 5`.
This reached the workload window and reported 84,275 successful
transactions and commands, 4,213.42 replies/s and an 8,663 ms p99, with
zero driver errors. All four validators reached executed checkpoint
436 after drain. The 20-second driver rate on this small fixture is a
setup check. The observer tracks validator checkpoints without matching
individual driver transaction digests to each checkpoint.
[Pilot result](evidence/sui-payments-8000-funded-pilot.json) ·
[Driver observation](evidence/sui-payments-8000-funded-pilot-observation.json.xz) ·
[Visibility trace](evidence/sui-payments-8000-funded-pilot-visibility.jsonl.xz)

For the full-size rerun, use `--objects 1440000 --primary-gas-sui 350000000`
in the seed command, and `--offer 4000 --seconds 180 --drain 45
--transfer-accounts 2 --in-flight-ratio 5` for the driver. Seeding finished
in 2,820 transactions and all four validators executed through checkpoint
1415. The driver reported 390,489 successful transactions and commands,
2,169.31 replies/s, p50 8.807 s and p99 13.583 s, with zero reported
errors. All four validators reached executed checkpoint 2514 after drain.
A driver scrape at elapsed second 159 found 18,486 requests in flight.
The program reports completed attempts and successes separately. Its
`num_submitted` Prometheus counter increments after the submission call
returns and may include retries.

The four validators and read fullnode were observed together for 258.25
seconds, including startup and drain. The cgroup peak was 17.49 GB and
it averaged 9.03 CPU cores in that interval. The per-device counters cover
the whole cgroup and this entire interval. This trial establishes a
driver rate and common execution watermark. Per-transaction checkpoint
attribution and a repeatable sustainable rate remain open.
[Run and resource summary](evidence/sui-payments-funded-4000-a1.json) ·
[Driver observation](evidence/sui-payments-funded-4000-a1-observation.json.xz) ·
[Visibility trace](evidence/sui-payments-funded-4000-a1-visibility.jsonl.xz) ·
[Resource trace](evidence/sui-payments-funded-4000-a1-resources.jsonl.xz) ·
[Pinned driver counter semantics](https://github.com/MystenLabs/sui/blob/fdbc1e0e2ed8626677abc33ce00afa1f23cdfe98/crates/sui-benchmark/src/drivers/bench_driver.rs#L973-L1028)

The 6,000/s target used the same full-size fixture and kept the driver
settings, time window and resource limits. The official report counted
642,400 successful transactions and commands, or 3,568.64 replies/s, with
zero reported errors and p99 of 18.351 s. All four validators reached
executed checkpoint 2599 after drain. The driver sampled 30,000 requests
in flight, equal to the configured target multiplied by the in-flight
ratio. At its sampled seconds 60, 120 and 179, the independent cumulative
success counter read 189,113, 422,151 and 645,972. The continuous counter
and the official aggregated report disagree. Keep each with its own clock
and use the official report for the reported rate and latency.

The resource trace covers 178.37 seconds between samples of the active
driver. The service averaged 21.14 CPU cores over that interval and had
reached a lifetime memory peak of 21.31 GB. The device counters include
all four validators, the read fullnode and the driver. This is one load
point with a constrained generator. The rate of per-transaction common
checkpoint execution remains unmeasured.
[Run summary](evidence/sui-payments-funded-6000-a1.json) ·
[Driver observation](evidence/sui-payments-funded-6000-a1-observation.json.xz) ·
[Visibility and driver counters](evidence/sui-payments-funded-6000-a1-visibility.jsonl.xz) ·
[Resource trace](evidence/sui-payments-funded-6000-a1-resources.jsonl.xz)

The same fixture at an 8,000/s target produced 699,576 successful
transactions and commands in the official 180-second report, at
3,886.51 replies/s and p99 of 21.759 s. It reported zero errors. The
driver reached its 40,000-request in-flight limit. All four validators
executed checkpoint 2668 after drain. Across 179.30 seconds of matched
driver and resource samples, the service averaged 23.53 CPU cores and
reached a memory peak of 24.95 GB. The successful-response rate rose
about 8.9% from the 6,000/s target, and the p99 increased about 18.6%.
Each rate is from one trial. The in-flight limit scales with the target
and the report measures driver responses. Exact transaction visibility
on all replicas and the sustainable boundary still require qualification.
[Run summary](evidence/sui-payments-funded-8000-a1.json) ·
[Driver observation](evidence/sui-payments-funded-8000-a1-observation.json.xz) ·
[Visibility and driver counters](evidence/sui-payments-funded-8000-a1-visibility.jsonl.xz) ·
[Resource trace](evidence/sui-payments-funded-8000-a1-resources.jsonl.xz)

A fresh clone at the same 8,000/s target yielded 713,005 successful
transactions and commands and zero reported errors. Its official rate
was 3,956.11 replies/s, 1.8% above the first run, and p99 was 20.031 s.
The sampled driver again reached 40,000 in flight. All four validators
executed through checkpoint 2675 after drain. The matched resource
samples covered 180.49 seconds and averaged 23.19 cgroup CPU cores.
The lifetime memory peak at the last active sample was 25.02 GB.
[Repeat summary](evidence/sui-payments-funded-8000-a2.json) ·
[Official report](evidence/sui-payments-funded-8000-a2-report.txt) ·
[Driver observation](evidence/sui-payments-funded-8000-a2-observation.json.xz) ·
[Visibility and driver counters](evidence/sui-payments-funded-8000-a2-visibility.jsonl.xz) ·
[Resource trace](evidence/sui-payments-funded-8000-a2-resources.jsonl.xz)

The third fresh-clone run returned 717,838 successful transactions and
commands with zero reported errors, or 3,987.93 replies/s, at a p99 of
19.023 s. The driver again touched 40,000 in flight, and all four
validators executed checkpoint 2673 after drain. The cgroup averaged
24.19 cores over 179.17 seconds with a lifetime memory peak of 25.61 GB.
Across the three 8,000/s runs, the official response rate ranged from
3,886.51 to 3,987.93/s and p99 ranged from 19.023 to 21.759 s. Each run
hit the in-flight limit. The range describes a repeatable overloaded
driver condition on this host.
[Third-run summary](evidence/sui-payments-funded-8000-a3.json) ·
[Official report](evidence/sui-payments-funded-8000-a3-report.txt) ·
[Driver observation](evidence/sui-payments-funded-8000-a3-observation.json.xz) ·
[Visibility and driver counters](evidence/sui-payments-funded-8000-a3-visibility.jsonl.xz) ·
[Resource trace](evidence/sui-payments-funded-8000-a3-resources.jsonl.xz)

Rebuild the summary and compressed evidence for a completed funded run
from its raw files:

```sh
python3 sui-summarize.py runs/sui-payment-funded-8000-a1 \
  runs/sui-payments-funded-8000-a1-resources.jsonl evidence/sui-payments-funded-8000-a1
```

At a 12,000/s target on the same fixture, the official 180-second report
counted 627,653 successes and 49 errors, at 3,486.82 replies/s and p99 of
37.343 s. The driver reached 60,000 requests in flight and logged timeout
and retry activity. The success rate decreased about 10.3% from the
8,000/s target and p99 increased about 71.6%. The sampled active driver
interval covered 179.12 seconds, averaging 22.34 cgroup CPU cores and
reaching a 23.56 GB memory peak. All four validators executed checkpoint
2831 after drain. This is one overload observation under the pinned
driver and hardware budget. Per-transaction common visibility remains
unmeasured.
[Run summary](evidence/sui-payments-funded-12000-a1.json) ·
[Driver observation](evidence/sui-payments-funded-12000-a1-observation.json.xz) ·
[Visibility and driver counters](evidence/sui-payments-funded-12000-a1-visibility.jsonl.xz) ·
[Resource trace](evidence/sui-payments-funded-12000-a1-resources.jsonl.xz)

At a 20,000/s target, the same funded fixture and official driver
reported 449,581 successful transactions and commands and 67,697
errors in 180.017 seconds. The successful-response rate was 2,497.44/s,
about 35.7% below the 8,000/s run and 28.4% below the 12,000/s run.
The p50 and p99 were 19.023 s and 59.743 s. The sampled driver reached
the 100,000-request in-flight limit and logged 60-second timeouts.
All four validators reached executed checkpoint 3222 after drain.
The active resource interval covered 181.83 seconds, averaged 16.61
cgroup CPU cores and reached a lifetime memory peak of 24.79 GB.

The cumulative driver scrape showed 452,705 successes and 522,050
completed attempts at elapsed second 180. The official report and the
scrape use different aggregation windows. Driver errors can include
transactions whose outcomes are unknown to the submitting worker.
The checkpoint watermark therefore complements the response count.
An independently linked transaction-level checkpoint trace and
repeated sustainable trials are still required for a comparison
against Stem's common-confirmation rate.
[Run summary](evidence/sui-payments-funded-20000-a1.json) ·
[Driver observation](evidence/sui-payments-funded-20000-a1-observation.json.xz) ·
[Official report](evidence/sui-payments-funded-20000-a1-report.txt) ·
[Visibility and driver counters](evidence/sui-payments-funded-20000-a1-visibility.jsonl.xz) ·
[Resource trace](evidence/sui-payments-funded-20000-a1-resources.jsonl.xz)
