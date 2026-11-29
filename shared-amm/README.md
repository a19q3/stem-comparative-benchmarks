# Shared reserve AMM comparison

This fixture checks one constant-product pool and one trader position at
every step of the same ordered sequence on private four-validator
networks. It uses Stem's existing two-reserve Lineage contract, a Sui
shared pool with an owned position, and an Aptos global pool resource
with a signer-owned position resource.

The pool starts with 1,000,000 units of each synthetic asset. The position
starts with 40,000 X and zero Y. To sell `amount` units, the contract
computes `floor(amount * buy_reserve / (sell_reserve + amount))`. It
rejects zero input, insufficient trader balance, zero output and output
below the supplied minimum. The common test range uses unsigned 64-bit
balances and 128-bit intermediates. The pool fee is zero in each arm.
Native transaction fees are paid separately. The independent Python
oracle computes the remaining reserve by rounding the constant-product
quotient up. It also checks conservation and compares both reserves and
position balances after every operation.
[Input sequence](cases.json) · [Independent oracle](oracle.py)

## Verified result

All three networks matched the oracle after each of nine committed
attempts. Four swaps applied and five attempts rejected. The cases
include both trading directions, exact minimum output, excessive
minimum output, zero input, zero output after rounding and insufficient
balances on both sides. The last pool held 1,000,099 X and 999,903 Y.
The position held 39,901 X and 97 Y. Stem replayed 26 finalized heights
from genesis. Both Move networks reopened and returned the same final
balances. This run establishes the shared AMM operation for later rate
tests.
[Stem execution evidence](../evidence/shared-amm-stem.json.xz) ·
[Sui execution evidence](../evidence/shared-amm-sui.json) ·
[Aptos execution evidence](../evidence/shared-amm-aptos.json) ·
[Fixture and bytecode SHA-256](../evidence/shared-amm-identity.json)

Setup uses synthetic inventory. The Sui fixture restricts allocation to
the holder of its `Inventory` object. The Aptos fixture allocates the same
bounded quantity to the first 32 accounts that register their positions.
The conformance trace uses one enrolled trader and does not time
allocation. The paced load study funds 32 positions and separately
records scheduled arrivals, dispatched swaps, and common executions.
[Fixed-window load results and reproduction](LOAD.md)

## Reproduction

Use the release pins and the funded snapshots from the
[main study](../README.md#source-pins). Work under an empty scratch
directory on the same filesystem as the snapshots so the Move runners
can clone with `--reflink=always`. The runners automatically remove their
database and signing-key copies after closing the network.

### Stem

In a detached checkout of Stem `a960b6d8340c80073e30f8b1be0c738b3e64349b`,
attach the research fixture to the existing Jolteon integration suite.
The suite builds the pinned RISC-V contracts and uses the pinned Native
V1 feature profile.

```sh
cp "$study/shared-amm/stem.rs" tests/native_store/comparison_amm.rs
printf '\n#[path = "comparison_amm.rs"]\nmod comparison_amm;\n' >> tests/native_store/jolteon.rs
mkdir "$scratch/tmp"
TMPDIR="$scratch/tmp" CARGO_TARGET_DIR="$scratch/target" CXXFLAGS='-include cstdint' \
  STEM_SHARED_AMM_CASES="$study/shared-amm/cases.json" \
  STEM_SHARED_AMM_REPORT="$scratch/stem.json" \
  cargo test --release --locked --features native-v1-profile --test native_store -- \
    --exact jolteon::comparison_amm::shared_amm_matches_fixture_on_four_validators --nocapture
```

The integration proof checks native weighted finality, the transaction
and receipt inclusion paths, and identical finalized Headers and receipts
from each validator. After shutdown, the verifier reopens an archive
store, serially re-executes the authenticated blocks and checks the
persisted reserves.

### Sui and Aptos

Take `sui-framework` and `move-stdlib` from `crates/sui-framework/packages`
at the Sui source revision in `sources.json`. Keep them as siblings. Use
the Aptos `move-stdlib` at its pinned node revision and the separate Aptos
9.6.0 CLI release in the source manifest. The Aptos module imports only
`std::signer`, so the build copies that exact source and the original
manifest. Runtime resolution uses the standard library already on the
cloned network. The Sui driver uses `test-publish` to deploy to the
private network using the pinned dependency sources and an ephemeral
publication record.

Run each command inside the same isolated loopback namespace and 24 GiB
resource scope used by the main study, with the repo as working directory.
Use a fresh output path for each launch.

```sh
ip link set lo up
sysctl -q -w net.ipv4.ip_local_port_range="49152 65535"
python3 shared-amm/live.py sui --seed runs/sui-state-funded-1440000 \
  --framework "$sui_source/crates/sui-framework/packages/sui-framework" \
  --work "$scratch/sui"

LD_LIBRARY_PATH="$PWD/artifacts/openssl3/usr/lib" \
  python3 shared-amm/live.py aptos --seed runs/aptos-state-bounded-1440000 \
    --framework vendor/aptos-core/aptos-move/framework/move-stdlib \
    --aptos-cli "$aptos_cli" --work "$scratch/aptos"

python3 shared-amm/oracle.py "$scratch/stem.json" \
  "$scratch/sui/observation.json" "$scratch/aptos/observation.json"
```

The Move runners submit the negative cases as transactions. They record
VM aborts from committed execution and check that subsequent reads
preserve reserves. Sui checks the transaction's checkpoint and all four
execution watermarks. Aptos compares every transaction hash, accumulator
root and both reserves at its historical ledger version on each
validator. The runners then reopen the validators and verify the final
balances. The Move observations rely on those private-node responses for
checkpoint and ledger verification.

During setup, the released Sui CLI required an explicit build environment
and a local publication record. Its JSON mode returned committed abort
digests through the error output, so the runner fetches the checkpointed
receipt to classify each abort. The Aptos release configured its
account-index transaction query differently from the archive page query.
The runner identifies the signed swap in a bounded version range on the
archive. These setup observations were collected before the conformance
result above.
