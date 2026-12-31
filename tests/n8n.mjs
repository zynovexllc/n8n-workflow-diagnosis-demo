// Prepares an empty n8n (credentials, both workflows) and drives it. Runs inside the n8n image.
//   node tests/n8n.mjs --serve    prepare, then keep n8n running (used by compose.demo.yml)
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const HOME = process.env.N8N_USER_FOLDER ?? '/tmp/n8n';
const PORT = process.env.N8N_PORT ?? '5678';
export const BASE = `http://127.0.0.1:${PORT}`;
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// The repository's workflow files keep their placeholders, so they can be imported into any n8n.
// These copies point them at the fake, and give each version its own webhook path so both can be live.
export const WORKFLOWS = {
	before: { id: 'demoEnquiriesBefore', sheet: 'demo-sheet-before', path: 'demo-enquiry-before' },
	after: { id: 'demoEnquiriesAfter', sheet: 'demo-sheet-after', path: 'demo-enquiry-after' },
};

export function renderWorkflow(version) {
	const w = WORKFLOWS[version];
	let text = fs.readFileSync(path.join(ROOT, 'workflows', `demo-enquiries-${version}.json`), 'utf8');
	const swaps = {
		YOUR_SPREADSHEET_ID: w.sheet,
		YOUR_SHEET_TAB_NAME: 'Enquiries',
		YOUR_GOOGLE_SHEETS_CREDENTIAL_ID: 'fakeSheetsLogin',
		YOUR_GMAIL_CREDENTIAL_ID: 'fakeGmailLogin',
	};
	for (const [from, to] of Object.entries(swaps)) {
		if (!text.includes(from)) throw new Error(`${version}: "${from}" not found in the workflow file`);
		text = text.replaceAll(from, to);
	}
	const workflow = JSON.parse(text);
	workflow.nodes.find((n) => n.name === 'Website form').parameters.path = w.path;
	return workflow;
}

// Made-up values that only the fake accepts. They open nothing.
function credentials() {
	const data = {
		clientId: 'fake-client-id',
		clientSecret: 'fake-client-secret',
		oauthTokenData: { access_token: 'fake-access-token', refresh_token: 'fake-refresh-token', token_type: 'Bearer' },
	};
	return [
		{ id: 'fakeSheetsLogin', name: 'Fake Google Sheets', type: 'googleSheetsOAuth2Api', data },
		{ id: 'fakeGmailLogin', name: 'Fake Gmail', type: 'gmailOAuth2', data },
	];
}

/** Runs one n8n CLI command and returns its exit code and output. */
export function cli(args, { timeoutMs = 120_000 } = {}) {
	return new Promise((resolve, reject) => {
		const child = spawn('n8n', args, { stdio: ['ignore', 'pipe', 'pipe'] });
		let output = '';
		child.stdout.on('data', (d) => (output += d));
		child.stderr.on('data', (d) => (output += d));
		const timer = setTimeout(() => {
			child.kill('SIGKILL');
			reject(new Error(`n8n ${args[0]} did not finish in ${timeoutMs / 1000} s\n${output.slice(-2000)}`));
		}, timeoutMs);
		child.on('error', reject);
		child.on('close', (code) => {
			clearTimeout(timer);
			resolve({ code, output });
		});
	});
}

async function must(args) {
	const r = await cli(args);
	if (r.code !== 0) throw new Error(`n8n ${args[0]} failed (exit ${r.code})\n${r.output.slice(-3000)}`);
	return r.output;
}

export async function startServer({ inherit = false } = {}) {
	const log = path.join(HOME, 'server.log');
	const out = inherit ? 'inherit' : fs.openSync(log, 'a');
	const child = spawn('n8n', ['start'], { stdio: ['ignore', out, out] });
	let exited = false;
	child.on('close', () => (exited = true));
	for (let i = 0; i < 180; i++) {
		if (exited) throw new Error(`n8n stopped while starting\n${inherit ? '' : fs.readFileSync(log, 'utf8').slice(-3000)}`);
		const ok = await fetch(`${BASE}/healthz/readiness`).then((r) => r.ok, () => false);
		if (ok) return child;
		await sleep(1000);
	}
	child.kill('SIGKILL');
	throw new Error('n8n did not become ready in 180 s');
}

export function stopServer(child) {
	return new Promise((resolve) => {
		const timer = setTimeout(() => child.kill('SIGKILL'), 45_000);
		child.on('close', () => {
			clearTimeout(timer);
			resolve();
		});
		child.kill('SIGTERM');
	});
}

export async function prepare() {
	fs.mkdirSync(HOME, { recursive: true });
	const version = (await must(['--version'])).trim().split('\n').pop();
	// n8n 3.x creates its keys and database on the first start; the import commands need them.
	await stopServer(await startServer());
	const tmp = fs.mkdtempSync(path.join(HOME, 'import-'));
	fs.writeFileSync(path.join(tmp, 'credentials.json'), JSON.stringify(credentials()), { mode: 0o600 });
	await must(['import:credentials', `--input=${tmp}/credentials.json`]);
	for (const v of Object.keys(WORKFLOWS)) {
		fs.writeFileSync(path.join(tmp, `${v}.json`), JSON.stringify(renderWorkflow(v)));
		await must(['import:workflow', `--input=${tmp}/${v}.json`]);
		await must(['publish:workflow', `--id=${WORKFLOWS[v].id}`]);
	}
	fs.rmSync(tmp, { recursive: true });
	return version;
}

/** Same start as "Execute workflow" on the canvas: the manual trigger and its 12 test submissions. */
export function runBatch(version) {
	return cli(['execute', `--id=${WORKFLOWS[version].id}`], { timeoutMs: 900_000 });
}

export async function submit(version, body) {
	const started = Date.now();
	const r = await fetch(`${BASE}/webhook/${WORKFLOWS[version].path}`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify(body),
		signal: AbortSignal.timeout(240_000),
	});
	await r.text();
	return { status: r.status, ms: Date.now() - started };
}

/** Execution records as n8n stored them (read-only look at its own database). */
export async function executions(version, afterId = 0) {
	const { DatabaseSync } = await import('node:sqlite');
	const db = new DatabaseSync(path.join(HOME, '.n8n', 'database.sqlite'), { readOnly: true });
	try {
		return db
			.prepare('SELECT id, status FROM execution_entity WHERE workflowId = ? AND id > ? ORDER BY id')
			.all(WORKFLOWS[version].id, afterId)
			.map((r) => ({ id: Number(r.id), status: String(r.status) }));
	} finally {
		db.close();
	}
}

if (process.argv.includes('--serve')) {
	await prepare();
	const child = await startServer({ inherit: true });
	fs.writeFileSync('/tmp/demo-ready', 'ok');
	for (const s of ['SIGTERM', 'SIGINT']) process.on(s, () => child.kill('SIGTERM'));
	child.on('close', (code) => process.exit(code ?? 0));
}
