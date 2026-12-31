// The 22 tests as data, and the judge that decides whether what happened is what had to happen.
// Nothing here touches n8n, so tests/test_judge.mjs can feed the judge wrong outcomes and prove that it rejects them.
import { REQUIREMENTS, distinct, enquiryId, ledger, read, same, subjects, submissions } from './checks.mjs';

export const VISITOR = { name: 'Ruth Adler', email: 'ruth.adler@example.com', phone: '555-0110', message: 'Reading room, budget $16,000.' };

const VERSIONS = ['before', 'after'];
const MANUAL = 'manual start, 12 submissions';
const TWICE = `${MANUAL}, then the same 12 again`;
const FORM = 'website form (webhook)';
const title = (key, version) => `${version === 'before' ? 'must BREAK' : 'must meet'}: ${REQUIREMENTS[key].title.toLowerCase()}`;
const reject = (version, op, match) => ({ op, mode: 'reject', match, ...(op.startsWith('sheets') ? { sheet: `demo-sheet-${version}` } : {}) });
const lostReply = (version, op, match) => ({ ...reject(version, op, match), mode: 'lost_reply' });

// What each enquiry must have after run number `run` (1, 2): [rows, emails to sales, alerts].
const everySubmission = (e, run, sent) => [run * times(e, sent), run * times(e, sent), 0];
const exactlyOnce = () => [1, 1, 0];
const except = (who, cells, others) => (e, run, sent) => (who(e, sent) ? cells : others(e, run, sent));
const named = (name) => (e) => e.name === name;
const first = (e, sent) => same(e, sent[0]);
const all = (...cells) => () => cells;
export const times = (e, sent) => sent.filter((s) => same(s, e)).length;

function manual() {
	const list = [];
	for (const version of VERSIONS) {
		list.push({
			group: 'Baseline', version, start: MANUAL, runs: 1, scenario: 'Nothing goes wrong',
			expected: version === 'before' ? '12 rows, 12 emails (2 repeats go through twice)' : '10 rows, 10 emails, every row marked, expected enquiry IDs',
			each: version === 'before' ? everySubmission : exactlyOnce,
		});
	}
	const lost = [
		['The sheet refuses one save (503)', reject, 'sheets.write', 'Priya Nair', [0, 0, 0]],
		['Gmail refuses one email (503)', reject, 'gmail.draft', 'Tom Becker', [1, 0, 0]],
		['The sheet stores the row but its reply is lost', lostReply, 'sheets.write', 'Priya Nair', [1, 0, 0]],
	];
	for (const [scenario, fault, op, match, hit] of lost) {
		for (const version of VERSIONS) {
			const before = version === 'before';
			list.push({
				group: 'Lost enquiries', version, start: before ? MANUAL : TWICE, runs: before ? 1 : 2, scenario, requirement: 'lost',
				expected: title('lost', version) + (before ? `; only ${match} is hit and the run still reports success` : '; one row and one email per enquiry after the first run, and still after resending'),
				faults: [fault(version, op, match)],
				each: before ? except(named(match), hit, everySubmission) : exactlyOnce,
			});
		}
	}
	for (const version of VERSIONS) {
		list.push({
			group: 'Duplicates', version, start: TWICE, runs: 2, scenario: 'All 12 submissions are sent a second time', requirement: 'duplicate',
			expected: title('duplicate', version) + (version === 'before' ? '; 12 rows and emails, then 24' : '; 10 rows and emails after the first run, and still after resending'),
			each: version === 'before' ? everySubmission : exactlyOnce,
		});
	}
	list.push({
		group: 'Nobody knows', version: 'before', start: MANUAL, runs: 1, scenario: 'Someone renames the Phone column, whole batch', requirement: 'silent',
		expected: `${title('silent', 'before')}; 0 rows, 0 emails, 0 alerts, run reports success`,
		rename: true, each: all(0, 0, 0),
	});
	const limits = [
		['Gmail creates the draft but its reply is lost', lostReply, 'gmail.draft', 'Tom Becker', named('Tom Becker')],
		['Writing "Sales emailed" back is refused once', reject, 'sheets.update', '', first],
	];
	for (const [scenario, fault, op, match, who] of limits) {
		list.push({
			group: 'Known limits', version: 'after', start: TWICE, runs: 2, scenario, requirement: 'lost',
			expected: 'no enquiry lost, no extra row, but ONE extra email to sales with the same enquiry number, already after the first run; resending adds nothing',
			faults: [fault('after', op, match)],
			each: except(who, [1, 2, 0], exactlyOnce),
		});
	}
	return list.map((t) => ({ ...t, kind: 'batch', outcome: 'exit code 0' }));
}

function webhook() {
	const list = [];
	for (const version of VERSIONS) {
		list.push({ group: 'Baseline', version, scenario: 'One visitor sends the form', expected: 'HTTP 200, 1 row, 1 email to sales, execution "success"', each: exactlyOnce });
	}
	for (const version of VERSIONS) {
		list.push({
			group: 'Duplicates', version, scenario: 'Double click: the same form arrives twice at the same moment', requirement: 'duplicate',
			expected: title('duplicate', version), sent: [VISITOR, VISITOR], together: true,
			each: version === 'before' ? everySubmission : exactlyOnce,
		});
	}
	for (const version of VERSIONS) {
		const before = version === 'before';
		list.push({
			group: 'Nobody knows', version, requirement: 'silent', rename: true,
			scenario: before ? 'Someone renames the Phone column' : 'Someone renames the Phone column, and the first alert is refused too',
			expected: `${title('silent', version)}; execution "${before ? 'success' : 'error'}"`,
			faults: before ? [] : [{ op: 'gmail.draft', mode: 'reject', match: 'ACTION NEEDED' }],
			each: all(0, 0, before ? 0 : 1), outcome: before ? 'success' : 'error', failedStep: before ? null : 'Save to spreadsheet',
		});
	}
	for (const version of VERSIONS) {
		const before = version === 'before';
		list.push({
			group: 'Nobody knows', version, requirement: 'silent', scenario: 'Gmail keeps refusing emails to sales',
			expected: `${title('silent', version)}; the row is saved; execution "${before ? 'success' : 'error'}"`,
			faults: [{ op: 'gmail.draft', mode: 'reject', match: 'sales@example.com', times: 1000 }],
			each: all(1, 0, before ? 0 : 1), outcome: before ? 'success' : 'error', failedStep: before ? null : 'Email the sales team',
		});
	}
	list.push({
		group: 'Known limits', version: 'after', scenario: 'Gmail refuses everything, the alert included',
		expected: 'the row is saved but nobody is emailed; the only sign is an execution marked as failed',
		faults: [{ op: 'gmail.draft', mode: 'reject', times: 1000 }],
		each: all(1, 0, 0), outcome: 'error',
	});
	return list.map((t) => ({ sent: [VISITOR], outcome: 'success', ...t, kind: 'webhook', start: FORM, runs: 1 }));
}

export const SCENARIOS = [...manual(), ...webhook()];
export const sentBy = (t) => t.sent ?? submissions(t.version);

/**
 * outcome: { snapshots, codes } for a batch, { snapshots, statuses, replies } for the website form.
 * `snapshots` holds the state of the fake after EVERY run. Each one is judged on its own, enquiry by enquiry,
 * so a second run can never repair the record of the first.
 */
export function judge(t, { snapshots, codes = [], statuses = [], replies = [] }) {
	const sent = sentBy(t);
	const problems = [];
	const runs = [];
	if (snapshots.length !== t.runs) problems.push(`${snapshots.length} run(s) recorded instead of ${t.runs}`);

	snapshots.forEach((state, i) => {
		const n = i + 1;
		const world = read(state, t.version);
		const wrong = (text) => problems.push(`after run ${n}: ${text}`);
		const reported = t.kind === 'batch' ? `exit code ${codes[i]}` : statuses.join(', ');
		const wanted = t.kind === 'batch' ? t.outcome : sent.map(() => t.outcome).join(', ');
		if (reported !== wanted) wrong(`n8n reported "${reported}", expected "${wanted}"`);

		const { entries, strays } = ledger(world, state, sent);
		if (strays) wrong(`${strays} row(s) or email(s) that belong to no enquiry or went to the wrong address`);
		const enquiries = entries.map((x) => {
			const [rows, emails, alerts] = t.each(x.enquiry, n, sent);
			const id = enquiryId(x.enquiry);
			const faults = [];
			for (const [label, got, want] of [['row(s)', x.rows.length, rows], ['email(s)', x.sales.length, emails], ['alert(s)', x.alerts.length, alerts]]) {
				if (got !== want) faults.push(`${got} ${label}, expected ${want}`);
			}
			if (t.version === 'after') {
				if (x.rows.some((r) => r['Enquiry ID'] !== id)) faults.push('row carries another enquiry ID');
				const status = emails > 0 ? 'Sales emailed' : 'Saved, email still to do';
				for (const r of x.rows) if (r.Status !== status) faults.push(`row is marked "${r.Status}", expected "${status}"`);
			}
			for (const [label, drafts, subject] of [['email', x.sales, subjects.sales(t.version, x.enquiry)], ['alert', x.alerts, subjects.alert(t.version, x.enquiry)]]) {
				for (const d of drafts) if (d.subject !== subject) faults.push(`${label} subject is "${d.subject}", expected "${subject}"`);
			}
			if (t.failedStep && !x.alerts.every((d) => d.body.split('\n').includes(`Step that failed: ${t.failedStep}`))) faults.push('alert does not name the failed step');
			for (const f of faults) wrong(`${x.enquiry.name} (${id}): ${f}`);
			return { id, name: x.enquiry.name, rows: x.rows.length, emails: x.sales.length, alerts: x.alerts.length, ok: !faults.length };
		});

		let requirement = null;
		if (t.requirement) {
			const runFailed = t.kind === 'batch' ? codes[i] !== 0 : statuses.every((s) => s === 'error');
			const r = REQUIREMENTS[t.requirement].check({ world, sent, runFailed });
			requirement = { met: r.met, detail: `${r.counts}; ${r.detail}` };
			if (r.met !== (t.version === 'after')) wrong(`requirement ${r.met ? 'met, but this version has to break it' : 'BROKEN'}`);
		}
		runs.push({ run: n, reported, rows: world.rows.length, emails: world.sales.length, alerts: world.alerts.length, requirement, enquiries });
	});

	// A fault that never happened, or came too late for the first run, would make a pass meaningless.
	const faults = snapshots[0]?.faults ?? [];
	if (faults.length !== (t.faults ?? []).length || faults.some((f) => !f.fired)) problems.push('the fault did not fire in the first run');
	const last = snapshots.at(-1);
	// Any error the test did not ask for means the setup is broken, not that the workflow is.
	if (last?.errors.length) problems.push(`${last.errors.length} unexpected error(s) from the fake, first: ${last.errors[0].error}`);
	if (!last?.requests.length) problems.push('the workflow never called Sheets or Gmail');
	if (t.kind === 'webhook' && (replies.length !== sent.length || replies.some((r) => r.status !== 200))) {
		problems.push(`HTTP ${replies.map((r) => r.status).join(', ') || 'no reply'}, expected 200 for each form`);
	}

	const actual = runs.map((r) => `after run ${r.run}: ${r.reported}, ${r.rows} rows, ${r.emails} emails, ${r.alerts} alerts${r.requirement ? `, requirement ${r.requirement.met ? 'met' : 'BROKEN'} (${r.requirement.detail})` : ''}`);
	if (t.together && replies.length) actual.push(`slowest form reply ${(Math.max(...replies.map((r) => r.ms)) / 1000).toFixed(1)} s`);
	return { pass: !problems.length, problems, actual: actual.join('; '), runs };
}
