import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import {
	Account, Aptos, AptosConfig, Ed25519PrivateKey, Network, generateUserTransactionHash,
} from '@aptos-labs/ts-sdk';
import { pace, waitGate } from './pace.mjs';

const [mode, settings] = process.argv.slice(2);
if (mode !== 'drive') throw new Error('expected the Aptos drive command');
const config = JSON.parse(await readFile(settings, 'utf8'));
if (!/^http:\/\/127\.0\.0\.1:\d+\/v1$/.test(config.fullnode)) {
	throw new Error('a private Aptos validator endpoint is required');
}
const client = new Aptos(new AptosConfig({ network: Network.CUSTOM, fullnode: config.fullnode }));
const publisherAddress = `0x${config.publisher.slice(2).padStart(64, '0')}`;
const module = `${publisherAddress}::market`;
const root = Account.fromPrivateKey({
	privateKey: new Ed25519PrivateKey(Buffer.from((await readFile(config.key_file, 'utf8')).trim(), 'hex')),
	address: publisherAddress,
});

async function prepare(account, data, sequence, maxGasAmount = 20_000) {
	const transaction = await client.transaction.build.simple({
		sender: account.accountAddress, data,
		options: { accountSequenceNumber: sequence, gasUnitPrice: 100, maxGasAmount },
	});
	const senderAuthenticator = client.transaction.sign({ signer: account, transaction });
	return { transaction, senderAuthenticator };
}

async function execute(signed, admitted = () => {}, expectedDigest) {
	const pending = await client.transaction.submit.simple(signed);
	if (expectedDigest && pending.hash !== expectedDigest) {
		throw new Error('Aptos admitted a different transaction digest');
	}
	admitted();
	const output = await client.waitForTransaction({
		transactionHash: pending.hash, options: { checkSuccess: false, timeoutSecs: 20 },
	});
	if (output.type !== 'user_transaction' || output.hash !== pending.hash) {
		throw new Error('Aptos returned an unexpected transaction');
	}
	return output;
}

async function readValidator(path = '') {
	const response = await fetch(`${config.fullnode}${path}`, { signal: AbortSignal.timeout(5000) });
	if (!response.ok) throw new Error(`Aptos ledger read returned HTTP ${response.status}`);
	return response.json();
}

async function observeLedger(fresh) {
	// The SDK caches the ledger head for transaction construction. A completion
	// observer needs the current head to release positions as transactions execute.
	const ledger = fresh ? readValidator : () => client.getLedgerInfo();
	const transactions = fresh
		? (start, limit) => readValidator(`/transactions?start=${start}&limit=${limit}`)
		: (offset, limit) => client.getTransactions({ options: { offset, limit } });
	let next = BigInt((await ledger()).ledger_version) + 1n;
	const waiting = new Map();
	let stopped = false;
	let failure;
	const run = (async () => {
		while (!stopped) {
			const latest = BigInt((await ledger()).ledger_version);
			while (next <= latest) {
				const limit = Number(latest + 1n - next < 100n ? latest + 1n - next : 100n);
				const page = await transactions(next, limit);
				if (!page.length || page.length > limit) throw new Error('incomplete ledger observation page');
				for (const row of page) {
					if (BigInt(row.version) !== next) throw new Error('ledger observer lost its cursor');
					waiting.get(row.hash)?.resolve(row);
					next += 1n;
				}
			}
			if (!stopped) await sleep(25);
		}
	})().catch((error) => {
		failure = error;
		for (const entry of waiting.values()) entry.reject(error);
	});
	return {
		async execute(signed, digest, admitted) {
			if (failure) throw failure;
			let timer;
			const settled = new Promise((resolve, reject) => {
				waiting.set(digest, { resolve, reject });
				timer = setTimeout(() => reject(new Error('ledger observation timed out')), 20_000);
			});
			settled.catch(() => {});
			try {
				const pending = await client.transaction.submit.simple(signed);
				if (pending.hash !== digest) throw new Error('Aptos admitted a different transaction digest');
				admitted();
				return await settled;
			} finally {
				waiting.delete(digest);
				clearTimeout(timer);
			}
		},
		async stop() {
			stopped = true;
			await run;
			if (failure) throw failure;
		},
	};
}

const traders = Array.from({ length: config.positions }, () => Account.generate());
const addresses = traders.map((account) => account.accountAddress.toString());
const setup = [];
for (let first = 0; first < traders.length; first += 32) {
	const group = traders.slice(first, first + 32);
	const funding = await execute(await prepare(root, {
		function: '0x1::aptos_account::batch_transfer',
		functionArguments: [addresses.slice(first, first + group.length), group.map(() => 100_000_000)],
	}, undefined, 200_000));
	if (!funding.success) throw new Error(`funding failed: ${funding.vm_status}`);
	const receipts = await Promise.all(group.map(async (account) => {
		const registration = await execute(await prepare(account, { function: `${module}::open_position` }));
		if (!registration.success) throw new Error(`position registration failed: ${registration.vm_status}`);
		return registration;
	}));
	setup.push(...receipts);
}
const initial = Math.max(...setup.map(({ version }) => Number(version)));
const observer = config.response_mode === 'sdk'
	? null
	: await observeLedger(config.response_mode === 'rest-ledger');
await writeFile(join(config.output, 'setup.json'), JSON.stringify({ initial, addresses }), { flag: 'wx' });
await waitGate(config.output);

const slots = traders.map((account, index) => ({ account, nextSequence: BigInt(setup[index].sequence_number) + 1n }));
const swaps = { function: `${module}::swap`, functionArguments: [false, config.amount, config.minimum] };
const observation = await pace(config, slots, async (slot) => {
	const sequence = slot.nextSequence;
	const signed = await prepare(slot.account, swaps, sequence);
	const digest = generateUserTransactionHash(signed);
	return { digest, async submit(admitted) {
		const reserveSequence = () => {
			slot.nextSequence = sequence + 1n;
			admitted();
		};
		const result = await (observer
			? observer.execute(signed, digest, reserveSequence)
			: execute(signed, reserveSequence, digest));
		if (result.hash !== digest || BigInt(result.sequence_number) !== sequence) {
			throw new Error('Aptos returned a different swap digest or sequence');
		}
		return result.success;
	} };
}).finally(() => observer?.stop());
await writeFile(join(config.output, 'driver.json'), JSON.stringify(observation), { flag: 'wx' });
