use super::*;
use ckb_types::bytes::Bytes;
use serde::Deserialize;

use super::super::lineage::fund_amm_market;

#[derive(Deserialize)]
struct Cases {
    pool: [u64; 2],
    position: [u64; 2],
    actions: Vec<Action>,
}

#[derive(Deserialize)]
struct Action {
    label: String,
    sell_y: bool,
    amount: u64,
    minimum: u64,
}

fn include(clients: &[Client], verifier: &Store, tx: &Transaction) -> Result<(u64, Value)> {
    let archive = clients.last().context("missing native archive")?;
    let first = archive.status()?.height + 1;
    clients[0].submit(tx)?;
    let id = hex::encode(tx.id(verifier.network()).as_slice());
    let (height, index) = poll("shared AMM execution", WAIT, || {
        for height in first..=archive.status()?.height {
            let ids = super::super::keeper_load::transactions(archive, height)?;
            if let Some(index) = ids.iter().position(|item| item == &id) {
                return Ok(Some((height, u32::try_from(index)?)));
            }
        }
        Ok(None)
    })?;
    Ok((height, prove_execution(clients, verifier, height, index, tx, None)?))
}

fn reserves(store: &Store, id: &ckb_types::packed::Byte32) -> Result<[u64; 2]> {
    let (_, cell, _) = store.prove_current_lineage(id)?.head.context("missing reserve Head")?;
    let data = cell.cell.data();
    Ok([u128::from_le_bytes(data[..16].try_into()?).try_into()?, u128::from_le_bytes(data[16..32].try_into()?).try_into()?])
}

#[test]
fn shared_amm_matches_fixture_on_four_validators() -> Result<()> {
    let cases = std::env::var_os("STEM_SHARED_AMM_CASES").context("fixture path")?;
    let output = std::env::var_os("STEM_SHARED_AMM_REPORT").context("report path")?;
    let cases: Cases = serde_json::from_slice(&fs::read(cases)?)?;
    let mut fixture = Fixture::new()?;
    let market = fund_amm_market(&mut fixture, cases.actions.len(), 1, 1, cases.position[0].into())?;
    let temp = tempfile::tempdir()?;
    let (replicas, clients) = start_network_configured(
        &mut fixture,
        temp.path(),
        4,
        NetworkOptions { interval_ms: 100, timeout_ms: 2000, vm_workers: 2, history_window: None, storage_metrics: false },
    )?;
    let mut verifier = Store::open(&temp.path().join("replay"), &fixture.spec, Retention::Archive)?;
    include(&clients, &verifier, &market.register(&fixture, 0)?)?;
    let (mut previous, _) = include(&clients, &verifier, &market.register(&fixture, 1)?)?;
    let registration_height = previous;
    let mut executions = Vec::new();
    for (index, action) in cases.actions.iter().enumerate() {
        let mut payload = [0u8; 33];
        payload[..16].copy_from_slice(&u128::from(action.amount).to_le_bytes());
        payload[16..32].copy_from_slice(&u128::from(action.minimum).to_le_bytes());
        payload[32] = u8::from(action.sell_y);
        let transaction = market.signed_payload(&fixture, index, &[0, 1], (0, u64::MAX), Bytes::from(payload.to_vec()))?;
        let (next, proof) = include(&clients, &verifier, &transaction)?;
        assert!(next > previous);
        let receipt = Receipt::decode(&bytes(&proof["replicas"][0], "receipt")?)?;
        let outcome = match Outcome::decode(&receipt.protocol_result)? {
            Outcome::Applied => "applied",
            Outcome::Rejected => "rejected",
            other => anyhow::bail!("unexpected market outcome {other:?}"),
        };
        executions.push((next, action.label.clone(), outcome, proof));
        previous = next;
    }
    drop(replicas);
    let archive = Store::open(&temp.path().join("node-3/db"), &fixture.spec, Retention::Archive)?;
    let mut rows = Vec::new();
    for next in 1..=previous {
        let header = archive.header(next)?.context("archive Header")?;
        let (txs, receipts) = archive.execution(next)?.context("archive body")?;
        let replay = verifier.prepare(&txs, header.context.timestamp_ms, false)?;
        assert_eq!((replay.header(), replay.receipts()), (&header, receipts.as_slice()));
        verifier.commit(replay)?;
        if next == registration_height {
            assert_eq!(reserves(&verifier, &market.ids[0])?, cases.pool);
            assert_eq!(reserves(&verifier, &market.ids[1])?, cases.position);
        }
        if let Some((_, label, outcome, proof)) = executions.iter().find(|row| row.0 == next) {
            rows.push(json!({"label": label, "outcome": outcome, "height": next, "proof": proof,
                             "pool": reserves(&verifier, &market.ids[0])?,
                             "position": reserves(&verifier, &market.ids[1])?}));
        }
    }
    assert_eq!(rows.len(), cases.actions.len());
    for id in &market.ids[..2] {
        assert_eq!(reserves(&archive, id)?, reserves(&verifier, id)?);
    }
    fs::write(
        output,
        serde_json::to_vec_pretty(&json!({
            "chain": "Stem", "validators": 4, "replayed_heights": previous, "rows": rows,
        }))?,
    )?;
    Ok(())
}
