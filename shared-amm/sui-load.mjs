import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { pace, waitGate } from './pace.mjs';
import { SuiGrpcClient } from '@mysten/sui/grpc';
import { Ed25519Keypair } from '@mysten/sui/keypairs/ed25519';
import { Transaction, TransactionDataBuilder } from '@mysten/sui/transactions';

const client = new SuiGrpcClient({ network: 'localnet', baseUrl: 'http://127.0.0.1:9000' });

function save(directory, name, value, options = {}) {
	return writeFile(join(directory, name), `${JSON.stringify(value)}\n`, { flag: 'wx', ...options });
}

function objectRef(object) {
	return { objectId: object.objectId, version: object.version, digest: object.digest };
}

function changedRef(object) {
	if (object?.outputState !== 'ObjectWrite' || !object.outputVersion || !object.outputDigest) {
		throw new Error(`missing updated reference for ${object?.objectId ?? 'expected object'}`);
	}
	return { objectId: object.objectId, version: object.outputVersion, digest: object.outputDigest };
}

function transaction(owner, gas, price, budget) {
	const tx = new Transaction();
	tx.setSender(owner);
	tx.setGasOwner(owner);
	tx.setGasPayment([gas]);
	tx.setGasPrice(price);
	tx.setGasBudget(budget);
	return tx;
}

async function keypair(path, owner) {
	for (const entry of JSON.parse(await readFile(path, 'utf8'))) {
		const bytes = Buffer.from(entry, 'base64');
		if (bytes.length === 33 && bytes[0] === 0) {
			const signer = Ed25519Keypair.fromSecretKey(bytes.subarray(1));
			if (signer.toSuiAddress() === owner) return signer;
		}
	}
	throw new Error('funded fixture is missing its Ed25519 signer');
}

async function requiredObjects(objectIds, include) {
	const { objects } = await client.getObjects({ objectIds, include, signal: AbortSignal.timeout(10_000) });
	if (objects.length !== objectIds.length || objects.some((object, n) => object.objectId !== objectIds[n])) {
		throw new Error('gRPC object results are missing a requested reference');
	}
	return objects;
}

async function provision(config, signer, price) {
	const [pool, inventory, gas] = await requiredObjects([config.pool, config.inventory, config.gas]);
	const shared = pool.owner.Shared;
	if (!shared?.initialSharedVersion) throw new Error('benchmark pool is not a shared object');
	const funded = {
		pool: { objectId: pool.objectId, initialSharedVersion: shared.initialSharedVersion, mutable: true },
		positions: [],
		gas: [],
	};
	let gasRef = objectRef(gas);
	let inventoryRef = objectRef(inventory);
	while (funded.positions.length < config.positions) {
		const count = Math.min(32, config.positions - funded.positions.length);
		const setup = transaction(config.owner, gasRef, price, 1_000_000_000n);
		const inventoryInput = setup.objectRef(inventoryRef);
		const owner = setup.pure.address(config.owner);
		for (let index = 0; index < count; index += 1) {
			setup.moveCall({ target: `${config.package}::market::open_position`, arguments: [inventoryInput, owner] });
		}
		const funds = Array.from({ length: count }, () => setup.pure.u64(100_000_000_000n));
		const split = setup.splitCoins(setup.gas, funds);
		setup.transferObjects(funds.map((_, index) => split[index]), owner);
		const result = await client.signAndExecuteTransaction({
			transaction: setup, signer, include: { effects: true, objectTypes: true }, signal: AbortSignal.timeout(30_000),
		});
		if (result.$kind !== 'Transaction') throw new Error('funding transaction did not apply');
		const receipt = result.Transaction;
		const changes = receipt.effects.changedObjects;
		const created = changes.filter((object) => object.idOperation === 'Created');
		const positions = created.filter(({ objectId }) => receipt.objectTypes[objectId]?.endsWith('::market::Position'));
		const coins = created.filter(({ objectId }) => receipt.objectTypes[objectId]?.includes('::coin::Coin<'));
		if (positions.length !== count || coins.length !== count) {
			throw new Error(`funding created ${positions.length} positions and ${coins.length} gas coins`);
		}
		gasRef = changedRef(changes.find(({ objectId }) => objectId === gasRef.objectId));
		inventoryRef = changedRef(changes.find(({ objectId }) => objectId === inventoryRef.objectId));
		funded.digest = receipt.digest;
		funded.positions.push(...positions.map(changedRef));
		funded.gas.push(...coins.map(changedRef));
	}
	return funded;
}

async function drive(config, signer, price, setup) {
	const slots = setup.positions.map((position, index) => ({ position, gas: setup.gas[index] }));
	return pace(config, slots, async (slot) => {
		const tx = transaction(config.owner, slot.gas, price, 30_000_000n);
		tx.moveCall({ target: `${config.package}::market::swap`, arguments: [
			tx.sharedObjectRef(setup.pool), tx.objectRef(slot.position), tx.pure.bool(false),
			tx.pure.u64(config.amount), tx.pure.u64(config.minimum),
		] });
		const bytes = await tx.build();
		const { signature } = await signer.signTransaction(bytes);
		const digest = TransactionDataBuilder.getDigestFromBytes(bytes);
		return { digest, async submit() {
			const response = await client.executeTransaction({
				transaction: bytes, signatures: [signature], include: { effects: true },
				signal: AbortSignal.timeout(20_000),
			});
			const receipt = response.Transaction ?? response.FailedTransaction;
			if (receipt?.digest !== digest) throw new Error('gRPC returned a different transaction');
			const changes = receipt.effects.changedObjects;
			slot.gas = changedRef(changes.find(({ objectId }) => objectId === slot.gas.objectId));
			const updated = changes.find(({ objectId }) => objectId === slot.position.objectId);
			if (updated) slot.position = changedRef(updated);
			else if (receipt.status.success) throw new Error('successful swap omitted its position write');
			return receipt.status.success;
		} };
	});
}

const [mode, path] = process.argv.slice(2);
const config = JSON.parse(await readFile(path, 'utf8'));
if (mode === 'drive') {
	const signer = await keypair(config.keystore, config.owner);
	const { referenceGasPrice } = await client.getReferenceGasPrice({ signal: AbortSignal.timeout(10_000) });
	const price = BigInt(referenceGasPrice);
	const setup = await provision(config, signer, price);
	await save(config.output, 'setup.json', setup);
	await waitGate(config.output);
	await save(config.output, 'driver.json', await drive(config, signer, price, setup));
} else if (mode === 'state') {
	const setup = JSON.parse(await readFile(join(config.output, 'setup.json'), 'utf8'));
	const ids = [setup.pool.objectId, ...setup.positions.map(({ objectId }) => objectId)];
	const objects = [];
	for (let first = 0; first < ids.length; first += 32) {
		objects.push(...await requiredObjects(ids.slice(first, first + 32), { json: true }));
	}
	const [pool, ...positions] = objects.map(({ json }) => [Number(json.x), Number(json.y)]);
	await save(config.output, 'reserve-read.json', { pool, positions });
} else {
	throw new Error('expected a drive or state command');
}
