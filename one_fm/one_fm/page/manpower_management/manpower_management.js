// Copyright (c) 2026, One FM and contributors
// For license information, please see license.txt

// Manpower Management (phase 1)
// A read-only page: how many people the contracts require, how many staff the
// company has, and what will change from staff arriving and staff exiting.
// One "Dates shown" bar drives both charts and the table. Every figure comes
// from one call to get_data(); the Explanations tab says where each is read
// from and how it is calculated. Nothing is estimated.

const MM_API = "one_fm.one_fm.page.manpower_management.manpower_management.get_data";

// ── Page rules
// Pure helpers, with no DOM and no frappe, so test_page_rules.js can run them in node.
const MM_DAY = 86400000;
const MM_MON = [
	"Jan",
	"Feb",
	"Mar",
	"Apr",
	"May",
	"Jun",
	"Jul",
	"Aug",
	"Sep",
	"Oct",
	"Nov",
	"Dec",
];
const MM_WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MM_MAX_ROWS = 31;

function mmUtc(iso) {
	const p = iso.split("-");
	return Date.UTC(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
}
function mmNum(x, digits) {
	const d = digits || 0;
	return Number(x).toLocaleString("en-US", {
		minimumFractionDigits: d,
		maximumFractionDigits: d,
	});
}
function mmSigned(x, digits) {
	const r = Number(Number(x).toFixed(digits || 0));
	return (r < 0 ? "\u2212" : "+") + mmNum(Math.abs(r), digits);
}
function mmPct(x) {
	return (Math.round(x * 1000) / 10).toFixed(1) + "%";
}
function mmShare(x) {
	return String(Math.round(x * 1000) / 10) + "%";
}
function mmDm(iso) {
	return Number(iso.slice(8, 10)) + " " + MM_MON[Number(iso.slice(5, 7)) - 1];
}
function mmDmy(iso) {
	return mmDm(iso) + " " + iso.slice(0, 4);
}
function mmWdm(iso) {
	return MM_WD[new Date(mmUtc(iso)).getUTCDay()] + " " + mmDm(iso);
}

// The server sends [staff, subcontract, arriving, exiting] per day; give each day its date.
function mmModel(data) {
	const t0 = mmUtc(data.start);
	const days = data.days.map((d, k) => ({
		iso: new Date(t0 + k * MM_DAY).toISOString().slice(0, 10),
		staff: d[0],
		sub: d[1],
		arr: d[2],
		exit: d[3],
		past: k < data.today_index,
	}));
	const req = data.required.total;
	const ot = data.overtime.recorded
		? (data.overtime.dsot_days + data.overtime.day_off_ot_days) / data.overtime.divisor
		: 0;
	const monthStarts = [];
	days.forEach((d, k) => {
		if (k === 0 || d.iso.slice(8) === "01") monthStarts.push(k);
	});
	return { data, days, n: days.length, today: data.today_index, req, ot, monthStarts };
}

// How many days each period shows. "3m" is today to the last day; "all" is everything.
function mmSpanDays(model, key) {
	const forward = model.n - model.today;
	if (key === "6m") return Math.min(model.n, Math.max(forward, 182));
	if (key === "12m") return Math.min(model.n, Math.max(forward, 365));
	if (key === "all") return model.n;
	return forward;
}

// The days shown: a period length and a first day, kept inside the whole run of days.
function mmWindow(model, key, start) {
	const days = mmSpanDays(model, key);
	const maxStart = model.n - days;
	const w0 =
		start === null || start === undefined ? maxStart : Math.max(0, Math.min(maxStart, start));
	return {
		key,
		days,
		maxStart,
		w0,
		w1: w0 + days - 1,
		atDefault: key === "3m" && w0 === maxStart,
	};
}

// A longer or shorter period keeps the last day shown and moves the first.
function mmResize(model, win, key) {
	const days = mmSpanDays(model, key);
	return mmWindow(model, key, Math.max(0, Math.min(model.n - days, win.w1 - days + 1)));
}

// One calendar month earlier (-1) or later (+1), same day of the month where it exists.
function mmStepMonth(model, win, dir) {
	const d = new Date(mmUtc(model.days[win.w0].iso));
	const t = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + dir, 1));
	const last = new Date(Date.UTC(t.getUTCFullYear(), t.getUTCMonth() + 1, 0)).getUTCDate();
	t.setUTCDate(Math.min(d.getUTCDate(), last));
	const k = Math.round((t.getTime() - mmUtc(model.days[0].iso)) / MM_DAY);
	return mmWindow(model, win.key, k);
}

// Dragging the outlined box: a share of the strip's width is the same share of all days.
function mmDrag(model, win, startW0, shareMoved) {
	return mmWindow(model, win.key, startW0 + Math.round(shareMoved * model.n));
}

function mmRangeLabel(a, b, withYear) {
	let text;
	if (a === b) text = mmDm(a);
	else if (a.slice(0, 7) === b.slice(0, 7)) text = Number(a.slice(8, 10)) + " to " + mmDm(b);
	else text = mmDm(a) + " to " + mmDm(b);
	return text + (withYear ? " " + b.slice(0, 4) : "");
}

// The table: days with a change; added up by week, then by month, when there are too many.
function mmRows(model, win) {
	const list = model.days.slice(win.w0, win.w1 + 1);
	const bucket = (keyOf) => {
		const out = [];
		let cur = null;
		list.forEach((d) => {
			const key = keyOf(d);
			if (!out.length || key !== cur) {
				out.push([]);
				cur = key;
			}
			out[out.length - 1].push(d);
		});
		return out;
	};
	const dayGroups = list.filter((d, i) => i === 0 || d.arr || d.exit).map((d) => [d]);
	const weekGroups = bucket((d) => Math.floor((mmUtc(d.iso) / MM_DAY + 4) / 7));
	const monthGroups = bucket((d) => d.iso.slice(0, 7));
	let unit = "day";
	let groups = dayGroups;
	if (dayGroups.length > MM_MAX_ROWS) {
		unit = weekGroups.length <= MM_MAX_ROWS ? "week" : "month";
		groups = unit === "week" ? weekGroups : monthGroups;
	}
	const rows = groups.map((g) => {
		const a = g[0].iso;
		const e = g[g.length - 1];
		const arr = g.reduce((t, d) => t + d.arr, 0);
		const exit = g.reduce((t, d) => t + d.exit, 0);
		let label = mmWdm(a);
		if (unit === "week") label = mmRangeLabel(a, e.iso, false);
		if (unit === "month") {
			const whole =
				a.slice(8) === "01" && new Date(mmUtc(e.iso) + MM_DAY).getUTCDate() === 1;
			label = whole
				? MM_MON[Number(a.slice(5, 7)) - 1] + " " + a.slice(0, 4)
				: mmRangeLabel(a, e.iso, true);
		}
		return {
			label,
			arr: arr ? "+" + arr : "0",
			exit: exit ? "\u2212" + exit : "0",
			net: arr - exit === 0 ? "0" : mmSigned(arr - exit),
			staff: mmNum(e.staff),
			req: e.past ? "\u2013" : mmNum(model.req, 1),
			gap: e.past ? "\u2013" : mmSigned(e.staff - model.req, 1),
		};
	});
	return { unit, rows };
}

// First of each month since the start, then today and the last day: the History by month tab.
function mmHistory(model) {
	const lim = model.data.limits;
	return model.days
		.filter(
			(d, k) =>
				(k < model.today && d.iso.slice(8) === "01") ||
				k === model.today ||
				k === model.n - 1
		)
		.map((d) => ({
			day: mmDmy(d.iso),
			isToday: d.iso === model.data.today,
			staff: mmNum(d.staff),
			sub: String(d.sub),
			share: mmPct(d.sub / d.staff),
			low: mmNum(d.staff * lim.low, 1),
			high: mmNum(d.staff * lim.high, 1),
			against: mmSigned(d.sub - d.staff * lim.low, 1),
		}));
}

// Where subcontract staff stood against the limits on the days up to today.
function mmFinding(model) {
	const lim = model.data.limits;
	const past = model.days.slice(0, model.today + 1);
	const below = past.filter((d) => d.sub < d.staff * lim.low).length;
	const above = past.filter((d) => d.sub > d.staff * lim.high).length;
	const peak = past.reduce((t, d) => (d.sub > t.sub ? d : t), past[0]);
	return { days: past.length, below, above, peak, since: past[0].iso };
}

// A step line through the days shown, as "x,y" points in a 1000 by 200 box.
function mmStep(list, valueOf, yOf) {
	const out = [];
	let prev = "";
	const last = Math.max(1, list.length - 1);
	list.forEach((d, i) => {
		const x = ((i * 1000) / last).toFixed(1);
		const y = yOf(valueOf(d)).toFixed(1);
		if (i === 0) out.push(x + "," + y);
		else if (y !== prev) out.push(x + "," + prev, x + "," + y);
		prev = y;
	});
	out.push("1000," + prev);
	return out;
}

// A scale of four equal steps that holds every value: { lo, step }.
function mmScale(values, fromZero) {
	const mn = fromZero ? 0 : Math.min.apply(null, values);
	const mx = Math.max.apply(null, values);
	let lo = 0;
	let step = 10;
	[10, 20, 25, 40, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000].some((k) => {
		lo = fromZero ? 0 : Math.floor(mn / k) * k;
		step = k;
		return lo + 4 * k >= mx;
	});
	return { lo, step };
}
// ── End of page rules

frappe.pages["manpower-management"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Manpower Management"),
		single_column: true,
	});
	wrapper.mm_page = new ManpowerManagementPage(page);
};

class ManpowerManagementPage {
	constructor(page) {
		this.page = page;
		this.state = { tab: "cal", key: "3m", start: null, hov: null };
		this.root = document.createElement("div");
		this.root.className = "mm-page";
		(page.main[0] || page.main).appendChild(this.root);
		page.set_secondary_action(__("Refresh"), () => this.load());
		this.root.addEventListener("click", (ev) => this.on_click(ev));
		this.root.addEventListener("keydown", (ev) => this.on_key(ev));
		this.root.addEventListener("pointerdown", (ev) => this.on_pointer_down(ev));
		this.root.addEventListener("pointermove", (ev) => this.on_pointer_move(ev));
		this.root.addEventListener("pointerup", (ev) => this.on_pointer_up(ev));
		this.root.addEventListener("pointercancel", () => this.end_drag());
		this.root.addEventListener("pointerleave", () => this.set_hover(null));
		this.follow_page_head();
		this.load();
	}

	// The "Dates shown" bar stays under the desk's page header, which slides away
	// on the way down a page and back on the way up.
	follow_page_head() {
		const head = this.page.wrapper.find(".page-head")[0];
		let frames = 0;
		const place = () => {
			const nav = document.querySelector(".navbar");
			const top = Math.max(
				0,
				nav ? nav.getBoundingClientRect().bottom : 0,
				head ? head.getBoundingClientRect().bottom : 0
			);
			this.root.style.setProperty("--mm-sticky-top", Math.round(top) + "px");
			if (--frames > 0) requestAnimationFrame(place);
		};
		const follow = () => {
			if (!this.root.offsetParent) return;
			const idle = frames <= 0;
			frames = 90; // the header moves up to a second after the last scroll
			if (idle) requestAnimationFrame(place);
		};
		window.addEventListener("scroll", follow, { passive: true });
		window.addEventListener("resize", follow);
		this.follow = follow;
	}

	load() {
		this.root.innerHTML = `<div class="mm-empty">${__("Loading manpower figures…")}</div>`;
		frappe.call({ method: MM_API }).then(
			(r) => {
				this.model = mmModel(r.message);
				this.win = mmWindow(this.model, this.state.key, this.state.start);
				this.render();
			},
			() => {
				this.root.innerHTML = `<div class="mm-empty">${__(
					"The manpower figures could not be loaded."
				)}</div>`;
			}
		);
	}

	// ---------------------------------------------------------------- frame

	render() {
		const tabs = [
			["cal", __("Calendar")],
			["proj", __("Required by project")],
			["hist", __("History by month")],
			["exp", __("Explanations")],
		];
		const tab = this.state.tab;
		const body = {
			cal: () => this.calendar(),
			proj: () => this.projects(),
			hist: () => this.history(),
			exp: () => this.explanations(),
		};
		this.root.innerHTML =
			`<div class="mm-head"><span class="mm-pill">${__("Data as of {0}", [
				mmDmy(this.model.data.today),
			])}</span></div>` +
			`<div class="mm-tabs" role="tablist">${tabs
				.map(
					(t) =>
						`<button type="button" role="tab" class="mm-tab${
							t[0] === tab ? " is-on" : ""
						}" aria-selected="${t[0] === tab}" data-tab="${t[0]}">${t[1]}</button>`
				)
				.join("")}</div><div class="mm-body">${body[tab]()}</div>`;
		if (tab === "cal") this.draw_window();
		this.follow();
	}

	card(label, value, note, cls) {
		return `<div class="mm-card"><div class="mm-card-label">${label}</div><div class="mm-card-value ${
			cls || ""
		}">${value}</div><div class="mm-card-note">${note}</div></div>`;
	}

	// ---------------------------------------------------------------- Calendar tab

	calendar() {
		const m = this.model;
		const d = m.data;
		const req = d.required;
		const st = d.staff;
		const ot = d.overtime;
		const lim = d.limits;
		const bal = st.total + m.ot - m.req;
		const today = mmDmy(d.today);
		const none = __("Not recorded");
		const month = MM_MON[Number(ot.from.slice(5, 7)) - 1] + " " + ot.from.slice(0, 4);
		const divisor = mmNum(ot.divisor, Number.isInteger(ot.divisor) ? 0 : 1);
		const month_labels = m.monthStarts
			.map((k, q) => {
				const e = q + 1 < m.monthStarts.length ? m.monthStarts[q + 1] : m.n;
				const iso = m.days[k].iso;
				const name =
					MM_MON[Number(iso.slice(5, 7)) - 1] +
					(q === 0 || iso.slice(5, 7) === "01" ? " " + iso.slice(0, 4) : "");
				return `<button type="button" class="mm-month" data-month="${k}" style="left:${
					(k / m.n) * 100
				}%;width:${((e - k) / m.n) * 100}%" aria-label="${__("Show from {0}", [
					name,
				])}">${name}</button>`;
			})
			.join("");
		const periods = [
			["3m", __("3 months")],
			["6m", __("6 months")],
			["12m", __("12 months")],
			["all", __("All")],
		];
		const notes = [];
		if (d.exits.pending)
			notes.push(
				__(
					"Resignations waiting for approval: {0}, with relieving dates from {1} to {2}.",
					[d.exits.pending, mmDmy(d.exits.pending_from), mmDmy(d.exits.pending_to)]
				)
			);
		if (d.exits.not_counted)
			notes.push(
				__("Approved resignations for people who are not counted in Staff: {0}.", [
					d.exits.not_counted,
				])
			);
		if (d.arrivals.no_date || d.arrivals.overdue)
			notes.push(
				__(
					"Overseas arrivals with no arrival date yet: {0}. Still marked Arriving with a past date: {1}.",
					[d.arrivals.no_date, d.arrivals.overdue]
				)
			);
		if (d.subcontract.onboarding)
			notes.push(
				__("Subcontract onboardings in progress with no employee record yet: {0}.", [
					d.subcontract.onboarding,
				])
			);
		if (d.subcontract.exit_requests)
			notes.push(
				__(
					"Subcontractor exit requests in Draft, which carry no exit date: {0} (people on them: {1}).",
					[d.subcontract.exit_requests, d.subcontract.exit_people]
				)
			);
		notes.push(
			__(
				"Accepted job offers are not placed on the days: their estimated joining dates are not reliable."
			)
		);
		return `
<h3 class="mm-title">${__("Today, {0}", [today])}</h3>
<div class="mm-grid mm-grid-3">
${this.card(
	__("Total required"),
	mmNum(req.total, 1),
	__("{0} posts + {1} day-off relief + {2} leave relief", [
		mmNum(req.posts),
		mmNum(req.day_off, 1),
		mmNum(req.leave, 1),
	])
)}
${this.card(
	__("Day-off relievers required"),
	mmNum(req.day_off, 1),
	__(
		"Inside total required. Posts covered more than 26 days a month: {0} of {1} contract lines",
		[req.relief_lines, req.lines]
	)
)}
${this.card(
	__("Annual-leave relievers required"),
	mmNum(req.leave, 1),
	__("Inside total required. (Posts + day-off relief) × 30 ÷ 282")
)}
${this.card(
	__("Staff"),
	mmNum(st.total),
	__("Active {0}, on vacation {1}, not returned from leave {2}", [
		mmNum(st.active),
		st.vacation,
		st.not_returned,
	])
)}
${this.card(
	__("Overtime cover, as full-time staff"),
	ot.recorded ? mmNum(m.ot, 1) : none,
	ot.recorded
		? __("{0}: DSOT {1}, day-off OT {2}", [
				month,
				mmNum(ot.dsot_days / ot.divisor, 1),
				mmNum(ot.day_off_ot_days / ot.divisor, 1),
		  ])
		: __("Attendance does not hold overtime on this site")
)}
${this.card(
	__("Balance"),
	bal < 0 ? __("Short by {0}", [mmNum(-bal, 1)]) : __("{0} above", [mmNum(bal, 1)]),
	__("Staff plus overtime cover, against total required"),
	bal < 0 ? "is-short" : "is-over"
)}
</div>
<h3 class="mm-title">${__("Cover pools today, {0}", [today])}</h3>
<div class="mm-grid mm-grid-4">
${this.card(
	__("Subcontractors"),
	mmNum(st.subcontract),
	__("{0} of staff. Lower limit {1} is {2}, high limit {3} is {4}", [
		mmPct(st.subcontract / (st.total || 1)),
		mmShare(lim.low),
		mmNum(st.total * lim.low, 1),
		mmShare(lim.high),
		mmNum(st.total * lim.high, 1),
	])
)}
${this.card(
	__("Day-off relievers"),
	st.day_off_relievers === null ? none : mmNum(st.day_off_relievers),
	st.day_off_relievers === null
		? __("Employee has no reliever tick on this site")
		: __(
				"Staff ticked Is Day Off Reliever. Weekend relievers ({0}) and Rambo relievers ({1}) are separate",
				[st.weekend_relievers, st.rambo_relievers]
		  )
)}
${this.card(
	__("Annual-leave relievers"),
	__("Not counted"),
	__("The roster can mark who covers annual leave, but this page does not read it yet")
)}
${this.card(
	__("DSOT, as full-time staff"),
	ot.recorded ? mmNum(ot.dsot_days / ot.divisor, 1) : none,
	ot.recorded ? __("{0}: {1} double shifts ÷ {2}", [month, mmNum(ot.dsot_days), divisor]) : ""
)}
</div>
<section class="mm-bar" aria-label="${__("Dates shown")}">
<div class="mm-bar-row">
<div class="mm-bar-title"><span class="mm-muted">${__(
			"Dates shown"
		)}</span> <strong data-mm="win-title"></strong> <span class="mm-small" data-mm="win-days"></span></div>
<div class="mm-seg" role="group" aria-label="${__("Period shown")}">${periods
			.map(
				(p) =>
					`<button type="button" class="mm-seg-btn" data-period="${p[0]}">${p[1]}</button>`
			)
			.join("")}</div>
<button type="button" class="btn btn-default btn-sm" data-step="-1" aria-label="${__(
			"One month earlier"
		)}">‹ ${__("Earlier")}</button>
<button type="button" class="btn btn-default btn-sm" data-step="1" aria-label="${__(
			"One month later"
		)}">${__("Later")} ›</button>
<button type="button" class="btn btn-default btn-sm" data-reset="1">${__("Back to today")}</button>
</div>
<div class="mm-rail-top mm-small" aria-hidden="true"><span class="mm-rail-today-label" style="left:${
			((m.today + 0.5) / m.n) * 100
		}%">${__("Today")}</span></div>
<div class="mm-rail" role="group" aria-label="${__("Whole period, by month")}">
<div class="mm-rail-fill" data-mm="rail-fill"></div>
${month_labels}
<div class="mm-rail-today" style="left:${((m.today + 0.5) / m.n) * 100}%"></div>
<button type="button" class="mm-handle" data-mm="handle" aria-label="${__(
			"Dates shown. Drag, or press the left and right arrow keys, to move them"
		)}"><span class="mm-grip" aria-hidden="true"></span></button>
</div>
<div class="mm-rail-foot mm-small">${__(
			"Whole period, {0} to {1}. Drag the outlined box to move the dates, or select a month to start there.",
			[mmDmy(d.start), mmDmy(d.end)]
		)}</div>
</section>
<section class="mm-panel">
<div class="mm-readout"><h3>${__(
			"Total required and staff, by day"
		)}</h3><span class="mm-pill" data-mm="r-date"></span>
<span><i class="mm-key mm-key-req"></i>${__(
			"Total required"
		)} <strong data-mm="r-req"></strong></span>
<span><i class="mm-key mm-key-staff"></i>${__("Staff")} <strong data-mm="r-staff"></strong></span>
<span>${__(
			"Gap before overtime"
		)} <strong data-mm="r-gap"></strong></span><span class="mm-muted" data-mm="r-change"></span></div>
<div data-mm="chart-main"></div>
<p class="mm-small">${__(
			"Total required is drawn from today on, because ERPNext does not keep past contract lines. It stays level because no contract change is recorded for the coming dates. Before today, staff and the in and out bars are rebuilt from joining and relieving dates. After today, staff moves only with booked arrivals and approved resignations. Blue bars are staff arriving, grey bars staff exiting."
		)}</p>
</section>
<section class="mm-panel">
<div class="mm-readout"><h3>${__("Subcontractors against the {0} and {1} limits, by day", [
			mmShare(lim.low),
			mmShare(lim.high),
		])}</h3><span class="mm-pill" data-mm="s-date"></span>
<span><i class="mm-key mm-key-sub"></i>${__(
			"Subcontractors"
		)} <strong data-mm="s-sub"></strong></span>
<span>${__("Share of staff")} <strong data-mm="s-share"></strong></span>
<span><i class="mm-key mm-key-limit"></i>${__(
			"Lower limit"
		)} <strong data-mm="s-low"></strong></span>
<span><i class="mm-key mm-key-limit"></i>${__(
			"High limit"
		)} <strong data-mm="s-high"></strong></span>
<span class="mm-muted" data-mm="s-state"></span></div>
<div data-mm="chart-sub"></div>
<p class="mm-small">${__(
			"The shaded band is the range between the two limits on each day. Counts before today are rebuilt from joining and relieving dates. After today the subcontractor line moves only with approved resignations of subcontract staff, and the limits move with staff."
		)} ${this.finding_text()}</p>
</section>
<section class="mm-panel"><h3 data-mm="table-title"></h3><div class="mm-scroll" data-mm="table"></div><p class="mm-small" data-mm="table-note"></p></section>
<section class="mm-note"><strong>${__("Known, but not counted above")}</strong><ul>${notes
			.map((n) => `<li>${n}</li>`)
			.join("")}</ul></section>`;
	}

	finding_text() {
		const f = mmFinding(this.model);
		const peak = __("The highest count was {0} on {1}, {2} of staff.", [
			f.peak.sub,
			mmDmy(f.peak.iso),
			mmPct(f.peak.sub / f.peak.staff),
		]);
		if (f.below === f.days)
			return (
				__("Subcontractors were below the lower limit on every day since {0}.", [
					mmDmy(f.since),
				]) +
				" " +
				peak
			);
		return (
			__(
				"Since {0} subcontractors were below the lower limit on {1} of {2} days and above the high limit on {3}.",
				[mmDmy(f.since), f.below, f.days, f.above]
			) +
			" " +
			peak
		);
	}

	el(name) {
		return this.root.querySelector(`[data-mm="${name}"]`);
	}

	// Everything that follows the dates shown: the bar, both charts and the table.
	draw_window() {
		const m = this.model;
		const w = this.win;
		const list = m.days.slice(w.w0, w.w1 + 1);
		const last = Math.max(1, w.days - 1);
		const x_pct = (i) => (i / last) * 100;
		this.el("win-title").textContent = __("{0} to {1}", [
			mmDmy(list[0].iso),
			mmDmy(list[list.length - 1].iso),
		]);
		this.el("win-days").textContent = __("{0} days, on both charts and the table", [w.days]);
		this.root.querySelectorAll("[data-period]").forEach((b) => {
			b.classList.toggle("is-on", b.dataset.period === w.key);
			b.setAttribute("aria-pressed", b.dataset.period === w.key);
		});
		this.root.querySelector('[data-step="-1"]').disabled = w.w0 <= 0;
		this.root.querySelector('[data-step="1"]').disabled = w.w0 >= w.maxStart;
		this.root.querySelector("[data-reset]").disabled = w.atDefault;
		const left = (w.w0 / m.n) * 100 + "%";
		const width = (w.days / m.n) * 100 + "%";
		[this.el("rail-fill"), this.el("handle")].forEach((e) => {
			e.style.left = left;
			e.style.width = width;
		});
		this.root.querySelectorAll("[data-month]").forEach((b, q) => {
			const k = Number(b.dataset.month);
			const e = q + 1 < m.monthStarts.length ? m.monthStarts[q + 1] : m.n;
			b.classList.toggle("is-in", k <= w.w1 && e - 1 >= w.w0);
		});

		// shared pieces of both charts
		const months = [`<span class="mm-x" style="left:0">${mmDmy(list[0].iso)}</span>`];
		const grid = [];
		list.forEach((d, i) => {
			if (i === 0 || d.iso.slice(8) !== "01") return;
			const x = x_pct(i);
			grid.push(`<i class="mm-vline" style="left:${x}%"></i>`);
			if (x > 11 && x < 94) {
				const mo = Number(d.iso.slice(5, 7));
				months.push(
					`<span class="mm-x" style="left:${x}%">${MM_MON[mo - 1]}${
						w.days > 200 && mo !== 1 ? "" : " " + d.iso.slice(0, 4)
					}</span>`
				);
			}
		});
		const today_in = m.today >= w.w0 && m.today <= w.w1;
		const today_x = x_pct(m.today - w.w0);
		const today_side = today_x > 92 ? " is-left" : today_x < 4 ? " is-right" : "";
		const today_mark = today_in
			? `<i class="mm-today" style="left:${today_x}%"></i><span class="mm-today-label${today_side}" style="left:${today_x}%">${__(
					"Today"
			  )}</span>`
			: "";
		const frame = (scale, inner, lane) => {
			const ticks = [4, 3, 2, 1, 0]
				.map(
					(t, q) =>
						`<span style="top:${q * 50}px">${mmNum(scale.lo + t * scale.step)}</span>`
				)
				.join("");
			return `<div class="mm-chart"><div class="mm-y">${ticks}</div><div class="mm-plot-wrap"><div class="mm-plot${
				lane ? " has-lane" : ""
			}" data-mm-plot="1">
<i class="mm-hline" style="top:0"></i><i class="mm-hline" style="top:50px"></i><i class="mm-hline" style="top:100px"></i><i class="mm-hline" style="top:150px"></i><i class="mm-hline is-axis" style="top:200px"></i>
${grid.join("")}${inner}${today_mark}${
				lane || ""
			}<i class="mm-cross" data-mm-cross="1" hidden></i></div><div class="mm-x-row">${months.join(
				""
			)}</div></div></div>`;
		};
		const svg = (inner) =>
			`<svg class="mm-svg" viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">${inner}</svg>`;

		// chart 1: total required from today on, staff on every day, arriving and exiting below
		const req_from = Math.max(w.w0, m.today);
		const req_on = req_from <= w.w1;
		const s1 = mmScale(list.map((d) => d.staff).concat(req_on ? [m.req] : []), false);
		const y1 = (v) => 200 - ((v - s1.lo) / (4 * s1.step)) * 200;
		const req_line = req_on
			? `<polyline class="mm-line mm-line-req" points="${(
					x_pct(req_from - w.w0) * 10
			  ).toFixed(1)},${y1(m.req).toFixed(1)} 1000,${y1(m.req).toFixed(1)}"/>`
			: "";
		const max_bar = Math.max(1, ...list.map((d) => Math.max(d.arr, d.exit)));
		// a count is written on a bar of three or more, where the days are wide enough to hold it
		const tag_gap = Math.ceil((24 * last) / 900);
		const tagged = { arr: -Infinity, exit: -Infinity };
		const bar = (d, i, side) => {
			const count = d[side];
			if (!count) return "";
			const h = Math.max(3, Math.round((count / max_bar) * 18));
			const cls = side === "arr" ? "in" : "out";
			let out = `<i class="mm-bar-${cls}" style="left:${x_pct(i)}%;height:${h}px"></i>`;
			if (count >= 3 && w.days <= 150 && i - tagged[side] >= tag_gap) {
				tagged[side] = i;
				out += `<span class="mm-bar-tag is-${cls}" style="left:${x_pct(
					i
				)}%;--mm-h:${h}px">${count}</span>`;
			}
			return out;
		};
		const bars = list.map((d, i) => bar(d, i, "arr") + bar(d, i, "exit")).join("");
		const lane = `<div class="mm-lane${
			w.days > 200 ? " is-dense" : w.days > 120 ? " is-mid" : ""
		}" role="img" aria-label="${__(
			"Bars by day: {0} staff arriving and {1} staff exiting in these dates",
			[list.reduce((t, d) => t + d.arr, 0), list.reduce((t, d) => t + d.exit, 0)]
		)}"><span class="mm-lane-in">${__("In")}</span><span class="mm-lane-out">${__(
			"Out"
		)}</span><i class="mm-lane-base"></i>${bars}</div>`;
		this.el("chart-main").innerHTML = frame(
			s1,
			svg(
				req_line +
					`<polyline class="mm-line mm-line-staff" points="${mmStep(
						list,
						(d) => d.staff,
						y1
					).join(" ")}"/>`
			) +
				`<i class="mm-dot mm-dot-req" data-mm-dot="req" hidden></i><i class="mm-dot mm-dot-staff" data-mm-dot="staff" hidden></i>`,
			lane
		);

		// chart 2: subcontract staff against the two limits
		const lim = m.data.limits;
		const s2 = mmScale(
			m.days.map((d) => Math.max(d.sub, d.staff * lim.high)),
			true
		);
		const y2 = (v) => 200 - (v / (4 * s2.step)) * 200;
		const hi = mmStep(list, (d) => d.staff * lim.high, y2);
		const lo = mmStep(list, (d) => d.staff * lim.low, y2);
		const end = list[list.length - 1];
		this.el("chart-sub").innerHTML = frame(
			s2,
			svg(
				`<polygon class="mm-band" points="${hi
					.concat(lo.slice().reverse())
					.join(" ")}"/><polyline class="mm-line mm-line-limit" points="${hi.join(
					" "
				)}"/><polyline class="mm-line mm-line-limit" points="${lo.join(
					" "
				)}"/><polyline class="mm-line mm-line-sub" points="${mmStep(
					list,
					(d) => d.sub,
					y2
				).join(" ")}"/>`
			) +
				`<span class="mm-end-label" style="top:${y2(end.staff * lim.high) + 4}px">${__(
					"High limit, {0} of staff",
					[mmShare(lim.high)]
				)}</span><span class="mm-end-label" style="top:${
					y2(end.staff * lim.low) - 22
				}px">${__("Lower limit, {0} of staff", [
					mmShare(lim.low),
				])}</span><i class="mm-dot mm-dot-sub" data-mm-dot="sub" hidden></i>`
		);
		this.scales = { y1, y2, x_pct, req_on };

		// the table
		const t = mmRows(m, w);
		const unit = { day: __("day"), week: __("week"), month: __("month") }[t.unit];
		this.el("table-title").textContent = __("What changes, by {0}", [unit]);
		const head = [
			{ day: __("Day"), week: __("Week"), month: __("Month") }[t.unit],
			__("Staff arriving"),
			__("Staff exiting"),
			__("Net change"),
			__("Staff at end"),
			__("Total required"),
			__("Gap before overtime"),
		];
		this.el("table").innerHTML = `<table class="mm-table"><thead><tr><th>${__(
			"No."
		)}</th>${head
			.map((h, q) => `<th${q ? ' class="is-num"' : ""}>${h}</th>`)
			.join("")}</tr></thead><tbody>${t.rows
			.map(
				(r, q) =>
					`<tr><td class="mm-muted">${q + 1}</td><td>${r.label}</td><td class="is-num">${
						r.arr
					}</td><td class="is-num">${r.exit}</td><td class="is-num">${
						r.net
					}</td><td class="is-num is-strong">${r.staff}</td><td class="is-num">${
						r.req
					}</td><td class="is-num is-strong">${r.gap}</td></tr>`
			)
			.join("")}</tbody></table>`;
		const note = [];
		if (t.unit !== "day")
			note.push(
				__(
					"These dates have more than {0} days with a change, so the table adds them up by {1}.",
					[MM_MAX_ROWS, unit]
				)
			);
		if (w.w0 < m.today)
			note.push(
				__(
					"Total required and the gap start on {0}, because ERPNext does not keep past contract lines. Before that day, staff arriving and exiting are counted from joining and relieving dates.",
					[mmDmy(m.data.today)]
				)
			);
		this.el("table-note").textContent = note.join(" ");
		this.draw_hover();
	}

	// The day being read, on both charts at once: the pointed day, else today, else the last day shown.
	draw_hover() {
		const m = this.model;
		const w = this.win;
		const hov = this.state.hov;
		const on = hov !== null && hov >= w.w0 && hov <= w.w1;
		const k = on ? hov : m.today >= w.w0 && m.today <= w.w1 ? m.today : w.w1;
		const d = m.days[k];
		const lim = m.data.limits;
		const x = this.scales.x_pct(k - w.w0) + "%";
		const date = mmWdm(d.iso) + " " + d.iso.slice(0, 4);
		const day = k === m.today ? __("{0}, today", [date]) : date;
		const none = __("Not recorded");
		const set = (name, text) => (this.el(name).textContent = text);
		set("r-date", day);
		set("s-date", day);
		set("r-req", d.past ? none : mmNum(m.req, 1));
		set("r-staff", mmNum(d.staff));
		set("r-gap", d.past ? none : mmSigned(d.staff - m.req, 1));
		const change = [
			d.arr ? __("{0} arriving", [d.arr]) : "",
			d.exit ? __("{0} exiting", [d.exit]) : "",
		]
			.filter(Boolean)
			.join(", ");
		set(
			"r-change",
			change || (on ? __("No change on this day") : __("Move over a chart to read a day"))
		);
		set("s-sub", String(d.sub));
		set("s-share", mmPct(d.sub / (d.staff || 1)));
		set("s-low", mmNum(d.staff * lim.low, 1));
		set("s-high", mmNum(d.staff * lim.high, 1));
		const low = d.staff * lim.low;
		const high = d.staff * lim.high;
		set(
			"s-state",
			d.sub < low
				? __("{0} below the lower limit", [mmNum(low - d.sub, 1)])
				: d.sub > high
				? __("{0} above the high limit", [mmNum(d.sub - high, 1)])
				: __("Inside the limits")
		);
		this.root.querySelectorAll("[data-mm-cross]").forEach((c) => {
			c.hidden = !on;
			c.style.left = x;
		});
		const dot = (name, top, show) => {
			const e = this.root.querySelector(`[data-mm-dot="${name}"]`);
			e.hidden = !show;
			e.style.left = x;
			e.style.top = top + "px";
		};
		dot("staff", this.scales.y1(d.staff), true);
		dot("req", this.scales.y1(m.req), this.scales.req_on && !d.past);
		dot("sub", this.scales.y2(d.sub), true);
	}

	// ---------------------------------------------------------------- other tabs

	projects() {
		const d = this.model.data;
		const zero = (x) => (Number(x.toFixed(1)) === 0 ? "0" : mmNum(x, 1));
		const rows = d.projects
			.map(
				(p, q) =>
					`<tr><td class="mm-muted">${q + 1}</td><td>${frappe.utils.escape_html(
						p.project
					)}</td><td class="is-num">${p.lines}</td><td class="is-num">${mmNum(
						p.posts
					)}</td><td class="is-num">${zero(p.day_off)}</td><td class="is-num">${zero(
						p.leave
					)}</td><td class="is-num is-strong">${mmNum(p.total, 1)}</td></tr>`
			)
			.join("");
		const r = d.required;
		return `<section class="mm-panel"><h3>${__("Required by project")}</h3>
<p class="mm-muted">${__(
			"{0} projects with an active contract on {1}, largest first. Each row adds up that project's contract lines.",
			[d.projects.length, mmDmy(d.today)]
		)}</p>
<div class="mm-scroll"><table class="mm-table"><thead><tr><th>${__("No.")}</th><th>${__(
			"Project"
		)}</th><th class="is-num">${__("Contract lines")}</th><th class="is-num">${__(
			"Working posts"
		)}</th><th class="is-num">${__("Day-off relievers required")}</th><th class="is-num">${__(
			"Annual-leave relievers required"
		)}</th><th class="is-num">${__("Total required")}</th></tr></thead>
<tbody>${rows}</tbody><tfoot><tr><td></td><td>${__("Total")}</td><td class="is-num">${
			r.lines
		}</td><td class="is-num">${mmNum(r.posts)}</td><td class="is-num">${mmNum(
			r.day_off,
			1
		)}</td><td class="is-num">${mmNum(r.leave, 1)}</td><td class="is-num">${mmNum(
			r.total,
			1
		)}</td></tr></tfoot></table></div>
<p class="mm-small">${__(
			"A project shows 0 day-off relievers when its lines are covered 26 days a month or less, or are Manpower lines. {0} of the {1} projects need day-off relievers.",
			[d.projects.filter((p) => p.day_off > 0).length, d.projects.length]
		)}</p></section>`;
	}

	history() {
		const lim = this.model.data.limits;
		const rows = mmHistory(this.model)
			.map(
				(r, q) =>
					`<tr><td class="mm-muted">${q + 1}</td><td>${
						r.isToday ? __("{0}, today", [r.day]) : r.day
					}</td><td class="is-num">${r.staff}</td><td class="is-num is-strong">${
						r.sub
					}</td><td class="is-num">${r.share}</td><td class="is-num">${
						r.low
					}</td><td class="is-num">${r.high}</td><td class="is-num is-strong">${
						r.against
					}</td></tr>`
			)
			.join("");
		return `<section class="mm-panel"><h3>${__("Staff and subcontractors, by month")}</h3>
<p class="mm-muted">${__(
			"The first day of each month, then today and the last day on the Calendar tab. Counts before today are rebuilt from joining and relieving dates on Employee. People whose project no longer has an active contract are left out of past days too, so past counts can be lower than they really were."
		)}</p>
<div class="mm-scroll"><table class="mm-table"><thead><tr><th>${__("No.")}</th><th>${__(
			"Day"
		)}</th><th class="is-num">${__("Staff")}</th><th class="is-num">${__(
			"Subcontractors"
		)}</th><th class="is-num">${__("Share of staff")}</th><th class="is-num">${__(
			"Lower limit, {0}",
			[mmShare(lim.low)]
		)}</th><th class="is-num">${__("High limit, {0}", [
			mmShare(lim.high),
		])}</th><th class="is-num">${__(
			"Against lower limit"
		)}</th></tr></thead><tbody>${rows}</tbody></table></div>
<p class="mm-small">${this.finding_text()} ${__(
			"The Explanations tab says how the history is rebuilt and where it is not exact."
		)}</p></section>`;
	}

	explanations() {
		const m = this.model;
		const d = m.data;
		const r = d.required;
		const st = d.staff;
		const ot = d.overtime;
		const lim = d.limits;
		const c = d.contracts;
		const last = m.days[m.n - 1];
		const none = __("Not recorded");
		const row = (cells) =>
			`<tr>${cells
				.map(
					(x, q) =>
						`<td${
							q === 0 ? ' class="is-strong"' : q === 1 ? ' class="is-num"' : ""
						}>${x}</td>`
				)
				.join("")}</tr>`;
		const figures = [
			[
				__("Total required"),
				mmNum(r.total, 1),
				__(
					"Contracts with workflow state Active and their Contract Items Operation lines: {0} contracts, {1} lines. Lines with item type Items are left out.",
					[r.contracts, r.lines]
				),
				__("Working posts {0} + day-off relief {1} + leave relief {2}.", [
					mmNum(r.posts),
					mmNum(r.day_off, 1),
					mmNum(r.leave, 1),
				]),
			],
			[
				__("Day-off relievers required"),
				mmNum(r.day_off, 1),
				__("The same contract lines."),
				__(
					"The sum over lines of posts × (days covered − 26) ÷ 26. {0} of the {1} lines need it.",
					[r.relief_lines, r.lines]
				),
			],
			[
				__("Annual-leave relievers required"),
				mmNum(r.leave, 1),
				__("The same contract lines."),
				__("The sum over lines of (posts + day-off relief) × 30 ÷ 282."),
			],
			[
				__("Staff"),
				mmNum(st.total),
				__(
					"Employee, where Status is Active, Vacation or Not Returned from Leave, and the project is that of an active contract."
				),
				__(
					"A count: Active {0}, Vacation {1}, Not Returned from Leave {2}. The other {3} employees work on head office or on projects with no active contract and are left out.",
					[mmNum(st.active), st.vacation, st.not_returned, mmNum(st.outside)]
				),
			],
			[
				__("Subcontractors"),
				mmNum(st.subcontract),
				__(
					"Employee, where Employment Type is Subcontractor and the employee is counted in Staff."
				),
				__("A count. They are part of Staff, not added on top."),
			],
			[
				__("Subcontractor limits"),
				__("{0} and {1}", [mmNum(st.total * lim.low, 1), mmNum(st.total * lim.high, 1)]),
				__("Staff on the day. The two shares are fixed values in the page."),
				__(
					"Lower limit = staff × {0}. High limit = staff × {1}. Both move with staff from day to day.",
					[mmShare(lim.low), mmShare(lim.high)]
				),
			],
			[
				__("Day-off relievers"),
				st.day_off_relievers === null ? none : mmNum(st.day_off_relievers),
				__(
					"Employee, where Is Day Off Reliever is ticked and the employee is counted in Staff."
				),
				__(
					"A count. Weekend relievers and Rambo relievers are ticked separately and are not in it."
				),
			],
			[
				__("Annual-leave relievers"),
				__("Not counted"),
				__(
					"Employee has no tick for an annual-leave reliever. The roster marks them by day, on Employee Schedule."
				),
				__("No figure is shown. This page does not read the roster yet."),
			],
			[
				__("Overtime cover"),
				ot.recorded ? mmNum(m.ot, 1) : none,
				__(
					"Attendance, submitted, dated {0} to {1}, Status Present, on the project of an active contract. DSOT is Roster Type Over-Time: {2} days. Day-off OT is Day Off OT ticked: {3} days.",
					[mmDmy(ot.from), mmDmy(ot.to), mmNum(ot.dsot_days), mmNum(ot.day_off_ot_days)]
				),
				__(
					"Overtime days ÷ {0}, the days one person works in that month. It is last month's figure, so it is used for today only.",
					[mmNum(ot.divisor, Number.isInteger(ot.divisor) ? 0 : 1)]
				),
			],
			[
				__("Balance"),
				mmSigned(st.total + m.ot - m.req, 1),
				__("Staff, overtime cover and total required, as above."),
				__("Staff + overtime cover − total required."),
			],
			[
				__("Staff exiting"),
				mmNum(d.exits.count),
				__(
					"Employee Resignation, submitted, Status Approved, Relieving Date from today, where the employee is counted in Staff."
				),
				__("A count on each relieving date. Staff goes down on that date."),
			],
			[
				__("Staff arriving"),
				mmNum(d.arrivals.count),
				__("Arrival and Deployment, Status Arriving, Arrival Date from today."),
				__(
					"A count on each arrival date. Staff goes up on that date. Arrivals carry no project, so all of them are added, including any who will not join a contracted project."
				),
			],
			[
				__("Staff on a later day"),
				__("{0} on {1}", [mmNum(last.staff), mmDm(last.iso)]),
				__("Staff, staff arriving and staff exiting."),
				__("Staff today + arrivals up to that day − exits up to that day."),
			],
			[
				__("Staff and subcontractors before today"),
				__("From {0}", [mmDmy(d.start)]),
				__(
					"Employee: Date of Joining, Relieving Date, Status, Employment Type and project, across {0} employee records.",
					[mmNum(d.employee_records)]
				),
				__(
					"A person is counted on a past day when they had joined by that day and, if they have since left, their relieving date is after it. Project and employment type are taken as they are today, because ERPNext does not keep what they were on a past day. People whose project no longer has an active contract are left out of past days too, so past counts can be lower than they really were. The history is therefore not exact."
				),
			],
			[
				__("Gap before overtime"),
				__("{0} today", [mmSigned(st.total - m.req, 1)]),
				__("Staff on the day and total required."),
				__(
					"Staff on the day − total required. Overtime is not added because future overtime is not known."
				),
			],
		];
		const missing = [
			[
				__("Contracts ending"),
				__(
					"Active contracts reaching their end date between today and {1}: {0}. Marked auto renewal: {2} ({3} posts). The others hold {4} posts. No field records whether a contract will be renewed.",
					[
						c.ending,
						mmDmy(d.end),
						c.ending_auto,
						mmNum(c.ending_auto_posts),
						mmNum(c.ending_other_posts),
					]
				) +
					(c.past_end
						? " " +
						  __("Active contracts already past their end date: {0}.", [c.past_end])
						: ""),
				__("Keeps total required level. No drop is shown."),
			],
			[
				__("New contracts"),
				__(
					"A contract counts once its workflow state is Active. Active contracts starting after today: {0} ({1} posts).",
					[c.starting_later, mmNum(c.starting_later_posts)]
				),
				__("Counts those from today. Contracts not yet active are not shown."),
			],
			[
				__("Resignations awaiting approval"),
				__("Pending Employee Resignation records: {0}.", [d.exits.pending]),
				__("Lists them in the note under the table. They are not counted."),
			],
			[
				__("Terminations and other exits"),
				__("Absconding, termination and other exits are not dated in advance."),
				__("Nothing to show."),
			],
			[
				__("Accepted job offers and local hires"),
				__(
					"Estimated joining dates on Job Offer are not reliable, and a local hire appears only when the Employee record is created."
				),
				__("Counts people in Staff once they are employees."),
			],
			[
				__("Annual-leave relievers"),
				__("Employee has no tick for them. The roster can mark them by day."),
				__("Shows the card as Not counted."),
			],
			[
				__("Total required before today"),
				__(
					"ERPNext keeps contract lines as they are now, not as they were on a past day."
				),
				__(
					"Draws total required from today on. Earlier days show staff, staff arriving and exiting, and subcontractors only."
				),
			],
			[
				__("Subcontract staff joining and leaving"),
				__(
					"Onboard Subcontract Employee and Subcontractor Exit carry no date the page can place."
				),
				__("Lists them in the note. They count once the employee record changes."),
			],
			[
				__("Future overtime"),
				__("Attendance holds only overtime already worked."),
				__("Adds overtime to today's balance only."),
			],
			[
				__("Split by designation"),
				__(
					"Contract lines hold the designation as text and staff designations do not match them yet."
				),
				__("Shows totals only. The split comes in a later phase."),
			],
		];
		const rules = [
			__(
				"Staff means employees on the project of an active contract. Head office and projects with no active contract are left out."
			),
			__(
				"An exit lowers the count on its relieving date. An arrival raises it on the arrival date. One dated today moves the next day's count, because today's staff is read from the records as they stand."
			),
			__("A resignation counts once it is approved. A pending one does not."),
			__(
				"Overtime cover uses the last full month and one person as {0} days in a 30-day month.",
				[d.rules.month_days - d.rules.days_off]
			),
			__(
				"The subcontractor limits are shares of Staff on the day. Staff includes the subcontract staff themselves."
			),
			__(
				"History before today uses each person's project and employment type as they are today, and leaves out people whose project no longer has an active contract."
			),
			__(
				"One setting of dates drives both charts and the table. The table adds days up by week, then by month, when the dates hold more than {0} days with a change.",
				[MM_MAX_ROWS]
			),
		];
		return `<section class="mm-panel"><h3>${__(
			"Where each figure comes from"
		)}</h3><p class="mm-muted">${__(
			"Every figure on the other tabs is read from ERPNext. Values are as of {0}.",
			[mmDmy(d.today)]
		)}</p>
<div class="mm-scroll"><table class="mm-table mm-table-text"><thead><tr><th>${__(
			"Figure"
		)}</th><th class="is-num">${__("Value")}</th><th>${__(
			"Where it is read from"
		)}</th><th>${__("How it is calculated")}</th></tr></thead><tbody>${figures
			.map(row)
			.join("")}</tbody></table></div></section>
<section class="mm-panel"><h3>${__("The three parts of total required")}</h3><ol class="mm-list">
<li><strong>${__("Working posts")}</strong> = ${__("the Count on the contract line. Total {0}.", [
			mmNum(r.posts),
		])}</li>
<li><strong>${__("Day-off relief")}</strong> = ${__(
			"posts × (days covered − 26) ÷ 26. One person works 26 days in a 30-day month, so a post covered more than 26 days needs relief for the rest. Days covered is 30 for Full Month, 30 − 4 × the weekly days off, or 30 − the monthly days off, or the days in the item code when nothing is set. Lines with service type Manpower need none. Total {0}.",
			[mmNum(r.day_off, 1)]
		)}</li>
<li><strong>${__("Leave relief")}</strong> = ${__(
			"(posts + day-off relief) × 30 ÷ 282. Each person takes 30 days of annual leave, and works 282 days a year (26 × 12 − 30). Total {0}.",
			[mmNum(r.leave, 1)]
		)}</li></ol></section>
<section class="mm-panel"><h3>${__(
			"Not on this page, because the data is not there yet"
		)}</h3><p class="mm-muted">${__(
			"Nothing below is estimated or filled with examples. Each item is left out until ERPNext holds it."
		)}</p>
<div class="mm-scroll"><table class="mm-table mm-table-text"><thead><tr><th>${__(
			"Item"
		)}</th><th>${__("What ERPNext holds today")}</th><th>${__(
			"What the page does"
		)}</th></tr></thead><tbody>${missing
			.map(
				(x) =>
					`<tr><td class="is-strong">${x[0]}</td><td>${x[1]}</td><td>${x[2]}</td></tr>`
			)
			.join("")}</tbody></table></div></section>
<section class="mm-panel"><h3>${__("Rules to confirm")}</h3><ul class="mm-list">${rules
			.map((x) => `<li>${x}</li>`)
			.join("")}</ul></section>`;
	}

	// ---------------------------------------------------------------- events

	set_window(win) {
		if (win.w0 === this.win.w0 && win.key === this.win.key) return;
		this.win = win;
		this.state.key = win.key;
		this.state.start = win.atDefault ? null : win.w0;
		this.state.hov = null;
		this.draw_window();
	}

	set_hover(k) {
		if (this.state.tab !== "cal" || !this.model || k === this.state.hov) return;
		this.state.hov = k;
		this.draw_hover();
	}

	on_click(ev) {
		const hit = (sel) => ev.target.closest(sel);
		const tab = hit("[data-tab]");
		if (tab) {
			this.state.tab = tab.dataset.tab;
			this.state.hov = null;
			return this.render();
		}
		if (!this.model || this.state.tab !== "cal") return;
		const period = hit("[data-period]");
		if (period) return this.set_window(mmResize(this.model, this.win, period.dataset.period));
		const step = hit("[data-step]");
		if (step)
			return this.set_window(mmStepMonth(this.model, this.win, Number(step.dataset.step)));
		if (hit("[data-reset]")) return this.set_window(mmWindow(this.model, "3m", null));
		const month = hit("[data-month]");
		if (month)
			return this.set_window(
				mmWindow(this.model, this.win.key, Number(month.dataset.month))
			);
	}

	on_key(ev) {
		if (!ev.target.closest('[data-mm="handle"]')) return;
		const w = this.win;
		const to = { ArrowLeft: w.w0 - 7, ArrowRight: w.w0 + 7, Home: 0, End: w.maxStart }[ev.key];
		if (ev.key === "PageUp" || ev.key === "PageDown") {
			ev.preventDefault();
			return this.set_window(mmStepMonth(this.model, w, ev.key === "PageUp" ? -1 : 1));
		}
		if (to === undefined) return;
		ev.preventDefault();
		this.set_window(mmWindow(this.model, w.key, to));
	}

	on_pointer_down(ev) {
		const handle = ev.target.closest('[data-mm="handle"]');
		if (!handle || (ev.button !== undefined && ev.button !== 0)) return;
		const rail = handle.parentNode.getBoundingClientRect();
		this.drag = {
			x: ev.clientX,
			w0: this.win.w0,
			width: rail.width || 1,
			left: rail.left,
			moved: false,
		};
		handle.classList.add("is-dragging");
		if (handle.setPointerCapture) handle.setPointerCapture(ev.pointerId);
	}

	on_pointer_move(ev) {
		if (this.drag) {
			const dx = ev.clientX - this.drag.x;
			if (Math.abs(dx) > 3) this.drag.moved = true;
			if (this.drag.moved)
				this.set_window(mmDrag(this.model, this.win, this.drag.w0, dx / this.drag.width));
			return;
		}
		const plot = ev.target.closest("[data-mm-plot]");
		if (!plot) return this.set_hover(null);
		const r = plot.getBoundingClientRect();
		const share = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width));
		this.set_hover(this.win.w0 + Math.round(share * (this.win.days - 1)));
	}

	on_pointer_up(ev) {
		const drag = this.drag;
		if (!drag) return;
		this.end_drag();
		if (drag.moved) return;
		// a plain click on the box goes to the month under the pointer
		const k = Math.max(
			0,
			Math.min(
				this.model.n - 1,
				Math.floor(((ev.clientX - drag.left) / drag.width) * this.model.n)
			)
		);
		const month = this.model.monthStarts.filter((q) => q <= k).pop() || 0;
		this.set_window(mmWindow(this.model, this.win.key, month));
	}

	end_drag() {
		this.drag = null;
		const handle = this.el("handle");
		if (handle) handle.classList.remove("is-dragging");
	}
}
