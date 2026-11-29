# Fixed-window single-pool load

Use the verified market with 32 funded positions, one pool, a zero pool
fee, and repeated X-to-Y swaps of 10 units with a minimum output of one.
The pool starts at one million of each asset. Each position begins with
40,000 X. The scheduled offer is 100 swaps/s over 180 s with 45 s to
observe the drain. Each arm uses four equal-weight validators and the
study's 24 GiB memory limit and CPU masks. The background state is 1.44
million Live Cells, Sui coins, or Aptos funded accounts. This matches the
entry count across the three different state representations.

The drivers choose positions in round-robin order. Stem uses a signed
Lineage command with an independent fee Cell for each arrival. Sui uses
a funded gas coin per position and obtains the new owned-object
references from execution effects. Aptos uses a funded account per
position and signs over that account's next sequence number. Sui allows
one in-flight execution per position so it can use exact object references.
The Aptos controls use that same window. The two-sequence Aptos arm
releases a submission slot after admission and caps outstanding execution
waits at two per account. An arrival aimed at a busy position is counted
separately from requests issued to the node.
If a response leaves the outcome uncertain, the driver preserves that
transaction's digest for ledger audit and stops reusing its position.

The Move audit matches signed digests to the common executed ledger.
One-second samples bracket the 180 s deadline and produce lower and
upper counts of common execution. The common latency derived from
these samples includes sampling delay. The SDK reply latency is a
separate measure. The Sui RPC waits for execution and supplies no
distinct admission reply in this runner. The Aptos driver records the
submission reply before it polls for execution. After drain, the
independent model replays every applied swap in ledger order and
compares all 32 positions and the two pool reserves.

## First 100/s windows

| Arm | Issued in 180 s | Common successful swaps at the deadline | Common successful swaps after drain |
| --- | ---: | ---: | ---: |
| Stem | 18,000 | 17,965 | 18,000 |
| Sui | 18,000 | 17,953–18,000 | 18,000 |
| Aptos two-sequence SDK observer | 16,877 | 16,789–16,870 | 16,877 |
| Aptos SDK completion observer | 14,742 | 14,676–14,733 | 14,742 |
| Aptos batched SDK ledger observer | 592 | 576–592 | 592 |
| Aptos direct REST ledger observer | 12,564 | 12,474–12,564 | 12,564 |

The Stem trial verified the common Header and serially replayed to height
1,990. Stem and Sui conserved both assets and closed the pool at
1,180,000 X and 856,291 Y. Every issued swap applied in these arms. The
first Aptos run encountered 3,258 busy-slot drops in the producer. Its
submission reply p99 was 2.84 ms and its execution reply p99 was
662.11 ms. The SDK observer released each slot after a per-digest
execution wait. Its 81.90/s realized offer describes a different input
rate from the other two arms. A second control used one batched SDK
reader. The SDK caches the ledger head for 10 seconds, so polling it
every 25 ms left positions busy after execution. This arm dropped
17,408 arrivals, reached 3.29/s realized offer, and recorded a 10.02 s
p99 execution reply. Reading REST directly removed the cache delay but
still left 5,436 arrivals waiting on occupied positions. It realized
69.80/s with a 697.84 ms execution reply p99. Every issued swap applied
in all three controls. They measure the sender and observation limits of
these configurations.
[Stem archive](../evidence/amm-load-stem-100-a1.json) ·
[Sui archive](../evidence/amm-load-sui-100-a1.json) ·
[Aptos SDK control](../evidence/amm-load-aptos-sdk-100-a1.json) ·
[Aptos batched SDK control](../evidence/amm-load-aptos-ledger-100-a1.json) ·
[Aptos direct REST control](../evidence/amm-load-aptos-rest-100-a1.json)

The two-sequence Aptos arm issued 16,877 swaps at 93.76/s. It dropped
1,123 scheduled arrivals at the client, and the busiest sample reached
all 64 in-flight slots. The admission reply p99 was 2.85 ms and the
execution reply p99 was 940.43 ms. The busiest 30-second interval for
slot drops lost 539 of 3,000 scheduled arrivals. The wider client window
raised realized offer while execution replies still delayed further
dispatch from busy accounts. All 16,877 issued swaps applied, and the
four replicas agreed with the independent reserve replay at 1,168,770 X
and 864,152 Y. This arm had a 6.24% smaller realized offer than Stem and
Sui. The Aptos result remains a sender-limited observation at this point.
[Aptos two-sequence archive](../evidence/amm-load-aptos-sequence-100-a1.json)

These are initial windows under pinned workload, fixture and driver
settings. The physical workload arms ran serially. Tool installation on
the host overlapped the Stem offer. Move common latencies carry the
one-second replica sampling delay. Repeated and longer windows at higher
realized offers are needed to characterize saturation and tail latency.

The Stem audit verified native finality evidence and serially executed
the finalized history. The Move audits read four executed ledger
watermarks and reconcile signed swap digests with the ordered ledger and
the ending balances. The published Move traces support independent
cohort recounting and reserve replay. Their ledger observations depend
on the private validators' responses.

Resource summaries distinguish validator process CPU and sampled RSS
from the whole service cgroup. The Sui cgroup includes the auxiliary
read fullnode. Using the lower bound on common executions through the
deadline gives the following per-arm observations.

| Arm | Validator CPU seconds per 10,000 common swaps | Four-validator sampled peak RSS, GiB |
| --- | ---: | ---: |
| Stem | 69.75 | 6.08 |
| Sui | 96.49 | 4.15 |
| Aptos two-sequence SDK observer | 1,229.16 | 8.26 |

These figures apply to the observed offer and node configuration. Sui
used another 37.09 CPU seconds in its read fullnode. A physical
write-amplification comparison requires a common attribution method
across the Stem process and Move cgroup device counters.

## Reproduction

Use the pins, funded fixtures and loopback cgroup setup from the main
study. Give validators CPUs `2-7,10-15,18-23,26-31` and drivers CPUs
`0-1,16-17`. Run the arms serially. Keep the output on the study volume
and use separate private network namespaces. Avoid copying the funded
stores or installing dependencies during the offer window.

### Stem

At the pinned Stem source revision, apply `stem-load.patch` in a detached
worktree with `git apply --unidiff-zero`. The patch extends the test-only
expiry and reuses the existing payment split fixture to create exactly
1.44 million background Live Cells before measurement. The released
node and market contract remain pinned to the same source. Build the
native storage test harness with `cargo test --no-run --release --locked
--features native-v1-profile --test native_store`. Build `stem-lock`,
`bridge-udt`, `stem-lineage`, `stem-lineage-lock`, `stem-lineage-counter`,
`stem-lineage-swap` and `stem-lineage-reserve-udt` for
`riscv64imac-unknown-none-elf` with the conformance fixture's RISC-V
settings. Use the pinned release node, the new test harness and those
contracts for the timed run.

```sh
STEM_AMM_BACKGROUND_CELLS=1440000 STEM_LINEAGE_AMM_POOLS=1 \
  STEM_STORAGE_VM_WORKERS=2 STEM_STORAGE_BLOCK_TRANSACTIONS=2048 \
  STEM_STORAGE_BLOCK_CYCLES=4000000000 STEM_STORAGE_READY_SENDERS=1 \
  STEM_STORAGE_REUSE_SUBMISSIONS=1 STEM_TEST_ROCKSDB_BLOCK_CACHE_MIB=256 \
  STEM_TEST_LIVE_CELL_INDEX_MIB=1536 STEM_TEST_CELL_NODE_INDEX_MIB=768 \
  python3 research/storage/run_load.py --harness "$native_harness" \
    --binary "$native_node" --contracts "$guest_binaries" --time /usr/bin/env \
    --scratch "$scratch/native" --output "$scratch/native-100.json.xz" \
    --mode hotspot_amm --client-cpus 0-1,16-17 --node-cpus 2-7,10-15,18-23,26-31 \
    --cadence-ms 100 --replicas 4 --senders 32 --rate 100 --seconds 180 --drain 45
```

The report includes signed command delivery, all-validator confirmations,
funding and consensus proofs, and a separate serial replay. The study
passes `env` through the harness's history-index wrapper to verify the
index without collecting GNU time counters.

```sh
python3 shared-amm/archive-stem-load.py "$scratch/native-100.json.xz" \
  evidence/amm-load-stem-100-a1.json
```

### Sui and Aptos

Stage `package.json`, `package-lock.json`, `pace.mjs`, `sui-load.mjs` and
`aptos-load.mjs` in a scratch directory. Run `npm ci --ignore-scripts`
there. Use the pinned Move source and Aptos CLI as in the conformance
instructions. The Sui checkpoint scan uses the same Python gRPC packages
as the payment study.

```sh
python3 shared-amm/live.py sui --seed runs/sui-state-funded-1440000 \
  --framework "$sui_source/crates/sui-framework/packages/sui-framework" \
  --work "$scratch/sui-100" --sui-driver "$sdk/sui-load.mjs" \
  --rate 100 --seconds 180 --drain 45

LD_LIBRARY_PATH="$PWD/artifacts/openssl3/usr/lib" \
  python3 shared-amm/live.py aptos --seed runs/aptos-state-bounded-1440000 \
    --framework vendor/aptos-core/aptos-move/framework/move-stdlib \
    --aptos-cli "$aptos_cli" --work "$scratch/aptos-100" \
    --aptos-driver "$sdk/aptos-load.mjs" --aptos-observer sdk --aptos-position-window 2 \
    --rate 100 --seconds 180 --drain 45
```

`--aptos-observer rest-ledger` reads the current head directly and pages
through the executed ledger on one private validator. It releases slots
by exact signed digest. The four-validator audit uses separate reads.
Use `--aptos-observer sdk` for the per-digest waiting control and
`--aptos-observer ledger` to reproduce the cached-head control. Set
`--aptos-position-window 1` to reproduce the single-flight controls.

Retain `observation.json`, `driver.json`, `visibility.jsonl` and
`ledger.jsonl`. The network runners remove their private database and
key copies when the processes stop. The driver config contains a
scratch test key path and serves only the private run.

```sh
python3 shared-amm/archive-load.py "$scratch/sui-100" \
  "$scratch/sui-resources.jsonl" evidence/amm-load-sui-100-a1.json
python3 shared-amm/verify-load.py evidence/amm-load-*-100-a1.json
```

The Move runners keep the signed cohort and visibility trace in memory
during reconciliation. This version accepts at most 100,000 planned
arrivals per arm. Longer high-rate runs require a bounded streaming
archive before using the common saturation sweep.

## Scaling the funded cohort

The 250/s trial uses 128 trading positions and retains the same
one-pool inventory, fixed order amount, fee, network resource budgets,
180-second offer and 45-second drain. Each position starts with 40,000 X.
Sui funds successive PTBs with up to 32 new positions and gas coins,
using the inventory and payer references from the previous effects.
Aptos funds and registers up to 32 accounts at a time and allows two
outstanding signed sequences per account. The independent ledger scan
checks the selected position, swap direction, amount and minimum in
both Move arms. Timing starts after all four validators report execution
through position setup.

Add `--positions 128 --rate 250` to the Move commands above. For Stem use
`STEM_AMM_POSITIONS=128` and `--rate 250` with the updated harness patch.
Stem's pacing uses 32 sender workers, independent of the position count.
The fixed physical workload arms run serially. The new Move fixtures
allow up to 256 positions. The 100/s archive pins use the previous
32-position Move sources at commit `4688c026e732ba7af6f0700ef919fb98e02cd46c`.

### Fixed 250/s window

| Arm | Issued in 180 s | Common successful swaps at deadline | Common swaps/s in the window | Common successful swaps after drain |
| --- | ---: | ---: | ---: | ---: |
| Stem | 45,000 | 44,893 | 249.41 | 45,000 |
| Sui | 45,000 | 44,837–45,000 | 249.09–250.00 | 45,000 |
| Aptos, two-sequence SDK observer | 44,776 | 44,555–44,776 | 247.53–248.76 | 44,776 |

All issued swaps applied. Aptos skipped 224 scheduled arrivals when its
in-flight window reached capacity, yielding a 0.50% realized offer gap
relative to Stem and Sui. The two full-offer arms closed the pool at
1,450,000 X and 708,755 Y. The Aptos pool closed at 1,447,760 X and
709,651 Y for its smaller cohort. The independent accounting checks
reproduced all ending pool reserves. Stem verified native finality and
replayed from genesis to height 1,870 in 112.09 seconds.
[Stem archive](../evidence/amm-load-stem-250-a1.json) ·
[Sui archive](../evidence/amm-load-sui-250-a1.json) ·
[Aptos archive](../evidence/amm-load-aptos-250-a1.json)

| Arm | Validator CPU seconds per 10,000 common swaps | Four-validator sampled peak RSS, GiB | 60/120/180 s pending upper bounds |
| --- | ---: | ---: | --- |
| Stem | 60.55 | 6.16 | 89 / 109 / 107 |
| Sui | 57.08 | 4.28 | 105 / 139 / 163 |
| Aptos | 453.38 | 8.55 | 377 / 440 / 221 |

CPU uses the conservative deadline count and excludes auxiliary read
nodes and driver processes. Stem's common confirmation p99 was 658 ms. The
Sui and Aptos driver reply p99s were 213 and 969 ms, respectively.
Those reply clocks end at the queried service. Their four-replica
visibility bounds are recorded separately in the archives.

The window establishes near-matched offer and full completion at this
configuration. The observed difference in offer and the one-second Move
visibility intervals bound comparisons at this rate. The Move bytecode
and source hashes identify the expanded funding fixtures. Capacity and
tail behavior at higher rates still require repeated windows.

### Fixed 500/s window

| Arm | Issued in 180 s | Common successful swaps at deadline | Common swaps/s in the window | Common successful swaps after drain |
| --- | ---: | ---: | ---: | ---: |
| Stem | 89,902 | 89,618 | 497.88 | 89,902 |
| Sui | 89,767 | 89,189–89,661 | 495.49–498.12 | 89,767 |
| Aptos, two-sequence SDK observer | 89,263 | 88,727–89,203 | 492.93–495.57 | 89,263 |

All issued swaps applied and each ending reserve matched the oracle.
Stem independently verified native finality and replayed from genesis
to height 1,620 in 153.14 seconds. Stem skipped 98 arrivals when its
local dispatch queue filled, 58 in the second starting at 44 s and 40
in the second starting at 143 s. Sui skipped 200 late arrivals, 32 at
busy positions and one when the offer closed. Aptos skipped 736 at
busy positions and one when the offer closed. All three dispatch gaps
were below 1% of the scheduled offer.
[Stem archive](../evidence/amm-load-stem-500-a1.json) ·
[Sui archive](../evidence/amm-load-sui-500-a1.json) ·
[Aptos archive](../evidence/amm-load-aptos-500-a1.json)

| Arm | Validator CPU seconds per 10,000 common swaps | Four-validator sampled peak RSS, GiB | 60/120/180 s pending upper bounds |
| --- | ---: | ---: | --- |
| Stem | 55.34 | 6.47 | 339 / 315 / 284 |
| Sui | 45.08 | 5.02 | 146 / 272 / 578 |
| Aptos | 251.52 | 10.33 | 700 / 613 / 536 |

CPU uses the conservative deadline count and excludes driver processes
and auxiliary read nodes. Sui's sampled pending interval at the end was
106–578 swaps. Its earlier pending upper bounds fell inside this interval,
so the coarse samples leave the queue trend unresolved.

Use `--positions 256 --rate 500` for the Move arms and
`STEM_AMM_POSITIONS=256` with `--rate 500` for Stem. Keep the 180-second
offer, 45-second drain and the same pool and order economics. This
window runs in Stem, Sui, Aptos order. All 256 funded positions on each
chain share the same pool.

The Move archive now reports bounds on all-four-replica visibility
latency. For each executed swap, the lower bound uses the start of the
last sample in which a replica was below that swap's watermark. The
upper bound uses the end of the first sample in which all four replicas
reached it. The quantiles use those two sets of per-swap bounds. Driver
reply latency remains a separate metric. The first observed common
confirmation p99 was 985 ms for Stem. Four-replica visibility p99 was
bounded at 358–1,431 ms for Sui and 923–1,929 ms for Aptos. The Sui and
Aptos driver reply p99s were 223 and 1,005 ms. A single window with
overlapping visibility intervals leaves capacity and latency rankings
open.

The fixed-size forward-swap oracle accepts 252,394 consecutive swaps from
the current reserves before integer rounding makes the next quote zero.
At 180,000 swaps the reserve remains 2,800,000 X and 424,788 Y. A 1,000/s
180-second trial therefore fits the current pool economics. Offers beyond
252,394 forward swaps require more liquidity or a different trade mix.
Runs above 100,000 planned arrivals also require a larger trace budget.
