// Day figures on the manifest page: counter tiles, onboarding by project and lock notifications.
window.mfstDay = (function () {
	const API = "one_fm.one_fm.doctype.transportation_manifest.";
	const esc = (value) => frappe.utils.escape_html(String(value == null ? "" : value));

	const state = { tab: "schedule", project: null, summary: null, notices: [], trips: null, token: 0 };
	let $root = null;
	let $schedule = null;
	let getCamp = () => "";

	function mount($target, options) {
		$root = $target;
		$schedule = options.$schedule;
		getCamp = options.getCamp;
		$root.on("click", "[data-day-tab]", function () {
			state.tab = this.dataset.dayTab;
			render();
		});
		$root.on("click", "[data-project]", function () {
			const project = this.dataset.project;
			state.project = state.project === project ? null : project;
			state.trips = null;
			render();
			if (state.project !== null) loadTrips(state.token);
		});
		render();
		refresh();
	}

	// Drops every figure before refetching so nothing carries over from the previous camp.
	function reset() {
		state.summary = null;
		state.notices = [];
		state.project = null;
		state.trips = null;
		render();
		refresh();
	}

	function campArgs() {
		const camp = getCamp();
		return camp ? { accommodation: camp } : {};
	}

	function refresh() {
		const token = ++state.token;
		Promise.all([
			frappe.xcall(API + "manifest_day.get_day_summary", campArgs()),
			frappe.xcall(API + "manifest_lock_notice.get_lock_notifications", campArgs()),
		]).then(([summary, notices]) => {
			if (token !== state.token) return;
			state.summary = summary;
			state.notices = notices || [];
			render();
			if (state.project !== null) loadTrips(token);
		});
	}

	function loadTrips(token) {
		const project = state.project;
		frappe.xcall(API + "manifest_day.get_project_trip_rows", { project, ...campArgs() }).then((reply) => {
			if (token !== state.token || project !== state.project) return;
			state.trips = reply;
			render();
		});
	}

	function showLock(notice) {
		if (!notice) return;
		frappe.msgprint({ title: __("Stop locked"), message: esc(notice.confirmation) });
	}

	function tile(value, label, definition) {
		return `<div class="mfst-tile">
			<div class="mfst-tile-val">${value}</div>
			<div class="mfst-tile-lbl">${esc(label)}</div>
			<div class="mfst-tile-def">${esc(definition)}</div>
		</div>`;
	}

	function tiles() {
		const counters = state.summary.counters;
		const definitions = state.summary.definitions;
		const outOf = (value, total) => `${value} <small>${esc(__("of {0}", [total]))}</small>`;
		return `<div class="mfst-tiles">
			${tile(counters.staff, __("Staff"), definitions.staff)}
			${tile(counters.departures, __("Departures"), definitions.departures)}
			${tile(counters.boarding, __("Boarding"), definitions.boarding)}
			${tile(outOf(counters.checked_in, counters.boarding), __("Checked in"), definitions.checked_in)}
			${tile(counters.qoa_failed, __("QOA failed"), definitions.qoa_failed)}
			${tile(outOf(counters.stops_locked, counters.stops_total), __("Stops locked"), definitions.stops_locked)}
		</div>`;
	}

	function tripTable(showCamp) {
		if (!state.trips) return `<div class="mfst-day-empty">${esc(__("Loading trips…"))}</div>`;
		const heads = [__("Departs"), __("Arrives"), __("Trip"), __("Vehicle"), __("Stop"), __("Site")]
			.concat(showCamp ? [__("Camp")] : [], [__("Staff"), __("Checked in")]);
		const body = state.trips.rows.map((row) => {
			const cells = [row.departure_time, row.arrival_time, row.trip_name, row.vehicle_no, row.stop_sequence, row.site]
				.concat(showCamp ? [row.camp_label] : [], [row.staff, row.checked_in]);
			return `<tr>${cells.map((cell) => `<td>${esc(cell)}</td>`).join("")}</tr>`;
		}).join("");
		return `<div class="mfst-day-scroll"><table class="mfst-day-table">
			<thead><tr>${heads.map((head) => `<th>${esc(head)}</th>`).join("")}</tr></thead>
			<tbody>${body}</tbody>
		</table></div>`;
	}

	function onboarding() {
		const data = state.summary.onboarding;
		const rows = data.projects.map((project) => {
			const open = state.project === project.project;
			const facts = [__("{0} site(s)", [project.sites]), __("{0} trip departure(s)", [project.departures])];
			if (data.show_camp_column) facts.push(project.camps.join(", "));
			return `<div class="mfst-proj">
				<button type="button" class="mfst-proj-row" data-project="${esc(project.project)}" aria-expanded="${open}">
					<span class="mfst-proj-count">${project.staff}</span>
					<span class="mfst-proj-name">${esc(project.label)}<small>${esc(facts.join(" · "))}</small></span>
					<span class="mfst-proj-bar"><i style="width:${project.share}%"></i></span>
					<span class="mfst-proj-share">${project.share}%</span>
				</button>
				${open ? tripTable(data.show_camp_column) : ""}
			</div>`;
		}).join("");
		return `<div class="mfst-day-total">
			${esc(__("{0} staff onboarding across {1} project(s)", [data.total_staff, data.project_count]))}
		</div>${rows}`;
	}

	function notifications() {
		if (!state.notices.length) return `<div class="mfst-day-empty">${esc(__("No stop has been locked yet."))}</div>`;
		return state.notices.map((notice) => {
			const to = notice.recipients.map((person) => person.employee_name || person.employee).join(", ");
			const missing = notice.no_recipient_projects.join(", ");
			return `<div class="mfst-note">
				<strong>${esc(notice.subject)}</strong>
				<div>${esc(notice.message)}</div>
				${to ? `<div class="mfst-note-to">${esc(__("To: {0}", [to]))}</div>` : ""}
				${missing ? `<div class="mfst-note-to">${esc(__("No supervisor set for: {0}", [missing]))}</div>` : ""}
			</div>`;
		}).join("");
	}

	function pane() {
		if (state.tab === "onboarding") return onboarding();
		if (state.tab === "notifications") return notifications();
		return "";
	}

	function render() {
		$schedule.toggleClass("mfst-hidden", state.tab !== "schedule");
		const tabs = [
			["schedule", __("Schedule")],
			["onboarding", __("Onboarding and attendance")],
			["notifications", __("Notifications ({0})", [state.notices.length])],
		].map(([key, label]) => `<button type="button" role="tab" class="mfst-day-tab"
			data-day-tab="${key}" aria-selected="${state.tab === key}">${esc(label)}</button>`).join("");

		let content = `<div class="mfst-day-empty">${esc(__("Loading figures…"))}</div>`;
		if (state.summary) {
			const empty = state.summary.is_empty
				? `<div class="mfst-day-empty">${esc(__("No manifest rows for this accommodation today."))}</div>`
				: "";
			content = tiles() + (state.tab === "notifications" ? notifications() : empty || pane());
		}
		$root.html(`<div class="mfst-day-tabs" role="tablist">${tabs}</div>${content}`);
	}

	return { mount, reset, refresh, showLock };
})();
