// Tests of the tests: the judge has to accept the expected outcome of every scenario and reject the near misses.
// Outcomes are made up here. No n8n, no fake server:  node --test tests/test_judge.mjs
import assert from 'node:assert/strict';
import test from 'node:test';
import { distinct, enquiryId, same } from './checks.mjs';
import { render } from './report.mjs';
import { SCENARIOS, judge, sentBy } from './scenarios.mjs';

const find = (version, scenario, kind = 'batch') => {
	const hits = SCENARIOS.filter((t) => t.version === version && t.kind === kind && t.scenario.startsWith(scenario));
	assert.equal(hits.length, 1, `${version} / ${scenario}`);
	return hits[0];
};

/** The state of the fake when every enquiry has exactly the given [rows, emails, alerts]. */
function state(t, cells) {
	const rows = [];
	const drafts = [];
	for (const e of distinct(sentBy(t))) {
		const [r, m, a] = cells(e);
		const id = enquiryId(e);
		const after = t.version === 'after';
		const body = `Name: ${e.name}\nEmail: ${e.email}\nPhone: ${e.phone}\nMessage: ${e.message}`;
		const row = { Name: e.name, Email: e.email, [t.rename ? 'Telephone' : 'Phone']: e.phone, Message: e.message };
		if (after) Object.assign(row, { 'Enquiry ID': id, Status: m ? 'Sales emailed' : 'Saved, email still to do' });
		for (let i = 0; i < r; i++) rows.push({ ...row });
		for (let i = 0; i < m; i++) drafts.push({ to: 'sales@example.com', subject: `New enquiry: ${e.name}${after ? ` (${id})` : ''}`, body });
		for (let i = 0; i < a; i++) drafts.push({ to: 'owner@example.com', subject: `ACTION NEEDED: enquiry from ${e.name} (${id})`, body: `Step that failed: ${t.failedStep ?? 'Email the sales team'}\n${body}` });
	}
	return { sheets: { [`demo-sheet-${t.version}`]: { rows } }, drafts, faults: (t.faults ?? []).map((f) => ({ ...f, fired: 1 })), errors: [], requests: [{}] };
}

function ideal(t) {
	const sent = sentBy(t);
	const snapshots = Array.from({ length: t.runs }, (_, i) => state(t, (e) => t.each(e, i + 1, sent)));
	if (t.kind === 'batch') return { snapshots, codes: snapshots.map(() => 0) };
	return { snapshots, statuses: sent.map(() => t.outcome), replies: sent.map(() => ({ status: 200, ms: 10 })) };
}

function rejects(t, outcome, reason) {
	const v = judge(t, outcome);
	assert.equal(v.pass, false, `accepted: ${t.version} / ${t.scenario}`);
	assert.match(v.problems.join('\n'), reason);
	return v;
}

test('there are 22 scenarios and each accepts its expected outcome', () => {
	assert.equal(SCENARIOS.length, 22);
	for (const t of SCENARIOS) assert.deepEqual(judge(t, ideal(t)).problems, [], `${t.version} / ${t.scenario}`);
});

test('renamed column, before: a crash with 0 rows, 0 emails and 0 alerts is not "nobody knows"', () => {
	const t = find('before', 'Someone renames the Phone column');
	rejects(t, { ...ideal(t), codes: [1] }, /after run 1: n8n reported "exit code 1", expected "exit code 0"/);
});

test('website form, before: a failed execution is not "nobody knows"', () => {
	for (const scenario of ['Someone renames', 'Gmail keeps refusing']) {
		const t = find('before', scenario, 'webhook');
		rejects(t, { ...ideal(t), statuses: ['error'] }, /n8n reported "error", expected "success"/);
	}
});

test('any other exit code or execution status fails, in every scenario and every run', () => {
	for (const t of SCENARIOS) {
		const good = ideal(t);
		const reports = t.kind === 'batch' ? 'codes' : 'statuses';
		good[reports].forEach((value, i) => {
			const other = t.kind === 'batch' ? 1 : value === 'success' ? 'error' : 'success';
			rejects(t, { ...good, [reports]: good[reports].with(i, other) }, /n8n reported/);
		});
	}
});

test('an enquiry missed by the first run fails even if the second run fills the gap', () => {
	const twice = SCENARIOS.filter((t) => t.runs === 2);
	assert.equal(twice.length, 7);
	for (const t of twice) {
		const sent = sentBy(t);
		for (const missed of distinct(sent)) {
			for (const gap of ['row and email', 'email only']) {
				const good = ideal(t);
				const first = state(t, (e) => {
					const cells = t.each(e, 1, sent);
					return !same(e, missed) ? cells : [gap === 'email only' ? cells[0] : 0, 0, 0];
				});
				const v = rejects(t, { ...good, snapshots: [first, good.snapshots[1]] }, new RegExp(`after run 1: ${missed.name} \\(${enquiryId(missed)}\\): 0 `));
				assert.ok(!v.problems.some((p) => p.startsWith('after run 2')));
			}
		}
	}
});

test('right totals with the wrong enquiries fail', () => {
	const t = find('after', 'All 12 submissions');
	const [a, b] = distinct(sentBy(t));
	const swapped = state(t, (e) => (same(e, a) ? [2, 2, 0] : same(e, b) ? [0, 0, 0] : [1, 1, 0]));
	assert.equal(swapped.drafts.length, 10);
	rejects(t, { ...ideal(t), snapshots: [swapped, swapped] }, /2 row\(s\), expected 1/);
});

test('a fault that only fires in the second run, or never, fails', () => {
	for (const t of SCENARIOS.filter((t) => t.faults?.length)) {
		const good = ideal(t);
		good.snapshots[0].faults[0].fired = 0;
		rejects(t, good, /fault did not fire in the first run/);
	}
});

test('a missing snapshot, a stray row, an unmarked row and a wrong enquiry ID fail', () => {
	const t = find('after', 'All 12 submissions');
	const good = ideal(t);
	rejects(t, { ...good, snapshots: good.snapshots.slice(1) }, /1 run\(s\) recorded instead of 2/);
	for (const [change, reason] of [
		[(rows) => rows.push({ ...rows[0], Name: 'Somebody Else' }), /belong to no enquiry/],
		[(rows) => (rows[3].Status = 'Saved, email still to do'), /row is marked/],
		[(rows) => (rows[3]['Enquiry ID'] = 'Q-0000000000'), /another enquiry ID/],
	]) {
		const o = ideal(t);
		change(o.snapshots[0].sheets['demo-sheet-after'].rows);
		rejects(t, o, reason);
	}
});

// Each change is applied to every email of that kind, in every scenario and every run that has one.
const rejectsEveryDraft = (address, change, reason) => {
	let tried = 0;
	for (const t of SCENARIOS) {
		ideal(t).snapshots.forEach((s, run) => s.drafts.forEach((d, i) => {
			if (d.to !== address) return;
			const o = ideal(t);
			if (change(o.snapshots[run].drafts[i], t) === false) return;
			rejects(t, o, reason);
			tried++;
		}));
	}
	assert.ok(tried > 0);
};

test('an email to sales with one digit too many in the enquiry ID fails', () => {
	const t = find('after', 'All 12 submissions');
	const o = ideal(t);
	const d = o.snapshots[0].drafts.find((x) => x.subject.includes('Priya Nair'));
	d.subject = d.subject.replace('Q-332A7AEA78', 'Q-332A7AEA780');
	assert.ok(d.subject.endsWith('(Q-332A7AEA780)'));
	rejects(t, o, /after run 1: Priya Nair .*email subject is "New enquiry: Priya Nair \(Q-332A7AEA780\)"/);
	rejectsEveryDraft('sales@example.com', (x, s) => s.version === 'after' && void (x.subject = x.subject.replace(/\)$/, '0)')), /email subject is/);
});

test('an alert with another enquiry ID fails', () => {
	rejectsEveryDraft('owner@example.com', (d) => void (d.subject = d.subject.replace(/Q-[0-9A-F]{10}/, 'Q-0000000000')), /alert subject is ".*Q-0000000000/);
});

test('an email to sales at an address that only contains the right one fails', () => {
	const t = find('after', 'All 12 submissions');
	const o = ideal(t);
	o.snapshots[0].drafts[0].to = 'other-sales@example.com';
	const v = rejects(t, o, /after run 1: .*0 email\(s\), expected 1/);
	assert.equal(v.runs[0].requirement.met, false);
	for (const to of ['other-sales@example.com', 'sales@example.com.au', 'sales@example.com, x@example.com', '']) {
		rejectsEveryDraft('sales@example.com', (d) => void (d.to = to), /went to the wrong address/);
	}
});

test('an alert to an address that only contains the right one fails', () => {
	const t = find('after', 'Someone renames the Phone column', 'webhook');
	const o = ideal(t);
	o.snapshots[0].drafts[0].to = 'not-owner@example.com';
	const v = rejects(t, o, /0 alert\(s\), expected 1/);
	assert.equal(v.runs[0].requirement.met, false);
	for (const to of ['not-owner@example.com', 'owner@example.com, x@example.com', 'sales@example.com']) {
		rejectsEveryDraft('owner@example.com', (d) => void (d.to = to), /0 alert\(s\), expected 1/);
	}
});

test('a hidden copy, a changed subject and an alert naming another step fail', () => {
	for (const address of ['sales@example.com', 'owner@example.com']) {
		for (const field of ['cc', 'bcc']) rejectsEveryDraft(address, (d) => void (d[field] = 'x@example.com'), /went to the wrong address/);
		rejectsEveryDraft(address, (d) => void (d.subject += ' '), /subject is/);
	}
	rejectsEveryDraft('owner@example.com', (d) => void (d.body = d.body.replace(/^(Step that failed: .*)$/m, '$1 2')), /does not name the failed step/);
});

test('the report shows both runs of every enquiry', () => {
	const t = find('after', 'All 12 submissions');
	const good = ideal(t);
	const missed = distinct(sentBy(t))[4];
	const first = state(t, (e) => (same(e, missed) ? [0, 0, 0] : [1, 1, 0]));
	const row = { ...t, seconds: 1, ...judge(t, { ...good, snapshots: [first, good.snapshots[1]] }) };
	const text = render({ results: [row], startedAt: 0, finishedAt: 0, finished: true, aborted: null, n8n: '-', image: '-', commit: '-' });
	assert.ok(text.includes(`| ${missed.name} | \`${enquiryId(missed)}\` | 0 / 0 **unexpected** | 1 / 1 |`));
	assert.ok(text.includes('0 passed, 1 failed'));
});
