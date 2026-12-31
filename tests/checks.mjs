// The requirements, written once and applied to both versions, plus helpers to read the fake's state.
import crypto from 'node:crypto';
import { renderWorkflow } from './n8n.mjs';

const norm = (e) => [e.name, e.email, e.phone, e.message].map((v) => String(v ?? '').trim()).join('|').toLowerCase().replace(/\s+/g, ' ');

/** The 12 test submissions, read from the workflow file itself so the two can never drift apart. */
export function submissions(version) {
	const node = renderWorkflow(version).nodes.find((n) => n.name === '12 test submissions');
	const expression = node.parameters.assignments.assignments[0].value;
	return new Function(`return ${expression.replace(/^=\{\{/, '').replace(/\}\}$/, '')}`)();
}

export const enquiryId = (e) => 'Q-' + crypto.createHash('sha256').update(norm(e)).digest('hex').slice(0, 10).toUpperCase();
export const distinct = (list) => [...new Map(list.map((e) => [norm(e), e])).values()];

/** The whole subject line each email must have, enquiry ID included. The version before has no IDs. */
export const subjects = {
	sales: (version, e) => `New enquiry: ${e.name.trim()}${version === 'after' ? ` (${enquiryId(e)})` : ''}`,
	alert: (version, e) => `ACTION NEEDED: enquiry from ${e.name.trim()} (${enquiryId(e)})`,
};

export const same = (a, b) => norm(a) === norm(b);

const rowKey = (r) => norm({ name: r.Name, email: r.Email, phone: r.Phone ?? r.Telephone, message: r.Message });
const field = (body, label) => body.match(new RegExp(`^${label}: ?(.*)$`, 'm'))?.[1] ?? '';
const draftKey = (d) => norm({ name: field(d.body, 'Name'), email: field(d.body, 'Email'), phone: field(d.body, 'Phone'), message: field(d.body, 'Message') });

// Exactly this one recipient and nobody in copy. Anything else belongs to no one and is counted as a stray.
const onlyTo = (address) => (d) => d.to === address && !d.cc && !d.bcc;

export function read(state, version) {
	const rows = state.sheets[`demo-sheet-${version}`].rows;
	const sales = state.drafts.filter(onlyTo('sales@example.com'));
	const alerts = state.drafts.filter(onlyTo('owner@example.com'));
	return { rows, sales, alerts, rowKeys: rows.map(rowKey), salesKeys: sales.map(draftKey), alertKeys: alerts.map(draftKey) };
}

/** Rows, emails and alerts of each different enquiry, plus the number that belong to none of them. */
export function ledger(world, state, sent) {
	const entries = distinct(sent).map((enquiry) => {
		const mine = (list, keys) => list.filter((_, i) => keys[i] === norm(enquiry));
		return { enquiry, rows: mine(world.rows, world.rowKeys), sales: mine(world.sales, world.salesKeys), alerts: mine(world.alerts, world.alertKeys) };
	});
	const claimed = entries.reduce((n, x) => n + x.rows.length + x.sales.length + x.alerts.length, 0);
	return { entries, strays: world.rows.length + state.drafts.length - claimed };
}

const names = (list) => list.map((e) => e.name).join(', ');
const extra = (keys) => keys.length - new Set(keys).size;

// Each requirement returns { met, counts, detail }. The same code judges the version before and after the repair.
export const REQUIREMENTS = {
	lost: {
		title: 'Every enquiry is in the sheet and sales has an email about it',
		check: ({ world, sent }) => {
			const noRow = distinct(sent).filter((e) => !world.rowKeys.includes(norm(e)));
			const noMail = distinct(sent).filter((e) => !world.salesKeys.includes(norm(e)));
			return {
				met: !noRow.length && !noMail.length,
				counts: `${noRow.length} without a row, ${noMail.length} without an email`,
				detail: `not in the sheet: ${names(noRow) || 'none'}; no email to sales: ${names(noMail) || 'none'}`,
			};
		},
	},
	duplicate: {
		title: 'The same enquiry is in the sheet once and sales is emailed once',
		check: ({ world, sent }) => {
			const [r, m] = [extra(world.rowKeys), extra(world.salesKeys)];
			const complete = distinct(sent).every((e) => world.rowKeys.includes(norm(e)) && world.salesKeys.includes(norm(e)));
			return { met: r === 0 && m === 0 && complete, counts: `${r} extra rows, ${m} extra emails`, detail: `all enquiries present: ${complete ? 'yes' : 'NO'}` };
		},
	},
	silent: {
		title: 'An enquiry that cannot be handled marks the run as failed and alerts a person',
		check: ({ world, sent, runFailed }) => {
			const stuck = distinct(sent).filter((e) => !world.rowKeys.includes(norm(e)) || !world.salesKeys.includes(norm(e)));
			const untold = stuck.filter((e) => !world.alertKeys.includes(norm(e)));
			return {
				met: stuck.length > 0 && runFailed && !untold.length,
				counts: `${stuck.length} not handled, ${world.alerts.length} alerts`,
				detail: `run reported ${runFailed ? 'failure' : 'success'}`,
			};
		},
	},
};
