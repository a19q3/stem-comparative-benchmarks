import { access } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';

export async function waitGate(directory) {
	const deadline = performance.now() + 90_000;
	while (performance.now() < deadline) {
		try {
			await access(join(directory, 'start'));
			return;
		} catch (error) {
			if (error.code !== 'ENOENT') throw error;
		}
		await sleep(25);
	}
	throw new Error('funding did not reach all four validators before the gate deadline');
}

// By default the slot remains busy through execution. An account-sequenced
// adapter can permit another submission after admission, up to its window.
export async function pace(config, slots, prepare) {
	const rows = [];
	const inFlight = new Set();
	const planned = config.rate * config.seconds;
	const started = performance.now();
	const atUs = () => Math.round((performance.now() - started) * 1000);
	const startWallUs = Math.round((performance.timeOrigin + started) * 1000);
	const endUs = config.seconds * 1_000_000;
	const window = config.position_window ?? 1;
	let peak = 0;

	async function send(slot, row) {
		try {
			const signed = await prepare(slot);
			if (slot.retired) {
				row.drop = 'slot_retired';
				return;
			}
			const elapsed = atUs();
			if (elapsed >= endUs) {
				row.drop = 'offer_closed';
				return;
			}
			row.digest = signed.digest;
			row.dispatched_us = elapsed;
			const applied = await signed.submit(() => {
				row.admitted_us = atUs();
				slot.submitting = false;
			});
			row.response_us = atUs();
			row.response = applied ? 'applied' : 'rejected';
		} catch (error) {
			// A failed response can leave the transaction's outcome unknown.
			slot.retired = true;
			row.error = String(error.message).slice(0, 400);
		} finally {
			if (row.admitted_us === undefined) slot.submitting = false;
			slot.outstanding -= 1;
		}
	}

	for (let index = 0; index < planned; index += 1) {
		const slotIndex = index % slots.length;
		const plannedUs = Math.floor(index * 1_000_000 / config.rate);
		const delayMs = (plannedUs - atUs()) / 1000;
		if (delayMs > 0) await sleep(delayMs);
		const slot = slots[slotIndex];
		const row = { ordinal: index, slot: slotIndex, planned_us: plannedUs };
		rows.push(row);
		const now = atUs();
		if (now >= endUs || now > plannedUs + 100_000) row.drop = 'schedule_expired';
		else if (slot.retired) row.drop = 'slot_retired';
		else if (slot.submitting || (slot.outstanding ?? 0) >= window) row.drop = 'slot_busy';
		else {
			slot.submitting = true;
			slot.outstanding = (slot.outstanding ?? 0) + 1;
			const job = send(slot, row).finally(() => inFlight.delete(job));
			inFlight.add(job);
			peak = Math.max(peak, inFlight.size);
		}
	}
	await Promise.all(inFlight);
	return { start_wall_us: startWallUs, end_wall_us: startWallUs + endUs, peak_in_flight: peak, rows };
}
