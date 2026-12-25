/**
 * Self-check for the Manpower Management page rules.
 *
 *   node test_page_rules.js
 *
 * The helpers are read out of manpower_management.js, so this fails if the
 * shipped rules change.
 */
const fs = require("fs");
const path = require("path");
const assert = require("assert");

const src = fs.readFileSync(path.join(__dirname, "manpower_management.js"), "utf8");
const from = src.indexOf("// ── Page rules");
const to = src.indexOf("// ── End of page rules");
assert.ok(from >= 0 && to > from, "page rules block not found - did the banners move?");

const names = [
	"mmNum",
	"mmSigned",
	"mmPct",
	"mmShare",
	"mmDm",
	"mmDmy",
	"mmWdm",
	"mmModel",
	"mmSpanDays",
	"mmWindow",
	"mmResize",
	"mmStepMonth",
	"mmDrag",
	"mmRangeLabel",
	"mmRows",
	"mmHistory",
	"mmFinding",
	"mmStep",
	"mmScale",
];
const R = new Function(src.slice(from, to) + `\nreturn { ${names.join(", ")} };`)();
const MINUS = "\u2212";

// Formatting.
assert.strictEqual(R.mmNum(1655.2315, 1), "1,655.2");
assert.strictEqual(R.mmNum(1532), "1,532");
assert.strictEqual(R.mmSigned(-123.23, 1), MINUS + "123.2");
assert.strictEqual(R.mmSigned(10), "+10");
assert.strictEqual(R.mmPct(40 / 1532), "2.6%");
assert.strictEqual(R.mmShare(0.05), "5%");
assert.strictEqual(R.mmShare(0.075), "7.5%");
assert.strictEqual(R.mmDmy("2026-12-24"), "24 Dec 2026");
assert.strictEqual(R.mmWdm("2026-12-24"), "Thu 24 Dec");
assert.strictEqual(R.mmRangeLabel("2026-12-27", "2026-12-31"), "27 to 31 Dec");
assert.strictEqual(R.mmRangeLabel("2026-12-27", "2027-01-02"), "27 Dec to 2 Jan");
assert.strictEqual(R.mmRangeLabel("2026-12-24", "2026-12-31", true), "24 to 31 Dec 2026");

// A year of history from 1 Dec 2025, today 24 Dec 2026, last day 31 Mar 2027: 486 days.
const iso = (k) => new Date(Date.UTC(2025, 11, 1) + k * 86400000).toISOString().slice(0, 10);
const TODAY = 388;
const N = 486;
const index = (date) => Array.from({ length: N }, (_, k) => k).find((k) => iso(k) === date);
function build(changes) {
	// changes: { "2026-12-27": [arriving, exiting], ... }; staff starts at 1,500 with 40 subcontract staff
	let staff = 1500;
	const days = [];
	for (let k = 0; k < N; k++) {
		const c = changes[iso(k)] || [0, 0];
		staff += c[0] - c[1];
		days.push([staff, 40, c[0], c[1]]);
	}
	return R.mmModel({
		start: iso(0),
		end: iso(N - 1),
		today: iso(TODAY),
		today_index: TODAY,
		days,
		required: { total: 1655.2315 },
		overtime: { recorded: true, dsot_days: 1262, day_off_ot_days: 1016, divisor: 26 },
		limits: { low: 0.05, high: 0.1 },
	});
}
assert.strictEqual(iso(TODAY), "2026-12-24");
assert.strictEqual(iso(N - 1), "2027-03-31");

const model = build({
	"2026-12-27": [10, 0],
	"2026-12-28": [5, 0],
	"2026-12-29": [0, 1],
	"2026-06-10": [3, 2],
});
assert.strictEqual(model.n, N);
assert.strictEqual(model.days[TODAY].iso, "2026-12-24");
assert.ok(model.days[TODAY - 1].past && !model.days[TODAY].past, "today is not a past day");
assert.strictEqual(Number(model.ot.toFixed(1)), 87.6); // (1,262 + 1,016) / 26
assert.strictEqual(model.monthStarts.length, 16);

// The page opens on today to the last day.
const open = R.mmWindow(model, "3m", null);
assert.deepStrictEqual([open.w0, open.w1, open.days, open.atDefault], [TODAY, N - 1, 98, true]);

// A longer period keeps the last day and adds earlier days.
const six = R.mmResize(model, open, "6m");
assert.deepStrictEqual([six.days, six.w1, model.days[six.w0].iso], [182, N - 1, "2026-10-01"]);
const twelve = R.mmResize(model, open, "12m");
assert.deepStrictEqual(
	[twelve.days, twelve.w1, model.days[twelve.w0].iso],
	[365, N - 1, "2026-04-01"]
);
const all = R.mmResize(model, open, "all");
assert.deepStrictEqual([all.w0, all.w1], [0, N - 1]);
const back = R.mmResize(model, R.mmWindow(model, "12m", 0), "3m");
assert.deepStrictEqual(
	[back.days, back.w1],
	[98, 364],
	"a shorter period keeps the last day shown"
);

// Earlier and Later move one calendar month; the ends stop them.
const earlier = R.mmStepMonth(model, open, -1);
assert.strictEqual(model.days[earlier.w0].iso, "2026-11-24");
assert.strictEqual(R.mmStepMonth(model, earlier, 1).w0, TODAY);
assert.strictEqual(R.mmStepMonth(model, open, 1).w0, TODAY, "cannot go later than the last day");
assert.strictEqual(
	R.mmStepMonth(model, R.mmWindow(model, "3m", 0), -1).w0,
	0,
	"cannot go before the first day"
);
const jan31 = R.mmWindow(model, "3m", index("2026-01-31"));
assert.strictEqual(
	model.days[R.mmStepMonth(model, jan31, 1).w0].iso,
	"2026-02-28",
	"a short month ends on its last day"
);

// Dragging the box: a share of the strip is the same share of all days, kept inside the period.
assert.strictEqual(R.mmDrag(model, open, TODAY, -0.2).w0, TODAY - 97); // a fifth of 486 days
assert.strictEqual(R.mmDrag(model, open, TODAY, 5).w0, TODAY);
assert.strictEqual(R.mmDrag(model, open, TODAY, -5).w0, 0);

// The table lists the first day and each day with a change.
const byDay = R.mmRows(model, open);
assert.strictEqual(byDay.unit, "day");
assert.deepStrictEqual(
	byDay.rows.map((r) => r.label),
	["Thu 24 Dec", "Sun 27 Dec", "Mon 28 Dec", "Tue 29 Dec"]
);
assert.deepStrictEqual(byDay.rows[1], {
	label: "Sun 27 Dec",
	arr: "+10",
	exit: "0",
	net: "+10",
	staff: "1,511",
	req: "1,655.2",
	gap: MINUS + "144.2",
});
assert.deepStrictEqual([byDay.rows[3].exit, byDay.rows[3].net], [MINUS + "1", MINUS + "1"]);

// Days before today have no total required and no gap.
const past = R.mmRows(model, R.mmWindow(model, "3m", index("2026-06-01")));
assert.deepStrictEqual(
	past.rows.map((r) => [r.label, r.arr, r.exit, r.req, r.gap]),
	[
		["Mon 1 Jun", "0", "0", "\u2013", "\u2013"],
		["Wed 10 Jun", "+3", MINUS + "2", "\u2013", "\u2013"],
	]
);

// More than 31 days with a change: by week (Sunday to Saturday), then by month.
const busy = {};
for (let k = 200; k < N; k++) busy[iso(k)] = [1, 0];
const busyModel = build(busy);
const weeks = R.mmRows(busyModel, R.mmWindow(busyModel, "3m", null));
assert.strictEqual(weeks.unit, "week");
assert.ok(weeks.rows.length <= 31);
assert.deepStrictEqual(
	weeks.rows.slice(0, 2).map((r) => r.label),
	["24 to 26 Dec", "27 Dec to 2 Jan"]
);
assert.deepStrictEqual(
	weeks.rows.slice(0, 2).map((r) => r.arr),
	["+3", "+7"]
);
const months = R.mmRows(
	busyModel,
	R.mmResize(busyModel, R.mmWindow(busyModel, "3m", null), "12m")
);
assert.strictEqual(months.unit, "month");
assert.strictEqual(months.rows.length, 12);
assert.deepStrictEqual([months.rows[0].label, months.rows[11].label], ["Apr 2026", "Mar 2027"]);
const partMonth = R.mmRows(busyModel, R.mmWindow(busyModel, "12m", 100));
assert.strictEqual(partMonth.rows[0].label, "11 to 31 Mar 2026", "a part month says which days");

// History by month: the first of each month, then today and the last day.
const history = R.mmHistory(model);
assert.strictEqual(history.length, 15);
assert.deepStrictEqual(
	[history[0].day, history[12].day, history[13].day, history[14].day],
	["1 Dec 2025", "1 Dec 2026", "24 Dec 2026", "31 Mar 2027"]
);
assert.ok(history[13].isToday && !history[12].isToday);
assert.deepStrictEqual(
	[
		history[0].staff,
		history[0].sub,
		history[0].share,
		history[0].low,
		history[0].high,
		history[0].against,
	],
	["1,500", "40", "2.7%", "75.0", "150.0", MINUS + "35.0"]
);

// Subcontract staff against the limits on the days up to today.
const finding = R.mmFinding(model);
assert.deepStrictEqual(
	[finding.days, finding.below, finding.above, finding.since],
	[TODAY + 1, TODAY + 1, 0, "2025-12-01"]
);

// Chart helpers.
assert.deepStrictEqual(R.mmScale([1519, 1548, 1655.2], false), { lo: 1500, step: 50 });
assert.deepStrictEqual(R.mmScale([40, 153.2], true), { lo: 0, step: 40 });
const line = R.mmStep(
	[{ v: 1 }, { v: 1 }, { v: 3 }],
	(d) => d.v,
	(v) => 200 - v * 10
);
assert.deepStrictEqual(line, ["0.0,190.0", "1000.0,190.0", "1000.0,170.0", "1000,170.0"]);
