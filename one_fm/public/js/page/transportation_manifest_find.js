// Staff search, day view, phone choice and card layout for the transportation manifest page.
(function () {
	const METHOD = "one_fm.one_fm.doctype.transportation_manifest.manifest_people.get_day_people";
	const esc = (value) => frappe.utils.escape_html(String(value ?? ""));
	const state = { people: [], rows: {}, term: "", open: null, page: null, $container: null };

	const CSS = `
		.mfst-wrapper .mfst-main { max-width: none; }
		.mfst-wrapper .mfst-stop-employees { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; }
		.mfst-wrapper .mfst-stop-employees .mfst-emp-chip { display: flex; align-items: flex-start; min-width: 0; text-align: left; }
		.mfst-wrapper .mfst-chip-names { min-width: 0; overflow-wrap: anywhere; }
		.mfst-chip-project { font-size: 13px; font-weight: 700; color: var(--mfst-accent); }
		.mfst-chip-site { font-size: 12px; font-weight: 500; color: var(--mfst-text-muted); }
		.mfst-wrapper .mfst-emp-call-btn { min-width: 32px; min-height: 32px; justify-content: center; flex: none; }
		.mfst-wrapper .mfst-qoa-save-btn:disabled { opacity: 0.5; cursor: default; }
		.mfst-find-bar { padding: 12px 16px 0; }
		.mfst-find-bar input { width: 100%; min-height: 44px; }
		.mfst-find { padding: 12px 16px 80px; }
		.mfst-finding .mfst-day, .mfst-finding .mfst-tab-bar-wrapper, .mfst-finding .mfst-main { display: none; }
		.mfst-find-card { display: flex; justify-content: space-between; align-items: center; gap: 12px; width: 100%; text-align: left; padding: 12px 14px; margin-bottom: 8px; border: 1px solid var(--mfst-border); border-radius: 12px; background: var(--mfst-bg-card); color: var(--mfst-text); overflow-wrap: anywhere; }
		.mfst-find-name { display: block; font-size: 15px; font-weight: 700; }
		.mfst-find mark { padding: 0; background: #fde68a; color: inherit; }
		.mfst-find-tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
		.mfst-phone-option { display: block; min-height: 44px; padding: 10px 12px; margin-bottom: 8px; border: 1px solid var(--border-color); border-radius: 10px; overflow-wrap: anywhere; }
		@media (max-width: 1179.98px) { .mfst-wrapper .mfst-stop-employees { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
		@media (max-width: 719.98px) { .mfst-wrapper .mfst-stop-employees { grid-template-columns: minmax(0, 1fr); } }
	`;

	function mount($container, page) {
		state.$container = $container;
		state.page = page;
		$container.find("#mfst-find-style, .mfst-find-bar, .mfst-find").remove();
		$container.append(`<style id="mfst-find-style">${CSS}</style>`);
		$container.find("#mfst-day").before(`
			<div class="mfst-find-bar">
				<input type="search" class="form-control" autocomplete="off"
					placeholder="${esc(__("Search staff, site or project"))}">
			</div>
			<div class="mfst-find" hidden></div>`);
		$container.find(".mfst-find-bar input").val(state.term)
			.on("focus", load)
			.on("input", function () {
				state.term = this.value.trim();
				state.open = null;
				render();
			});
		$container.find(".mfst-find")
			.on("click", "[data-employee]", function () {
				state.open = this.dataset.employee;
				load();
				render();
			})
			.on("click", ".mfst-find-back", () => {
				state.open = null;
				render();
			})
			.on("click", "[data-phone]", function (event) {
				phone(event, this.dataset.phone);
			});
		load();
		render();
	}

	async function load() {
		const reply = await frappe.xcall(METHOD);
		state.people = (reply && reply.people) || [];
		state.rows = {};
		state.people.forEach((person) => person.legs.forEach((leg) => {
			state.rows[leg.row_id] = { person, leg };
		}));
		render();
		state.page.onData();
	}

	function mark(text) {
		const value = String(text ?? "");
		const at = state.term ? value.toLowerCase().indexOf(state.term.toLowerCase()) : -1;
		if (at < 0) return esc(value);
		const end = at + state.term.length;
		return `${esc(value.slice(0, at))}<mark>${esc(value.slice(at, end))}</mark>${esc(value.slice(end))}`;
	}

	// The leg to describe a person by, or null when the term or the camp excludes them.
	function matchedLeg(person) {
		const camp = state.page.accommodation();
		const legs = camp ? person.legs.filter((leg) => leg.accommodation === camp) : person.legs;
		const term = state.term.toLowerCase();
		const has = (value) => String(value).toLowerCase().includes(term);
		const hit = legs.find((leg) => has(leg.site) || has(leg.project));
		return hit || (has(person.name) && legs[0]) || null;
	}

	function identity(person, leg) {
		return `<span class="mfst-find-name">${mark(person.name)}</span>
			<span class="mfst-chip-names">
				<span class="mfst-chip-project">${mark(leg.project)}</span>
				<span class="mfst-chip-site">${[leg.site && mark(leg.site), esc(leg.role)].filter(Boolean).join(" · ")}</span>
			</span>`;
	}

	function render() {
		if (!state.$container) return;
		const searching = !!state.term;
		state.$container.find(".mfst-wrapper").toggleClass("mfst-finding", searching);
		const $find = state.$container.find(".mfst-find").prop("hidden", !searching);
		if (!searching) return;
		const person = state.people.find((p) => p.employee === state.open);
		$find.html(person ? dayHtml(person) : resultsHtml());
	}

	function resultsHtml() {
		const hits = state.people.map((person) => ({ person, leg: matchedLeg(person) })).filter((hit) => hit.leg);
		if (!hits.length) {
			const wider = state.page.accommodation()
				? __("Switch to All accommodations to search every camp.") : "";
			return `<p class="text-muted">${esc(__("Nothing matched {0}. You can search by staff name, site or project.", [state.term]))}
				${esc(wider)}</p>`;
		}
		return hits.map(({ person, leg }) => `
			<button type="button" class="mfst-find-card" data-employee="${esc(person.employee)}">
				<span>${identity(person, leg)}</span>
				<span class="badge badge-secondary">${esc(__("Trip legs: {0}", [person.legs.length]))}</span>
			</button>`).join("");
	}

	function dayHtml(person) {
		const first = person.legs[0];
		const camps = [...new Set(person.legs.map((leg) => leg.camp_label).filter(Boolean))].join(", ");
		const legs = person.legs.map((leg) => `
			<div class="mfst-find-card">
				<span>
					<span class="mfst-find-name">${esc(leg.trip_name)}</span>
					<span class="mfst-chip-site">
						${esc(__("Departs {0}, arrives {1}, stop {2}", [leg.departure || "-", leg.arrival || "-", leg.stop_sequence]))}<br>
						${esc(leg.vehicle_no)} · ${esc(leg.manifest)}
					</span>
					<span class="mfst-find-tags">
						<span class="badge badge-secondary">${esc(leg.attendance ? __(leg.attendance) : __("Not marked"))}</span>
						<span class="badge badge-secondary">${esc(leg.locked ? __("Verified and locked") : __("Not locked"))}</span>
					</span>
				</span>
			</div>`).join("");
		return `
			<button type="button" class="btn btn-default btn-sm mfst-find-back">${esc(__("Back to results"))}</button>
			<div class="mfst-find-card">
				<span>
					${identity(person, first)}
					<span class="mfst-chip-site">${esc(person.employee)} · ${esc(camps)}</span>
				</span>
				<button type="button" class="btn btn-default btn-sm" data-phone="${esc(first.row_id)}">${esc(__("Call"))}</button>
			</div>
			${legs}`;
	}

	// Phones only dial a saved number reliably in international form, but most Employee
	// numbers are saved as "965XXXXXXXX" with no "+", some as "00..." and some as the
	// bare 8-digit Kuwait number. Anything too short to be a phone number is left as is.
	function dialNumber(mobile) {
		const raw = String(mobile || "").trim();
		const digits = raw.replace(/\D/g, "");
		if (!digits) return "";
		if (raw.startsWith("+")) return `+${digits}`;
		if (digits.startsWith("00")) return `+${digits.slice(2)}`;
		if (digits.length === 8) return `+965${digits}`;
		if (digits.length > 8) return `+${digits}`;
		return digits;
	}

	function option(label, mobile, caption, missing) {
		const number = dialNumber(mobile);
		if (!number) {
			return `<div class="mfst-phone-option"><strong>${esc(label)}</strong><br>${esc(missing)}</div>`;
		}
		return `<a class="mfst-phone-option" href="tel:${esc(number)}">
			<strong>${esc(label)}: ${esc(number)}</strong><br>${esc(caption)}</a>`;
	}

	function phone(event, rowId) {
		event.stopPropagation();
		const { person, leg } = state.rows[rowId];
		const reliever = leg.reliever;
		const who = reliever || person;
		const boss = leg.supervisor;
		const supervisorMissing = boss
			? __("{0} has no mobile number on file.", [boss.name])
			: __("No supervisor is set for {0}. Fill the supervisor field on the Operations Shift.", [leg.site || leg.shift]);
		const dialog = new frappe.ui.Dialog({ title: esc(person.name) });
		dialog.$body.html(
			option(reliever ? __("Reliever") : __("Staff"), who.mobile, who.name,
				__("No mobile number on file for {0}.", [who.name]))
			+ option(__("Supervisor"), boss && boss.mobile, boss && `${boss.name}, ${boss.role}`, supervisorMissing)
		);
		dialog.show();
	}

	function lines(rowId) {
		const found = state.rows[rowId];
		if (!found) return "";
		return `<span class="mfst-chip-project">${esc(found.leg.project)}</span>
			<span class="mfst-chip-site">${esc([found.leg.site, found.leg.role].filter(Boolean).join(" · "))}</span>`;
	}

	window.mfstFind = {
		mount,
		load,
		render,
		lines,
		phone,
		dialNumber,
		has: (rowId) => !!state.rows[rowId],
		skipped: (rowId) => !!(state.rows[rowId] && state.rows[rowId].leg.requires_reliever),
	};
})();
