// Acceptance suite. Runs inside the pinned n8n image against the fake Google service.
// Every requirement is checked on both versions: the version before the repair has to break it
// (otherwise the test proves nothing), the version after has to keep it. What each test expects: scenarios.mjs.
import fs from 'node:fs';
import path from 'node:path';
import { executions, prepare, runBatch, sleep, startServer, stopServer, submit } from './n8n.mjs';
import { writeReport } from './report.mjs';
import { SCENARIOS, VISITOR, judge } from './scenarios.mjs';

const CONTROL = process.env.FAKE_GOOGLE_CONTROL ?? 'http://fake-google:8080';
const REPORTS = process.env.REPORTS_DIR ?? '/repo/reports';
const results = [];
const run = { startedAt: new Date(), n8n: 'unknown', image: process.env.N8N_IMAGE ?? 'unknown', commit: process.env.GIT_COMMIT || 'not recorded', aborted: null };

async function control(method, route, body) {
	const r = await fetch(CONTROL + route, { method, body: body ? JSON.stringify(body) : undefined });
	if (!r.ok) throw new Error(`fake Google ${route}: ${r.status} ${await r.text()}`);
	return r.json();
}
const snapshot = () => control('GET', '/state');

/** Runs one scenario and records the outcome. An error is a failed test, never a skipped one. */
async function test(t) {
	const started = Date.now();
	const row = { group: t.group, scenario: t.scenario, version: t.version, start: t.start, expected: t.expected, actual: '', problems: [], pass: false, seconds: 0, runs: [] };
	try {
		await control('POST', '/reset');
		for (const f of t.faults ?? []) await control('POST', '/faults', f);
		if (t.rename) await control('POST', '/rename-column', { sheet: `demo-sheet-${t.version}`, from: 'Phone', to: 'Telephone' });
		Object.assign(row, judge(t, await (t.kind === 'batch' ? batch(t) : live(t))));
	} catch (e) {
		row.pass = false;
		row.problems.push(`error: ${String(e.message).split('\n')[0]}`);
		console.error(e);
	}
	row.seconds = (Date.now() - started) / 1000;
	results.push(row);
	console.log(`${row.pass ? 'PASS' : 'FAIL'}  [${t.version}] ${t.scenario} (${row.seconds.toFixed(0)} s)\n      ${row.actual}`);
	for (const p of row.problems) console.log(`      WRONG: ${p}`);
	save(false);
}

/** Starts the workflow by hand `runs` times and reads the sheet and the drafts after every single run. */
async function batch(t) {
	const [codes, snapshots] = [[], []];
	for (let i = 0; i < t.runs; i++) {
		codes.push((await runBatch(t.version)).code);
		snapshots.push(await snapshot());
	}
	return { codes, snapshots };
}

async function live({ version, sent, together = false }) {
	const last = (await executions(version)).at(-1)?.id ?? 0;
	const replies = [];
	if (together) replies.push(...(await Promise.all(sent.map((e) => submit(version, e)))));
	else for (const e of sent) replies.push(await submit(version, e));
	const deadline = Date.now() + 300_000;
	let done = [];
	while (Date.now() < deadline) {
		done = (await executions(version, last)).filter((x) => !['new', 'running', 'waiting'].includes(x.status));
		if (done.length >= sent.length) break;
		await sleep(1000);
	}
	if (done.length < sent.length) throw new Error(`only ${done.length} of ${sent.length} executions finished in 300 s`);
	return { replies, statuses: done.map((x) => x.status), snapshots: [await snapshot()] };
}

async function waitForWebhooks() {
	for (const version of ['before', 'after']) {
		for (let i = 0; ; i++) {
			await control('POST', '/reset');
			const r = await submit(version, VISITOR);
			if (r.status === 200) break;
			if (i > 60) throw new Error(`webhook of the ${version} version answers ${r.status}`);
			await sleep(1000);
		}
		await live({ version, sent: [{ ...VISITOR, message: 'warm-up' }] });
	}
}

function save(finished) {
	writeReport(REPORTS, { ...run, finishedAt: new Date(), finished, results });
}

let server;
try {
	console.log('preparing an empty n8n ...');
	run.n8n = await prepare();
	for (const t of SCENARIOS.filter((t) => t.kind === 'batch')) await test(t);
	server = await startServer();
	await waitForWebhooks();
	for (const t of SCENARIOS.filter((t) => t.kind === 'webhook')) await test(t);
} catch (e) {
	run.aborted = String(e.message).split('\n')[0];
	console.error(e);
} finally {
	if (server) await stopServer(server);
	save(true);
	// The container runs as root; hand the report files back to whoever owns the checkout.
	const owner = fs.statSync(REPORTS);
	for (const f of ['acceptance.md', 'acceptance.json']) fs.chownSync(path.join(REPORTS, f), owner.uid, owner.gid);
}
const failed = results.filter((r) => !r.pass).length;
console.log(`\n${results.length - failed} of ${results.length} as expected${run.aborted ? `, ABORTED: ${run.aborted}` : ''}\nreport: reports/acceptance.md`);
process.exit(failed || run.aborted || results.length !== SCENARIOS.length ? 1 : 0);
