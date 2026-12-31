/**
 * Transportation Manifest — Persistent Frappe Page
 *
 * URL: /app/transportation-manifest-page/<Route_Plan_Name>
 *
 * Fetches manifest data from the server using the plan name in the URL,
 * then renders the same manifest UI previously served via a blob: URL.
 * Redesigned for DRIVERS — large text, big tap targets, mobile-first.
 */

// Camp filter and view, mirrored in the URL query so a view switch and a reload keep them.
const MFST_BOARD = "one_fm.one_fm.doctype.transportation_manifest.manifest_board.";
const MFST_STATE = { accommodation: "", view: "vehicle", accommodations: [], slots: null, vehicle: null, slot: null };

function mfstReadState() {
	const q = new URLSearchParams(window.location.search);
	MFST_STATE.accommodation = q.get("accommodation") || "";
	MFST_STATE.view = q.get("view") === "time" ? "time" : "vehicle";
}

function mfstWriteState() {
	const url = new URL(window.location.href);
	url.searchParams.delete("accommodation");
	url.searchParams.delete("view");
	if (MFST_STATE.accommodation) url.searchParams.set("accommodation", MFST_STATE.accommodation);
	if (MFST_STATE.view === "time") url.searchParams.set("view", "time");
	history.replaceState(history.state, "", url.toString());
}

// Departure slots of the day for one camp (all camps when blank), earliest first.
function mfstFetchSlots(camp) {
	return frappe.xcall(MFST_BOARD + "get_trip_time_slots", camp ? { accommodation: camp } : {})
		.then((slots) => slots || []);
}

frappe.pages["transportation-manifest-page"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Transportation Manifest"),
		single_column: true,
	});

	// Remove Frappe page header — we render our own branded header
	$(wrapper).find(".page-head").hide();

	const $container = $(wrapper).find(".layout-main-section");
	$container.empty();

	// Extract plan name from URL: /app/transportation-manifest-page/<plan_name>
	const route = frappe.get_route();
	const planName = route.length > 1 ? route.slice(1).join("/") : "";

	const STATE_STYLES = `
		<style>
			.mfst-state-screen { display:flex; flex-direction:column; align-items:center; justify-content:center; padding:80px 40px; text-align:center; min-height:60vh; font-family:'Google Sans',Roboto,sans-serif; }
			.mfst-state-screen .mfst-state-icon { font-size:64px; margin-bottom:20px; color:#9ca3af; }
			.mfst-state-screen .mfst-state-icon.error { color:#ef4444; }
			.mfst-state-screen h2 { font-size:24px; font-weight:700; color:#1f1f1f; margin:0 0 10px; }
			.mfst-state-screen p { font-size:15px; line-height:1.7; color:#6b7280; margin:0 0 24px; max-width:480px; }
			.mfst-state-btn { display:inline-flex; align-items:center; gap:8px; padding:12px 28px; border-radius:8px; font-size:14px; font-weight:600; text-decoration:none; cursor:pointer; border:none; transition:all 0.2s; }
			.mfst-state-btn-primary { background:#f97316; color:#fff; }
			.mfst-state-btn-primary:hover { background:#ea580c; transform:translateY(-1px); box-shadow:0 4px 12px rgba(249,115,22,0.3); }
			.mfst-state-btn-secondary { background:#f3f4f6; color:#374151; border:1px solid #d1d5db; }
			.mfst-state-btn-secondary:hover { background:#e5e7eb; }
			.mfst-state-btn-group { display:flex; gap:12px; flex-wrap:wrap; justify-content:center; }
			@keyframes mfst-spin { to { transform:rotate(360deg); } }
			.mfst-spinner { width:48px; height:48px; border:4px solid #e5e7eb; border-top-color:#f97316; border-radius:50%; animation:mfst-spin 0.8s linear infinite; margin-bottom:24px; }
		</style>
	`;

	if (!planName) {
		// Fetch the latest Route Plan and redirect to it
		frappe.db.get_list("Route Plan", {
			fields: ["name"],
			order_by: "creation desc",
			limit: 1
		}).then(records => {
			if (records && records.length > 0) {
				frappe.set_route("transportation-manifest-page", records[0].name);
			} else {
				$container.html(`
					${STATE_STYLES}
					<link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:opsz,wght,FILL,GRAD@20..48,100..700,0..1,-50..200" rel="stylesheet">
					<div class="mfst-state-screen">
						<span class="material-symbols-outlined mfst-state-icon">directions_bus</span>
						<h2>No Transportation Plan Selected</h2>
						<p>
							To view a manifest, open the <strong>Transportation Schedule</strong> page,
							select a plan, and tap the <strong>Manifest</strong> button.
						</p>
						<a href="/app/transportation-schedule" class="mfst-state-btn mfst-state-btn-primary">
							<span class="material-symbols-outlined" style="font-size:18px">arrow_back</span>
							Go to Transportation Schedule
						</a>
					</div>
				`);
			}
		});
		return;
	}

	// Show loading
	$container.html(`
		${STATE_STYLES}
		<link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:opsz,wght,FILL,GRAD@20..48,100..700,0..1,-50..200" rel="stylesheet">
		<div class="mfst-state-screen">
			<div class="mfst-spinner"></div>
			<h2>Loading Manifest…</h2>
			<p>Fetching vehicle assignments and employee data. This usually takes a few seconds.</p>
		</div>
	`);

	function loadPlan(vehicles) {
		return frappe.call({
			method: "one_fm.one_fm.page.transportation_schedule.transportation_schedule.get_manifest_data_for_plan",
			args: vehicles ? { plan_name: planName, vehicles: JSON.stringify(vehicles) } : { plan_name: planName },
			async: true,
		});
	}

	function loadFullPlan() {
		loadPlan(null).then(showPlan, renderLoadError);
	}

	// Trip time view loads the first slot's vehicles first, then the whole day.
	mfstReadState();
	Promise.all([
		frappe.xcall(MFST_BOARD + "get_active_accommodations").catch(() => []),
		MFST_STATE.view === "time" ? mfstFetchSlots(MFST_STATE.accommodation).catch(() => null) : null,
	]).then(([accommodations, slots]) => {
		MFST_STATE.accommodations = accommodations || [];
		if (!MFST_STATE.accommodations.some((a) => a.name === MFST_STATE.accommodation)) {
			MFST_STATE.accommodation = "";
		}
		MFST_STATE.slots = slots;
		const first = (slots || [])[0];
		if (!first) {
			loadFullPlan();
			return;
		}
		const vehicles = [...new Set(first.trips.map((t) => t.vehicle_no))];
		loadPlan(vehicles).then((r) => {
			if (r.message && r.message.status === "ok") renderManifest($container, r.message, true);
		}).always(loadFullPlan);
	});

	function showPlan(r) {
		if (!r.message || r.message.status === "empty") {
			$container.html(`
				${STATE_STYLES}
				<div class="mfst-state-screen">
					<span class="material-symbols-outlined mfst-state-icon">inventory_2</span>
					<h2>No Assignments Yet</h2>
					<p>
						This plan doesn't have any vehicle assignments saved yet.<br>
						Ask the Dispatcher to assign vehicles and employees in the Transportation Schedule first.
					</p>
					<a href="/app/transportation-schedule" class="mfst-state-btn mfst-state-btn-primary">
						<span class="material-symbols-outlined" style="font-size:18px">arrow_back</span>
						Open Transportation Schedule
					</a>
				</div>
			`);
			return;
		}

		if (r.message.status !== "ok") {
			$container.html(`
				${STATE_STYLES}
				<div class="mfst-state-screen">
					<span class="material-symbols-outlined mfst-state-icon error">error_outline</span>
					<h2>Something Went Wrong</h2>
					<p>${frappe.utils.escape_html(r.message.message || "We couldn't load this manifest. Please try again or contact the Dispatcher.")}</p>
					<div class="mfst-state-btn-group">
						<button class="mfst-state-btn mfst-state-btn-primary" onclick="location.reload()">
							<span class="material-symbols-outlined" style="font-size:18px">refresh</span>
							Try Again
						</button>
						<a href="/app/transportation-schedule" class="mfst-state-btn mfst-state-btn-secondary">
							Go to Schedule
						</a>
					</div>
				</div>
			`);
			return;
		}

		// Render the manifest
		renderManifest($container, r.message);
	}

	// A failed fetch is not automatically a dead connection. A supervisor who was never
	// granted Route Plan access, and a link to a plan that has since been deleted, both
	// land here too — and telling either of them to check their internet sends the
	// problem to the wrong person. Name the actual failure.
	function renderLoadError(xhr) {
		const status = (xhr && xhr.status) || 0;

		let icon = "wifi_off";
		let title = __("Unable to Load Manifest");
		let body =
			__("We couldn't reach the server. Please check your internet connection and try again.") +
			"<br>" +
			__("If the problem continues, contact the Dispatcher for help.");

		if (status === 403) {
			icon = "lock";
			title = __("You Don't Have Access to This Manifest");
			body =
				__("Your account isn't permitted to open Transportation plans.") +
				"<br>" +
				__("Ask the Dispatcher to request Route Plan access for you.");
		} else if (status === 404) {
			icon = "search_off";
			title = __("Manifest Not Found");
			body =
				__("Plan {0} no longer exists — it may have been deleted, or this link is out of date.", [
					`<strong>${frappe.utils.escape_html(planName)}</strong>`,
				]) +
				"<br>" +
				__("Open the Transportation Schedule and pick the plan again.");
		} else if (status === 417) {
			icon = "error_outline";
			title = __("Something Went Wrong");
			body =
				serverMessage(xhr) ||
				__("We couldn't load this manifest. Please try again or contact the Dispatcher.");
		} else if (status >= 500) {
			icon = "error_outline";
			title = __("Server Error");
			body =
				__("The server couldn't build this manifest.") +
				"<br>" +
				__("Please try again in a moment, or contact the Dispatcher if it keeps failing.");
		}

		$container.html(`
			${STATE_STYLES}
			<div class="mfst-state-screen">
				<span class="material-symbols-outlined mfst-state-icon error">${icon}</span>
				<h2>${title}</h2>
				<p>${body}</p>
				<div class="mfst-state-btn-group">
					<button class="mfst-state-btn mfst-state-btn-primary" onclick="location.reload()">
						<span class="material-symbols-outlined" style="font-size:18px">refresh</span>
						${__("Try Again")}
					</button>
					<a href="/app/transportation-schedule" class="mfst-state-btn mfst-state-btn-secondary">
						${__("Go to Schedule")}
					</a>
				</div>
			</div>
		`);
	}

	// frappe.throw() ships the real reason back in _server_messages; show that rather
	// than a house-written guess at what the server objected to.
	function serverMessage(xhr) {
		try {
			const messages = JSON.parse((xhr.responseJSON || {})._server_messages || "[]");
			return frappe.utils.escape_html(JSON.parse(messages[0]).message || "");
		} catch (e) {
			return "";
		}
	}
};


// ════════════════════════════════════════════════════════════════════════════
//  MANIFEST RENDERER — Driver-Friendly Design
// ════════════════════════════════════════════════════════════════════════════

function renderManifest($container, data, partial) {
	const ROUTE_DATA = data.route_data;
	// Rendered again once the whole day has loaded; drop the first render's handlers.
	$container.off();
	const SITE_URL = window.location.origin;
	const FRAPPE_CSRF_TOKEN = frappe.csrf_token;

	// Inject CSS + HTML skeleton
	$container.html(getManifestHTML());

	// Inject CSS into head
	if (!document.getElementById("manifest-page-css")) {
		const style = document.createElement("style");
		style.id = "manifest-page-css";
		style.textContent = getManifestCSS();
		document.head.appendChild(style);
	}

	// ── State ──
	let activeView = null;
	let activeSlot = null;
	let shipmentEmployees = {};
	let shipmentReturnEmployees = {};
	let shipmentSiteLocations = {};
	let shipmentShiftNames = {};
	let shipmentOwnDirections = {};

	// Expose state globally for modal scripts
	window.manifestData = data;
	// The setting is not readable by the client; the server sends it with the plan.
	const restrictRambo = Number((data || {}).restrict_reliever_search_to_rambo) === 1;
	window.checkerState = window.checkerState || {};

	// ── Utilities ──
	function fmtTime(isoStr) {
		if (!isoStr) return "—";
		const d = new Date(isoStr);
		return d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kuwait" });
	}

	function escHtml(s) {
		if (!s) return "";
		return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
	}

	// a driver or supervisor identifies the bus on site by its plate and
	// model, so both are shown as "<plate>, <model>". A vehicle whose master record
	// carries no model shows the plate alone - no trailing comma.
	function vehicleString(meta) {
		return [meta.license_plate, meta.model].filter(Boolean).join(", ");
	}

	function showToast(msg) {
		const toast = document.createElement("div");
		toast.textContent = msg;
		toast.style.cssText = "position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#333;color:#fff;padding:12px 24px;border-radius:12px;font-size:15px;z-index:9999;opacity:0;transition:opacity 0.3s;font-family:var(--mfst-font-body);box-shadow:0 4px 12px rgba(0,0,0,0.25)";
		document.body.appendChild(toast);
		requestAnimationFrame(() => toast.style.opacity = "1");
		setTimeout(() => { toast.style.opacity = "0"; setTimeout(() => toast.remove(), 300); }, 2500);
	}

	function showNoNumber(name) {
		showToast("No mobile number on file for " + name);
	}

	function copyNumber(event, mobile) {
		event.preventDefault();
		event.stopPropagation();
		navigator.clipboard.writeText(mobile).then(() => {
			showToast("Number Copied: " + mobile);
		}).catch(() => {
			showToast(mobile);
		});
	}

	// Make functions globally accessible for onclick handlers
	window._mfst_showNoNumber = showNoNumber;
	window._mfst_copyNumber = copyNumber;

	// ── Per-camp attendance-check lock (MA2-11) ──
	// Trigger unlocks the next pickup camp for checks; Complete locks the active
	// camp. Both persist server-side (active_stop_sequence) via the shared manifest
	// API, then we sync the local pointer and re-render the current route.
	// The server answers with every run's pointer, so only the run that was acted on
	// moves and its neighbours on the same vehicle keep their own state.
	function _setActiveStopAndRerender(vehicleLabel, reply) {
		const meta = (ROUTE_DATA.vehicleMeta ?? {})[vehicleLabel];
		if (meta && reply) {
			meta.active_stop_by_trip = reply.active_stop_by_trip || meta.active_stop_by_trip || {};
			meta.active_stop_sequence = reply.active_stop_sequence;
		}
		rerender();
		window.mfstFind.load();
	}

	// Redraws whichever view is open from checkerState and refetches the day figures.
	function rerender() {
		if (MFST_STATE.view === "time") {
			if (activeSlot) renderSlot(activeSlot);
		} else if (activeView) {
			renderRoute(activeView);
		}
		window.mfstDay.refresh();
	}

	// One call for the whole stop, not one per chip. Every row at a stop belongs
	// to the same parent manifest, so twenty individual check-ins are twenty reads and
	// twenty saves of one document - slow at a departure, and the exact shape the
	// stale-timestamp retry exists for.
	window._mfst_markAllPresent = function (button) {
		let rowIds;
		try {
			rowIds = JSON.parse($(button).attr("data-rows") || "[]");
		} catch (e) {
			rowIds = [];
		}
		if (!rowIds.length) return;

		// Disabled immediately: a driver double-tapping at a departure should not send the
		// same stop twice.
		$(button).prop("disabled", true);

		frappe.call({
			method: "one_fm.one_fm.api.doc_methods.transportation_manifest.mark_manifest_rows_present",
			args: { row_names: rowIds },
			freeze: true,
			freeze_message: __("Marking everyone present…"),
			callback: function (r) {
				if (!r.message || !r.message.rows) return;

				r.message.rows.forEach(function (row) {
					window.checkerState[row.name] = window.checkerState[row.name] || {};
					window.checkerState[row.name].attendance = row.attendance_status;
					window.checkerState[row.name].qoa = row.qoa_status;
					window.checkerState[row.name].qoa_fail_reason = row.qoa_reason;
				});

				// AC2: every chip goes solid green with its checkmark, which is what
				// empChipHtml already draws for Present + Pass.
				rerender();
			},
			always: function () {
				$(button).prop("disabled", false);
			}
		});
	};

	window._mfst_triggerStop = function (manifest, stopSeq, vehicleLabel, tripId) {
		frappe.call({
			method: "one_fm.one_fm.doctype.transportation_manifest.manifest_sheet.trigger_attendance_check",
			args: { manifest: manifest, stop_sequence: stopSeq, trip_id: tripId || "" },
			freeze: true,
			freeze_message: __("Unlocking stop…"),
			callback: function (r) {
				if (r.message) _setActiveStopAndRerender(vehicleLabel, r.message);
			}
		});
	};

	window._mfst_completeStop = function (manifest, stopSeq, vehicleLabel, tripId, rowNames) {
		frappe.call({
			method: "one_fm.one_fm.doctype.transportation_manifest.manifest_sheet.complete_stop",
			// The rows this card shows; other legs of the run can share its stop number.
			args: { manifest: manifest, stop_sequence: stopSeq, trip_id: tripId || "", row_names: rowNames || "" },
			freeze: true,
			freeze_message: __("Locking stop…"),
			callback: function (r) {
				if (!r.message) return;
				_setActiveStopAndRerender(vehicleLabel, r.message);
				window.mfstDay.showLock(r.message.lock_notification);
			}
		});
	};

	// The row ids at a stop that nobody has checked in yet. A chip already
	// carrying an attendance status is one the driver decided on; the bulk action means
	// "everyone I have not marked yet is here", so it must not overwrite that.
	// "Day Off" or "Leave" when the rider is not working on the manifest date (HD 1990277).
	// Such a rider keeps a grey label on their chip, cannot be checked in and is not
	// counted as boarding; the server works the label out from the roster and leave.
	// A rider already checked in before the label appeared keeps that mark: the driver's
	// decision outranks a roster change made afterwards, as it does on the server.
	function offDutyStatus(e) {
		if (typeof e !== "object" || e === null || !e.off_duty_status) return "";
		const state = (window.checkerState || {})[e.row_id] || {};
		return state.attendance ? "" : e.off_duty_status;
	}

	// The riders of a list who actually travel: everyone but Day Off / Leave.
	function ridingCount(employees) {
		return (employees || []).filter((e) => !offDutyStatus(e)).length;
	}

	function uncheckedRowIds(employees) {
		// Row ids only: an employee id is not a manifest row and would hit every appearance.
		// Day Off / Leave riders are never checked in, so they are never pending.
		return (employees || []).map(function (e) {
			return (typeof e === "object" && e !== null && !offDutyStatus(e)) ? (e.row_id || "") : "";
		}).filter(function (rowId) {
			return rowId && !(window.checkerState[rowId] || {}).attendance;
		});
	}

	function bulkPresentBtnHtml(employees) {
		const pending = uncheckedRowIds(employees);
		if (!pending.length) {
			return "";
		}

		// The ids ride on a data attribute rather than in the onclick string: a row name is
		// generated by Frappe and needs no quoting here, and the handler reads them back
		// with JSON.parse so one malformed id cannot break the whole card.
		const payload = JSON.stringify(pending).replace(/&/g, "&amp;").replace(/"/g, "&quot;");
		return `<button class="mfst-depart-btn mfst-bulk-present" data-rows="${payload}"
			onclick="window._mfst_markAllPresent(this)">
			<span class="material-symbols-outlined" style="font-size:16px;vertical-align:middle">done_all</span>
			Mark All Present (${pending.length})</button>`;
	}

	function empChipHtml(e, chipStyle, interactive) {
		const isObj = typeof e === "object" && e !== null;
		const name = isObj ? (e.name || "—") : (e || "—");
		// The row id is the only key for one appearance of a rider. It never falls back to
		// the employee id: the same person on two trips would then share one state.
		const rowId = isObj ? (e.row_id || "") : "";
		// The label always shows. An unmarked labelled rider needs no pickup, so the chip is
		// greyed out and is no tap target. One checked in before the label appeared keeps
		// that mark, still counts and stays tappable: the QOA, a reliever for an Absent, or
		// clearing the mark are still the driver's to record (the server refuses only a new
		// or changed mark).
		const offDutyLabel = isObj ? (e.off_duty_status || "") : "";
		const offDuty = offDutyStatus(e);
		// Without a row there is nothing to record attendance against, so no tap target.
		interactive = !!interactive && !!rowId && !offDuty;
		const rawMobile = (typeof e === "object" && e !== null) ? (e.mobile || "") : "";
		const mobile = rawMobile.replace(/[^\d+\-() ]/g, "");

		const state = window.checkerState[rowId] || {};

		let classes = "mfst-emp-chip";
		let displayName = name;
		let statusIcon = "";

		let replacementHtml = "";

		if (state.replacement) {
			classes += " mfst-state-replacement";
			// Keep displayName as original employee — show reliever separately
			statusIcon = `<span class="material-symbols-outlined mfst-chip-status-icon">swap_horiz</span>`;
		} else if (state.attendance === "Absent") {
			classes += " mfst-state-error";
			statusIcon = `<span class="material-symbols-outlined mfst-chip-status-icon">close</span>`;
		} else if (state.attendance === "Present" && state.qoa === "Fail") {
			classes += " mfst-state-warning";
			statusIcon = `<span class="material-symbols-outlined mfst-chip-status-icon">warning</span>`;
		} else if (state.attendance === "Present" && state.qoa === "Pass") {
			classes += " mfst-state-success";
			statusIcon = `<span class="material-symbols-outlined mfst-chip-status-icon">check_circle</span>`;
		}

		if (interactive) {
			classes += " mfst-interactive";
		}

		let offDutyHtml = "";
		if (offDutyLabel) {
			if (offDuty) classes += " mfst-state-off-duty";
			offDutyHtml = `<span class="mfst-chip-off-duty">${escHtml(__(offDutyLabel))}</span>`;
		}

		const esc = s => s.replace(/&/g,"&amp;").replace(/"/g,"&quot;").replace(/'/g,"&#39;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
		const safeName = esc(displayName);
		const safeMobile = esc(mobile);

		// Reliever covering note: who this rider stands in for, why, and the leave dates.
		let coveringHtml = "";
		if (isObj && e.is_reliever) {
			classes += " mfst-state-covering";
			const coveredName = e.relieving_employee_name || __("Not available");
			const coveringParts = [__("Covering {0}", [coveredName])];
			if (e.absence_reason) coveringParts.push(__(e.absence_reason));
			if (e.leave_from && e.leave_to) {
				coveringParts.push(e.leave_from === e.leave_to ? e.leave_from : `${e.leave_from} → ${e.leave_to}`);
			}
			coveringHtml = `<span class="mfst-chip-covering">${esc(coveringParts.join(" · "))}</span>`;
		}
		let phoneIcon;

		// For replacement chips, phone icon targets the reliever's number
		const effectiveMobile = (state.replacement && state.replacement.mobile)
			? state.replacement.mobile.replace(/[^\d+\-() ]/g, "")
			: safeMobile;

		if (window.mfstFind.has(rowId)) {
			phoneIcon = `<span class="mfst-emp-call-btn" role="button" tabindex="0" title="${__("Call")}" onclick="window.mfstFind.phone(event, '${esc(rowId)}')"><span class="material-symbols-outlined">call</span></span>`;
		} else if (effectiveMobile || mobile) {
			const mobToUse = esc(window.mfstFind.dialNumber(effectiveMobile || safeMobile));
			const isMobile = /Android|iPhone|iPad|iPod|webOS|BlackBerry/i.test(navigator.userAgent);
			if (isMobile) {
				phoneIcon = `<a href="tel:${mobToUse}" class="mfst-emp-call-btn" title="Call ${mobToUse}" onclick="event.stopPropagation()"><span class="material-symbols-outlined">call</span></a>`;
			} else {
				phoneIcon = `<span class="mfst-emp-call-btn" title="Copy ${mobToUse}" onclick="window._mfst_copyNumber(event,'${mobToUse}')"><span class="material-symbols-outlined">call</span></span>`;
			}
		} else {
			phoneIcon = `<span class="mfst-emp-call-btn mfst-emp-call-disabled" title="No mobile number" onclick="event.stopPropagation();window._mfst_showNoNumber('${safeName}')"><span class="material-symbols-outlined">call</span></span>`;
		}

		// Build replacement sub-line showing reliever name beneath the original
		if (state.replacement) {
			const safeRelieverName = esc(state.replacement.name || "—");
			replacementHtml = `<span class="mfst-chip-reliever"><span class="material-symbols-outlined" style="font-size:13px">person_add</span> ${safeRelieverName}</span>`;
		}

		if (state.attendance === "Absent" && !state.replacement && window.mfstFind.skipped(rowId)) {
			statusIcon += `<span class="material-symbols-outlined mfst-chip-status-icon" title="${__("Needs a reliever")}">warning</span>`;
		}

		const onclickAttr = interactive ? ` onclick="window._mfst_openCheckInModal('${esc(rowId)}', '${safeName}')"` : "";

		// Two-line chip layout for replacements: original name (struck) + reliever name below
		const lines = window.mfstFind.lines(rowId);
		const nameBlock = state.replacement
			? `<span class="mfst-chip-names"><span class="mfst-chip-original">${safeName}</span>${lines}${coveringHtml}${replacementHtml}</span>`
			: `<span class="mfst-chip-names"><span class="mfst-chip-name">${safeName}</span>${lines}${coveringHtml}</span>`;

		return `<span class="${classes}"${onclickAttr}>${nameBlock}${offDutyHtml}${statusIcon}${phoneIcon}</span>`;
	}

	function fmtDuration(secStr) {
		if (!secStr) return "";
		let s = parseInt(secStr.replace("s", ""), 10);
		if (isNaN(s) || s === 0) return "";
		if (s > 86400) s = 86400;
		if (s < 60) return `${s}s`;
		if (s < 3600) return `${Math.round(s / 60)} min`;
		const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
		return m ? `${h}h ${m}m` : `${h}h`;
	}

	function fmtKm(m) {
		return m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${m} m`;
	}

	function parseLabel(label) {
		const parts = label.split("_");
		const direction = parts[parts.length - 1];
		const location = parts.slice(0, -1).join("_").split("_").slice(2).join(" ");
		const acc = parts[0];
		return { acc, location, direction, raw: label };
	}

	function seatsLoad(demands) {
		if (!demands) return 0;
		const raw = demands.seats?.amount ?? "0";
		return parseInt(raw, 10) || 0;
	}

	function buildRoute(route, shipments, vehicles) {
		const vidx = route.vehicleIndex ?? 0;
		const vehicle = vehicles[vidx] ?? {};
		const label = route.vehicleLabel ?? vehicle.label ?? `Vehicle ${vidx}`;
		const startLoc = vehicle.startLocation;
		const vehicleMeta = (ROUTE_DATA.vehicleMeta ?? {})[label] ?? {};

		let currentLoad = 0;
		const visits = route.visits ?? [];
		const trans = route.transitions ?? [];
		const stops = [];

		stops.push({
			type: "depot",
			time: route.vehicleStartTime,
			title: vehicleMeta.accommodation || vehicleMeta.location || "Depot / Garage",
			depotNote: "Vehicle start location - Employee pick-up starts here",
			subtitle: startLoc ? `${startLoc.latitude.toFixed(4)}, ${startLoc.longitude.toFixed(4)}` : "Start location",
			load: 0,
			transition: trans[0]
		});

		visits.forEach((v, i) => {
			const shipment = shipments[v.shipmentIndex] ?? {};
			const isRest = (shipment.label ?? "").endsWith("_REST");
			const isPickup = v.isPickup !== false;
			const delta = seatsLoad(v.loadDemands);
			currentLoad += delta;

			const parsed = parseLabel(shipment.label ?? "Unknown");
			const visitReq = isPickup ? (shipment.pickups?.[0] ?? {}) : (shipment.deliveries?.[0] ?? {});
			const coords = visitReq.arrivalLocation;

			stops.push({
				type: isPickup ? "pickup" : "dropoff",
				isRest: isRest,
				time: v.startTime,
				title: isRest ? `Rest at ${vehicleMeta.accommodation || vehicleMeta.location || "Depot"}` : (shipmentSiteLocations[parsed.raw] || parsed.location || shipment.label),
				subtitle: coords ? `${coords.latitude.toFixed(4)}, ${coords.longitude.toFixed(4)}` : "",
				direction: parsed.direction,
				acc: parsed.acc,
				raw: parsed.raw,
				load: currentLoad,
				delta: delta,
				transition: trans[i + 1],
				tripId: v.tripId || null,
				tripName: v.tripName || null,
				stopIndex: v.stopIndex || 0,
				transitMinutes: v.transitMinutes || 0,
				bufferMinutes: v.bufferMinutes || 0,
				// The label's direction reads MIXED once a card is merged, which says how
				// the card is scheduled and not whether its riders board here or leave
				// here. The server resolves that separately.
				ownDirection: shipmentOwnDirections[parsed.raw] || parsed.direction
			});
		});

		stops.push({
			type: "end",
			time: route.vehicleEndTime,
			title: `Return to ${vehicleMeta.accommodation || vehicleMeta.location || "Depot"}`,
			load: 0
		});

		return { label, stops, route, vehicle, tripLegs: route.tripLegs || {} };
	}

	// ── INIT ──
	const req = ROUTE_DATA.request;
	const res = ROUTE_DATA.response;
	const shipments = req.model.shipments ?? [];
	const vehicles = req.model.vehicles ?? [];
	const routes = res.routes ?? [];
	const skipped = res.skippedShipments ?? [];

	shipmentEmployees = ROUTE_DATA.shipmentEmployees ?? {};
	shipmentReturnEmployees = ROUTE_DATA.shipmentReturnEmployees ?? {};
	shipmentSiteLocations = ROUTE_DATA.shipmentSiteLocations ?? {};
	shipmentShiftNames = ROUTE_DATA.shipmentShiftNames ?? {};
	shipmentOwnDirections = ROUTE_DATA.shipmentOwnDirections ?? {};

	// Pre-populate checkerState from server manifest details
	if (shipmentEmployees) {
		Object.values(shipmentEmployees).forEach(emps => {
			(emps || []).forEach(emp => {
				if (emp && emp.row_id) {
					window.checkerState[emp.row_id] = {
						attendance: emp.attendance_status,
						qoa: emp.qoa_status,
						qoa_fail_reason: emp.qoa_reason,
						replacement: emp.replacement || null
					};
				}
			});
		});
	}
	if (shipmentReturnEmployees) {
		Object.values(shipmentReturnEmployees).forEach(emps => {
			(emps || []).forEach(emp => {
				if (emp && emp.row_id) {
					window.checkerState[emp.row_id] = {
						attendance: emp.attendance_status,
						qoa: emp.qoa_status,
						qoa_fail_reason: emp.qoa_reason,
						replacement: emp.replacement || null
					};
				}
			});
		});
	}

	const parsed = routes.map(r => buildRoute(r, shipments, vehicles));

	// Header date
	const now = new Date();
	$container.find("#mfst-run-date").text(
		now.toLocaleDateString("en-GB", { weekday: "long", day: "2-digit", month: "short", year: "numeric", timeZone: "Asia/Kuwait" })
	);
	if (data.plan_title) {
		$container.find("#mfst-plan-title").text(data.plan_title);
	}

	// ── TABS ──
	const tabBar = $container.find("#mfst-tab-bar")[0];
	const $main = $container.find("#mfst-main");

	function campName(acc) {
		const found = MFST_STATE.accommodations.find((a) => a.name === acc);
		return (found && found.accommodation) || acc;
	}

	// A trip belongs to the camp when anybody on it is picked up there.
	function tripHasCamp(trip, acc) {
		return trip.stops.some((stop) =>
			(shipmentEmployees[stop.raw] || []).some((e) => e && e.pickup_accommodation === acc)
		);
	}

	function campTrips(pr) {
		const trips = buildTrips(pr);
		const acc = MFST_STATE.accommodation;
		return acc ? trips.filter((trip) => tripHasCamp(trip, acc)) : trips;
	}

	// Camp names of the riders on these trips, for the all-accommodations rail.
	function campNames(trips) {
		if (MFST_STATE.accommodation) return "";
		const camps = new Set();
		trips.forEach((trip) => trip.stops.forEach((stop) => (shipmentEmployees[stop.raw] || []).forEach((e) => {
			if (e && e.pickup_accommodation) camps.add(campName(e.pickup_accommodation));
		})));
		return [...camps].join(", ");
	}

	function renderNoTrips() {
		$main.html(`<div class="mfst-empty-state">
			<span class="material-symbols-outlined mfst-empty-icon">no_transfer</span>
			<h2>${escHtml(__("No trips from {0} on {1}", [campName(MFST_STATE.accommodation), $container.find("#mfst-run-date").text()]))}</h2>
		</div>`);
	}

	function buildVehicleTabs() {
		const shown = parsed.filter((pr) => !MFST_STATE.accommodation || campTrips(pr).length);
		shown.forEach((pr) => {
			const meta = (ROUTE_DATA.vehicleMeta ?? {})[pr.label] ?? {};
			const vstr = vehicleString(meta);
			const tab = document.createElement("button");
			tab.className = "mfst-tab";
			tab.innerHTML = `
				<span class="mfst-tab-name">${pr.label}</span>
				${vstr ? `<span class="mfst-tab-plate">${escHtml(vstr)}</span>` : ""}
				<span class="mfst-tab-time">${fmtTime(pr.route.vehicleStartTime)} → ${fmtTime(pr.route.vehicleEndTime)}</span>
				<span class="mfst-tab-camp">${escHtml(campNames(campTrips(pr)))}</span>
			`;
			// The tabs carry what they can be searched on, so filtering never has to go
			// back to ROUTE_DATA and cannot disagree with what is rendered.
			const haystack = [pr.label, meta.license_plate, meta.model, meta.driver]
				.filter(Boolean).join(" ").toLowerCase();
			tab.dataset.search = haystack;
			tab.addEventListener("click", () => {
				$container.find(".mfst-tab").removeClass("active");
				$container.find(".mfst-skipped-tab").removeClass("active");
				$(tab).addClass("active");
				MFST_STATE.vehicle = pr.label;
				renderRoute(pr);
			});
			tabBar.appendChild(tab);
		});

		if (!MFST_STATE.accommodation && skipped.length > 0) {
			const sk = document.createElement("button");
			sk.className = "mfst-tab mfst-skipped-tab";
			sk.innerHTML = `<span class="mfst-tab-name" style="color:var(--mfst-red)"><span class="material-symbols-outlined" style="font-size:16px;vertical-align:middle">warning</span> Skipped</span><span class="mfst-tab-plate" style="background:var(--mfst-red);color:#fff;padding:2px 8px;border-radius:10px">${skipped.length}</span>`;
			sk.addEventListener("click", () => {
				$container.find(".mfst-tab").removeClass("active");
				$(sk).addClass("active");
				renderSkipped(skipped);
			});
			tabBar.appendChild(sk);
		}

		if (!shown.length) {
			activeView = null;
			if (MFST_STATE.accommodation) renderNoTrips();
			else if (!partial) renderNoRoutes();
			return;
		}
		const pick = shown.find((pr) => pr.label === MFST_STATE.vehicle) || shown[0];
		tabBar.children[shown.indexOf(pick)].classList.add("active");
		renderRoute(pick);
	}

	// ── TRIP TIME VIEW ──
	function slotVehicleLine(slot) {
		const names = slot.trips.map((t) => t.trip_name || t.trip_id).filter(Boolean).join(", ");
		const count = slot.vehicles === 1 ? __("1 vehicle") : __("{0} vehicles", [slot.vehicles]);
		return names ? `${count} · ${names}` : count;
	}

	function slotTrips(slot) {
		return slot.trips.map((st) => {
			const pr = parsed.find((p) => p.label === st.vehicle_no);
			return pr && buildTrips(pr).find((t) => (t.id || "") === st.trip_id);
		}).filter(Boolean);
	}

	function refreshSlots() {
		const camp = MFST_STATE.accommodation;
		return mfstFetchSlots(camp).then((slots) => {
			if (camp !== MFST_STATE.accommodation) return;
			MFST_STATE.slots = slots;
			if (MFST_STATE.view === "time") applyView();
		});
	}

	function buildSlotTabs() {
		const slots = MFST_STATE.slots;
		activeSlot = null;
		if (slots === null) {
			$main.html(`<div class="mfst-empty-state"><p>${escHtml(__("Loading departures…"))}</p></div>`);
			refreshSlots();
			return;
		}
		if (!slots.length) {
			renderNoTrips();
			return;
		}
		slots.forEach((slot) => {
			const tab = document.createElement("button");
			tab.className = "mfst-tab";
			tab.innerHTML = `
				<span class="mfst-tab-name">${escHtml(slot.trip_time)}</span>
				<span class="mfst-tab-plate">${escHtml(slotVehicleLine(slot))}</span>
				<span class="mfst-tab-camp">${escHtml(campNames(slotTrips(slot)))}</span>
			`;
			tab.addEventListener("click", () => {
				$container.find(".mfst-tab").removeClass("active");
				$(tab).addClass("active");
				selectSlot(slot);
			});
			tabBar.appendChild(tab);
		});
		const pick = slots.find((slot) => slot.trip_time === MFST_STATE.slot) || slots[0];
		tabBar.children[slots.indexOf(pick)].classList.add("active");
		selectSlot(pick);
	}

	function selectSlot(slot) {
		MFST_STATE.slot = slot.trip_time;
		activeSlot = slot;
		renderSlot(slot);
	}

	// The earliest report time at the selected camp, else the trip's own.
	function slotQoaTime(pr, trip) {
		const legs = (pr.tripLegs || {})[trip.id] || {};
		const camp = MFST_STATE.accommodations.find((a) => a.name === MFST_STATE.accommodation);
		const atCamp = (legs.camps_ordered || [])
			.filter((c) => camp && c.place === camp.transport_stop_location && c.qoa_time)
			.map((c) => c.qoa_time)
			.sort();
		return atCamp[0] || legs.qoa_time || null;
	}

	// Outward / Return / Mixed from the trip's shipment labels. A Mixed trip names the leg
	// of the riders boarding at the selected camp.
	function tripDirection(trip) {
		const labels = new Set(trip.stops.map((stop) => stop.direction));
		if (labels.has("MIXED")) {
			const camp = MFST_STATE.accommodation;
			const legs = new Set(trip.stops
				.filter((stop) => (shipmentEmployees[stop.raw] || []).some((e) => e && (!camp || e.pickup_accommodation === camp)))
				.map((stop) => shipmentOwnDirections[stop.raw] || stop.ownDirection));
			const leg = legs.size === 1 ? ([...legs][0] === "RETURN" ? __("Return") : __("Outward")) : "";
			return { cls: "mixed", text: leg ? __("Mixed trip · {0} leg", [leg]) : __("Mixed trip") };
		}
		return labels.has("OUTBOUND")
			? { cls: "outbound", text: __("Outward") }
			: { cls: "return", text: __("Return") };
	}

	function tripHeaderHtml(pr, trip, block) {
		const meta = (ROUTE_DATA.vehicleMeta ?? {})[pr.label] ?? {};
		const dir = tripDirection(trip);
		const facts = [vehicleString(meta), meta.type, meta.capacity ? __("{0} seats", [meta.capacity]) : ""]
			.filter(Boolean).map(escHtml);
		const driver = meta.driver && meta.driver !== "\u2014"
			? `<span class="material-symbols-outlined mfst-info-icon">person</span> ${escHtml(meta.driver)}`
				+ (meta.driver_mobile ? ` <span class="mfst-mono">${escHtml(window.mfstFind.dialNumber(meta.driver_mobile))}</span>` : "")
			: "";
		return `<div class="mfst-slot-trip-header">
			<div class="mfst-slot-trip-title">
				<span>${escHtml(trip.label)}</span>
				<span class="mfst-slot-vehicle">${escHtml(pr.label)}</span>
				<span class="mfst-direction-tag ${dir.cls}">${escHtml(dir.text)}</span>
			</div>
			<div class="mfst-slot-trip-meta">${facts.join(" · ")}</div>
			${driver ? `<div class="mfst-slot-trip-meta">${driver}</div>` : ""}
			<div class="mfst-slot-trip-meta">${escHtml(__("{0} stops", [block.stopCount]))} · ${fmtTime(block.startISO)} → ${fmtTime(block.endISO)}</div>
		</div>`;
	}

	function renderSlot(slot) {
		let html = "";
		const qoaTimes = [];
		slot.trips.forEach((st, i) => {
			const pr = parsed.find((p) => p.label === st.vehicle_no);
			const trip = pr && buildTrips(pr).find((t) => (t.id || "") === st.trip_id);
			if (!trip) {
				if (partial) html += `<div class="mfst-slot-pending">${escHtml(__("Loading {0}…", [st.trip_name || st.vehicle_no]))}</div>`;
				return;
			}
			const block = renderTripBlock(pr, trip, i);
			const qoa = slotQoaTime(pr, trip);
			if (qoa) qoaTimes.push(String(qoa));
			html += `<div class="mfst-slot-trip">${tripHeaderHtml(pr, trip, block)}${block.html}</div>`;
		});
		qoaTimes.sort();
		const counts = `${slot.vehicles === 1 ? __("1 vehicle") : __("{0} vehicles", [slot.vehicles])} · ${__("{0} boarding", [slot.boarding])}`;
		$main.html(`<div class="mfst-slot-header">
			<div class="mfst-slot-time">${escHtml(slot.trip_time)}</div>
			<div class="mfst-slot-label">${__("Departure")}</div>
			${qoaTimes.length ? `<div class="mfst-slot-qoa">${escHtml(__("QoA report time · {0}", [fmtClockValue(qoaTimes[0])]))}</div>` : ""}
			<div class="mfst-slot-count">${escHtml(counts)}</div>
		</div>${html}`);
	}

	function applyView() {
		$container.find(".mfst-view-btn").each(function () {
			const on = this.dataset.view === MFST_STATE.view;
			this.classList.toggle("active", on);
			this.setAttribute("aria-pressed", on ? "true" : "false");
		});
		$container.find("#mfst-vehicle-search-box").toggleClass("mfst-hidden", MFST_STATE.view === "time");
		tabBar.innerHTML = "";
		tabBar.scrollLeft = 0;
		if (MFST_STATE.view === "time") {
			buildSlotTabs();
		} else {
			buildVehicleTabs();
			applyVehicleSearch();
		}
		requestAnimationFrame(syncTabOverflow);
	}

	window.mfstDay.mount($container.find("#mfst-day"), {
		$schedule: $container.find(".mfst-tab-bar-wrapper, #mfst-main"),
		getCamp: () => MFST_STATE.accommodation,
	});

	const $accSelect = $container.find("#mfst-acc-select");
	$accSelect.append(`<option value="">${escHtml(__("All accommodations"))}</option>`);
	MFST_STATE.accommodations.forEach((a) => {
		$accSelect.append($("<option>").val(a.name).text(a.accommodation || a.name));
	});
	$accSelect.val(MFST_STATE.accommodation);

	$container.on("change", "#mfst-acc-select", function () {
		MFST_STATE.accommodation = this.value;
		MFST_STATE.slots = null;
		MFST_STATE.slot = null;
		MFST_STATE.vehicle = null;
		mfstWriteState();
		applyView();
		window.mfstDay.reset();
		window.mfstFind.render();
	});

	$container.on("click", ".mfst-view-btn", function () {
		if (this.dataset.view === MFST_STATE.view) return;
		MFST_STATE.view = this.dataset.view;
		mfstWriteState();
		applyView();
	});

	// ── Tab search, arrows and overflow indicators ──────────────

	const scroller = $container.find(".mfst-tab-bar-scroller")[0];
	const prevBtn = $container.find("#mfst-tab-prev")[0];
	const nextBtn = $container.find("#mfst-tab-next")[0];
	const overflowLabel = $container.find("#mfst-tab-overflow")[0];

	// AC4: how many tabs are off each edge, and whether an arrow can do anything.
	// Counted by geometry rather than by index, because a filter changes which tabs
	// exist and a fixed count would keep announcing the ones it hid.
	function syncTabOverflow() {
		// The tab strip sticks under the header, whose height depends on the controls.
		const header = $container.find(".mfst-header")[0];
		const wrapper = $container.find(".mfst-wrapper")[0];
		if (header && wrapper) wrapper.style.setProperty("--mfst-header-h", `${header.offsetHeight}px`);
		if (!tabBar || !scroller) return;
		const bar = tabBar.getBoundingClientRect();
		const visible = [...tabBar.querySelectorAll(".mfst-tab")].filter(t => !t.hidden);
		let left = 0, right = 0;
		visible.forEach(t => {
			const r = t.getBoundingClientRect();
			if (r.right <= bar.left + 1) left++;
			else if (r.left >= bar.right - 1) right++;
		});
		const atStart = tabBar.scrollLeft <= 1;
		const atEnd = tabBar.scrollLeft + tabBar.clientWidth >= tabBar.scrollWidth - 1;
		if (prevBtn) prevBtn.disabled = atStart;
		if (nextBtn) nextBtn.disabled = atEnd;
		scroller.classList.toggle("mfst-more-left", !atStart && left > 0);
		scroller.classList.toggle("mfst-more-right", !atEnd && right > 0);
		if (overflowLabel) {
			const parts = [];
			if (left) parts.push(`\u25c4 ${left} more`);
			if (right) parts.push(`${right} more \u25ba`);
			overflowLabel.textContent = parts.join("  |  ");
		}
	}

	// A page's worth at a time, so the dispatcher keeps their place instead of being
	// thrown to an edge.
	function scrollTabs(direction) {
		if (!tabBar) return;
		tabBar.scrollBy({ left: direction * Math.max(160, tabBar.clientWidth * 0.8),
						  behavior: "smooth" });
	}

	if (prevBtn) prevBtn.addEventListener("click", () => scrollTabs(-1));
	if (nextBtn) nextBtn.addEventListener("click", () => scrollTabs(1));
	if (tabBar) tabBar.addEventListener("scroll", syncTabOverflow, { passive: true });
	window.addEventListener("resize", syncTabOverflow);

	// AC2: hide what does not match, and leave everything that does clickable - the
	// dispatcher is searching in order to SELECT, so the filter must not disable the
	// thing they were looking for.
	const searchInput = $container.find("#mfst-vehicle-search")[0];
	const searchClear = $container.find("#mfst-vehicle-search-clear")[0];
	function applyVehicleSearch() {
		const q = (searchInput?.value || "").trim().toLowerCase();
		tabBar.querySelectorAll(".mfst-tab").forEach(tab => {
			// The Skipped tab carries no vehicle, so it is only shown unfiltered.
			const hay = tab.dataset.search
				?? (tab.classList.contains("mfst-skipped-tab") ? null : "");
			tab.hidden = q ? (hay === null || !hay.includes(q)) : false;
		});
		if (searchClear) searchClear.hidden = !q;
		tabBar.scrollLeft = 0;
		syncTabOverflow();
	}
	if (searchInput) searchInput.addEventListener("input", applyVehicleSearch);
	if (searchClear) searchClear.addEventListener("click", () => {
		if (searchInput) searchInput.value = "";
		applyVehicleSearch();
		searchInput?.focus();
	});

	// Measured once the tabs have been laid out.
	requestAnimationFrame(syncTabOverflow);

	// Wire up Print and Help buttons
	$container.on("click", "#mfst-btn-print", function() {
		window.print();
	});

	$container.on("click", "#mfst-btn-help", function() {
		$container.find("#mfst-helpPanel").toggleClass("active");
	});

	$container.on("click", "#mfst-btn-close-help", function() {
		$container.find("#mfst-helpPanel").removeClass("active");
		try { localStorage.setItem("mfst_help_seen", "1"); } catch(e) {}
	});

	// Show help panel automatically for first-time visitors
	try {
		if (!localStorage.getItem("mfst_help_seen")) {
			setTimeout(() => $container.find("#mfst-helpPanel").addClass("active"), 800);
		}
	} catch(e) {}

	function renderNoRoutes() {
		$container.find("#mfst-main").html(`
			<div class="mfst-empty-state">
				<span class="material-symbols-outlined" style="font-size:56px;color:var(--mfst-text-dim);margin-bottom:16px">no_transfer</span>
				<h2>No Routes Found</h2>
				<p>This plan doesn't have any active vehicle routes yet.<br>Ask the Dispatcher to assign vehicles and save the plan first.</p>
				<a href="/app/transportation-schedule" class="mfst-state-btn mfst-state-btn-primary" style="margin-top:8px;display:inline-flex;align-items:center;gap:8px;padding:12px 28px;border-radius:8px;font-size:14px;font-weight:600;text-decoration:none;background:#f97316;color:#fff">
					<span class="material-symbols-outlined" style="font-size:18px">arrow_back</span>
					Open Transportation Schedule
				</a>
			</div>
		`);
	}

	window.mfstFind.mount($container, { accommodation: () => MFST_STATE.accommodation, onData: rerender });
	applyView();
	// The whole day has loaded: trip_time is now synced, so read the slots again.
	if (!partial && MFST_STATE.view === "time") refreshSlots();

	// ── RENDER ROUTE ──
	function renderRoute(pr) {
		activeView = pr;
		const meta = (ROUTE_DATA.vehicleMeta ?? {})[pr.label] ?? {};
		const vstr = vehicleString(meta);
		const accommodation = meta.accommodation || meta.location || "Depot";
		const allTrips = campTrips(pr);

		// ─ Compute Total Time & Trip Time ─
		const m = pr.route.metrics ?? {};
		const totalTimeStr = m.totalDuration ? fmtDuration(m.totalDuration) : "—";
		const tripTimeStr = m.travelDuration ? fmtDuration(m.travelDuration) : "—";

		// ── What each run occupies, read once ───────────────────────
		// The breakdown popover, the jump pills and the timeline strip are three views
		// of the same fact, so they are measured once rather than three times - a run
		// that read 2h05m in the tooltip and drew a different width would be worse than
		// not drawing it. Time-of-day only, for the reason below: the DATE
		// half of these stamps is a lock lifespan, not the day the bus runs.
		const tripSpans = allTrips.map((trip, i) => {
			// A run is measured from when the bus LEAVES to when it is BACK - the same
			// definition the header's Trip Time uses, so the badge and the breakdown
			// under it cannot disagree.
			//
			// Both ends live on the trip's own legs and neither is a rendered stop: the
			// camp departure comes before the first card and the home arrival after the
			// last. Reading the stops alone cut S-202 off at 09:00 when the bus was not
			// home until 09:15, and the breakdown summed 15 minutes short of the badge.
			//
			// Taken as the two ENDS rather than as min/max over the clock, which is the
			// only way a run that crosses midnight reads as the hours it is: a run
			// leaving 22:40 and home at 00:30 holds clock values 22:40, 23:00 and 00:30,
			// whose min and max are 00:30 and 23:00 - 22h30m for a trip of 1h50m.
			const legs = (pr.tripLegs || {})[trip.id] || {};
			const stopTimes = trip.stops.map(st => secondsOfDay(st.time)).filter(v => v !== null);
			const start = secondsOfDay(legs.departure)
				?? (stopTimes.length ? stopTimes[0] : null);
			const end = secondsOfDay(legs.arrival)
				?? (stopTimes.length ? stopTimes[stopTimes.length - 1] : null);
			// The LENGTH is the server's, not this page's. The badge above is summed from
			// exactly these seconds, so re-deriving them here is what let the two
			// disagree - and they disagreed in two ways at once. The page reads the clock
			// in Asia/Kuwait where the server reads it in UTC, so a run from 22:40 to
			// 00:30 crossed midnight for one of them and not the other; and a run whose
			// last stop ENDS after the bus is recorded home (S-603 reaches 18:00 with an
			// arrival of 17:50) is longer than its two ends suggest, which only the rows
			// can tell you. start/end still come from the legs because the breakdown
			// prints them as clock times.
			let length = legs.span_seconds;
			if (length === null || length === undefined) {
				length = (start === null || end === null) ? 0 : end - start;
				if (length < 0) length += 24 * 3600;   // the run crossed midnight
			}
			return { index: i, id: trip.id, label: trip.label, start, end, length };
		}).filter(t => t.start !== null);

		const spanStart = tripSpans.length ? Math.min(...tripSpans.map(t => t.start)) : null;
		const spanEnd = tripSpans.length ? Math.max(...tripSpans.map(t => t.end)) : null;
		const shiftSpan = (spanStart === null) ? 0 : Math.max(1, spanEnd - spanStart);

		const clockOf = (sec) => {
			if (sec === null || sec === undefined) return "—";
			const s = ((sec % 86400) + 86400) % 86400;
			return `${String(Math.floor(s / 3600)).padStart(2, "0")}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}`;
		};
		const lengthOf = (sec) => fmtDuration(`${Math.max(0, sec)}s`) || "0 min";

		// AC2: the badge is a total, and a total nobody can take apart is a number to be
		// trusted rather than checked. Native title so it works on hover and on tap
		// without a popover library.
		const breakdown = tripSpans.map((t, i) =>
			`${t.label || `Trip ${i + 1}`}: ${clockOf(t.start)} → ${clockOf(t.end)} (${lengthOf(t.length)})`
		).join("\n");

		// AC3: one pill per run, pinned under the header.
		const jumpBar = tripSpans.length > 1 ? `
			<div class="mfst-jump-bar">
				${tripSpans.map((t, i) => `<button type="button" class="mfst-jump-pill"
					data-trip-index="${i}"
					title="${escHtml(clockOf(t.start))} → ${escHtml(clockOf(t.end))}">${escHtml(t.label || `Trip ${i + 1}`)}</button>`).join("")}
			</div>` : "";

		// AC4/AC5: the shift as one bar - solid where the bus is on a run, light where
		// it is standing. Positioned as percentages of the span so it needs no width to
		// be measured before it can be drawn.
		const pct = (sec) => shiftSpan ? ((sec - spanStart) / shiftSpan) * 100 : 0;
		const segments = [];
		tripSpans.forEach((t, i) => {
			const prev = i === 0 ? null : tripSpans[i - 1];
			if (prev && t.start > prev.end) {
				segments.push(`<span class="mfst-timeline-seg mfst-timeline-idle"
					style="left:${pct(prev.end)}%;width:${pct(t.start) - pct(prev.end)}%"
					title="Waiting Segment: Rest Time | ${escHtml(clockOf(prev.end))} → ${escHtml(clockOf(t.start))}"></span>`);
			}
			segments.push(`<span class="mfst-timeline-seg mfst-timeline-drive"
				style="left:${pct(t.start)}%;width:${Math.max(0.6, pct(t.end) - pct(t.start))}%"
				title="Driving Segment: ${escHtml(t.label || `Trip ${i + 1}`)} | ${escHtml(clockOf(t.start))} → ${escHtml(clockOf(t.end))}"></span>`);
		});
		const timeline = tripSpans.length ? `
			<div class="mfst-timeline" title="${escHtml(clockOf(spanStart))} → ${escHtml(clockOf(spanEnd))}">
				${segments.join("")}
			</div>` : "";

		// ─ Vehicle Info Card ─
		const infoParts = [];
		if (meta.driver && meta.driver !== "—") infoParts.push(`<span class="material-symbols-outlined mfst-info-icon">person</span> ${escHtml(meta.driver)}`);
		if (meta.make) infoParts.push(meta.make);
		if (meta.type) infoParts.push(meta.type);
		if (meta.seats) infoParts.push(`${meta.seats} seats`);

		let html = `
			<div class="mfst-vehicle-card">
				<div class="mfst-vehicle-card-top">
					<div class="mfst-vehicle-card-left">
						<div class="mfst-vehicle-name">
							<span class="material-symbols-outlined" style="font-size:28px;vertical-align:middle;margin-right:8px;color:var(--mfst-accent)">directions_bus</span>
							${pr.label}
						</div>
						${vstr ? `<div class="mfst-vehicle-plate">${escHtml(vstr)}</div>` : ""}
					</div>
					<div class="mfst-vehicle-card-right">
						<div class="mfst-vehicle-time-badge">
							<span class="material-symbols-outlined" style="font-size:18px;vertical-align:middle">schedule</span>
							${fmtTime(pr.route.vehicleStartTime)} → ${fmtTime(pr.route.vehicleEndTime)}
						</div>
						<div class="mfst-vehicle-trips">${allTrips.length} trip${allTrips.length !== 1 ? "s" : ""}</div>
						${isMixedRun(meta) ? `<div class="mfst-mixed-badge">MIXED &middot; ${mixedStopCount(pr)} stops &middot; ${mixedPassengerCount(pr, shipmentEmployees)} passengers</div>` : ""}
					</div>
				</div>
				<div class="mfst-vehicle-stats">
					<div class="mfst-stat-box">
						<div class="mfst-stat-val">${totalTimeStr}</div>
						<div class="mfst-stat-lbl">Total Time</div>
					</div>
					<div class="mfst-stat-box mfst-stat-trip-time" title="${escHtml(breakdown)}">
						<div class="mfst-stat-val">${tripTimeStr}</div>
						<div class="mfst-stat-lbl">Trip Time${tripSpans.length ? ' <span class="mfst-stat-hint">&#9432;</span>' : ""}</div>
					</div>
				</div>
				${timeline}
				${infoParts.length > 0 ? `<div class="mfst-vehicle-card-details">${infoParts.join(" · ")}</div>` : ""}
			</div>
			${jumpBar}
		`;

		// ─ Render Trips ─
		allTrips.forEach((trip, ti) => {
			const block = renderTripBlock(pr, trip, ti);
			if (!block.html) return;
			html += block.html;

			if (ti < allTrips.length - 1) {
				html += `<div style="height:12px"></div>`;
			}
		});

		$container.find("#mfst-main").html(html);
	}

	// One trip of a vehicle: its depart, stop and return cards. Shared by both views.
	function renderTripBlock(pr, trip, ti) {
		const meta = (ROUTE_DATA.vehicleMeta ?? {})[pr.label] ?? {};
		const accommodation = meta.accommodation || meta.location || "Depot";
		let html = "";
		const tripStops = trip.stops;
		if (!tripStops.length) return { html: "", stopCount: 0 };

		// A leg the planner timed by hand reports the minutes they entered; anything
		// else falls back to the clock gap between the two stops. Reading a merged
		// run off the clock alone showed the driver the old spacing, because the
		// blocks the merge did not move still sit where they were.
		// `stop` is the stop the bus is LEAVING, never the one it is arriving at. A
		// stop's minutes describe the leg that departs it - the Route Plan row starts
		// when the bus pulls away and ends when it reaches the next stop, which is
		// why the Trip Builder prints them on the same row as "Next Stop". Passing
		// the arrival stop printed the NEXT leg's minutes above every stop: S-101's
		// camp leg is 20 drive + 5 buffer and the manifest read "15 min drive, 2 min
		// buffer" - Alghanim's figures, one leg early.
		//
		// Camp legs spell the same two fields in snake_case, so both are accepted
		// rather than making every caller normalise one of them.
		function calcTransit(t1, t2, stop) {
			const zero = { travelDuration: "0s", waitDuration: "0s", travelDistanceMeters: 0 };

			// AC3: the clock gap, read as time of day and wrapped at midnight. Taking
			// the raw difference meant two stops whose timestamps carried different
			// lock dates reported a drive of roughly a day, which fmtDuration then
			// clamped to a flat "24h" - the overflow fallback the AC names.
			const from = secondsOfDay(t1), to = secondsOfDay(t2);
			let gap = (from === null || to === null) ? null : to - from;
			if (gap !== null && gap < 0) gap += 24 * 3600;   // the leg ran past midnight

			// A drop-off and the pick-up that follows it at the same place and minute
			// are ONE physical stop printed twice. Nothing is driven between them, so
			// the minutes belonging to the leg out of that stop must not be drawn in
			// the gap - they belong further down, against the stop the bus leaves for.
			if (gap === 0) return zero;

			const transit = (stop && (stop.transitMinutes ?? stop.transit_minutes)) || 0;
			const buffer = (stop && (stop.bufferMinutes ?? stop.buffer_minutes)) || 0;
			if (transit || buffer) {
				return {
					travelDuration: transit * 60 + "s",
					waitDuration: buffer * 60 + "s",
					travelDistanceMeters: 0
				};
			}
			// A leg with no minutes of its own is measured by the clock alone.
			if (gap === null || gap <= 0) return zero;
			return { travelDuration: gap + "s", waitDuration: "0s", travelDistanceMeters: 0 };
		}

		// Every assignment row emits both a pickup and a drop-off visit; exactly one of
		// them is the thing the driver does at that stop. Which one used to be decided
		// by enumerating OUTBOUND and RETURN, so a MIXED card matched neither and both
		// survived - every merged stop appeared twice, once as PICK UP and once as
		// DROP OFF.
		const actualSiteStops = [];
		tripStops.forEach(stop => {
			const own = stop.ownDirection || stop.direction;
			if (own === "OUTBOUND" && stop.type === "pickup") return;
			if (own === "RETURN" && stop.type === "dropoff") return;
			actualSiteStops.push(stop);

			if (own === "OUTBOUND" && stop.type === "dropoff" && stop.direction !== "MIXED") {
				const retEmps = shipmentReturnEmployees[stop.raw] || [];
				if (retEmps.length > 0) {
					actualSiteStops.push({
						...stop,
						type: "pickup",
						_isVirtualReturn: true,
						_virtualEmps: retEmps
					});
				}
			}
		});

		const siteStops = {};
		actualSiteStops.forEach(stop => {
			const site = shipmentSiteLocations[stop.raw] || stop.title || "Unknown";
			if (!siteStops[site]) siteStops[site] = { dropoffs: [], pickups: [] };
			if (stop.type === "dropoff") siteStops[site].dropoffs.push(stop);
			else if (stop.type === "pickup") siteStops[site].pickups.push(stop);
		});

		const siteOrder = Object.entries(siteStops)
			.map(([site, sdata]) => {
				const allS = [...sdata.dropoffs, ...sdata.pickups];
				const earliest = allS.reduce((mn, s) => Math.min(mn, new Date(s.time).getTime()), Infinity);
				return { site, data: sdata, earliest };
			})
			.sort((a, b) => a.earliest - b.earliest);

		const orderedStops = [];
		siteOrder.forEach(({ site, data: sdata }, siteIdx) => {
			const siteNum = siteIdx + 1;
			sdata.dropoffs.sort((a, b) => new Date(a.time) - new Date(b.time));
			sdata.pickups.sort((a, b) => new Date(a.time) - new Date(b.time));
			const maxLen = Math.max(sdata.dropoffs.length, sdata.pickups.length);
			for (let i = 0; i < maxLen; i++) {
				if (i < sdata.dropoffs.length) orderedStops.push({ stop: sdata.dropoffs[i], siteNum });
				if (i < sdata.pickups.length) orderedStops.push({ stop: sdata.pickups[i], siteNum });
			}
		});

		// A run leaves before its first stop and is not over until the bus is back,
		// and neither of those is a stop - so taking the earliest and latest stop
		// reported the run as ending at its last drop-off, standing at a site. The
		// plan records both; the stops are the fallback for a run saved without them.
		const legs = (pr.tripLegs || {})[trip.id] || {};
		const firstTime = tripStops.reduce((min, s) => { const t = new Date(s.time).getTime(); return t < min ? t : min; }, Infinity);
		const lastTime = tripStops.reduce((max, s) => { const t = new Date(s.time).getTime(); return t > max ? t : max; }, 0);
		const firstTimeISO = legs.departure
			? new Date(legs.departure).toISOString() : new Date(firstTime).toISOString();
		const lastTimeISO = legs.arrival
			? new Date(legs.arrival).toISOString() : new Date(lastTime).toISOString();
		// The camp this run comes back to, which is not always the depot the vehicle
		// is registered at.
		const homeCamp = legs.home || legs.camp || accommodation;

		const isMixed = isMixedRun(meta);
		const hasOutbound = tripStops.some(s => s.direction === "OUTBOUND");
		const hasReturn = tripStops.some(s => s.direction === "RETURN");
		const dirClass = isMixed ? "mixed" : (!hasOutbound && hasReturn ? "return" : "outbound");
		const dirIcon = isMixed ? "sync_alt" : (!hasOutbound && hasReturn ? "keyboard_return" : "arrow_forward");

		html += `
			<div class="mfst-trip-group ${dirClass}" data-trip-index="${ti}">
				<div class="mfst-trip-header">
					<span class="material-symbols-outlined mfst-trip-header-icon">${dirIcon}</span>
					<span class="mfst-trip-header-title">${escHtml(trip.label)}</span>
					<span class="mfst-trip-header-meta">${siteOrder.length} site${siteOrder.length !== 1 ? "s" : ""} · ${fmtTime(firstTimeISO)} → ${fmtTime(lastTimeISO)}</span>
				</div>
				<div class="mfst-trip-body">
		`;

		// Boarding grouped by pickup camp, and each camp's DROP-OFF stops nested
		// under it (MA2-11): the manifest reads camp-by-camp — a camp's DEPART
		// banner is followed by the drop-off stop(s) its passengers ride to,
		// then the next camp block. Camps run in strict stop-sequence order.
		// Keyed by the CAMP, not by stop_sequence. stop_sequence is the rider's stop
		// number in the whole run, not an ordinal for the camp they board at, so one
		// key could hold riders from two different camps: S-401's boarders group as
		// {1: [Mahboula], 5: [Mahboula, Mangaf]} by sequence and as
		// {Mahboula: 4, Mangaf: 6} by camp - and only the second is what a camp
		// banner is supposed to list. `seq` is kept as the EARLIEST sequence seen for
		// that camp, which is what puts the camps in the order the bus loads at them.
		const boardingByCamp = {};   // camp label -> { seq, label, employees, names }
		orderedStops.forEach(item => {
			if (item.stop.type !== "dropoff") return;
			(shipmentEmployees[item.stop.raw] ?? []).forEach(e => {
				const eName = (typeof e === "object" && e !== null) ? (e.name || "") : (e || "");
				if (!eName) return;
				const seq = (e && e.stop_sequence) ? e.stop_sequence : 1;
				const label = (e && e.pickup_camp_label) ? e.pickup_camp_label : accommodation;
				if (!boardingByCamp[label]) {
					boardingByCamp[label] = { seq: seq, label: label, employees: [], names: new Set() };
				}
				if (seq < boardingByCamp[label].seq) boardingByCamp[label].seq = seq;
				if (!boardingByCamp[label].names.has(eName)) {
					boardingByCamp[label].names.add(eName);
					boardingByCamp[label].employees.push(e);
				}
			});
		});

		// This RUN's pointer, not the vehicle's. A vehicle drives
		// several runs a day and they used to share one number, so triggering the
		// check on S-801 locked S-802 alongside it and completing one reopened the
		// other. The map is seeded from the old flat field server-side, so a check
		// already in progress keeps its place.
		const activeByTrip = meta.active_stop_by_trip || {};
		const activeStop = parseInt(activeByTrip[trip.id || ""], 10) || 0;
		const manifestName = meta.manifest || null;
		const tripLabel = tripStops.find(s => s.tripName)?.tripName || trip.id || "";

		if (isMixed) {
			// A merged run is one journey out and back, not a series of camp blocks:
			// it leaves one origin, calls at each stop in turn dropping and
			// collecting, and comes home. Third criterion, top to bottom:
			//   {Origin Depart} -> {stop} -> ... -> {Final Return}
			// The camp-by-camp walk below split that into an outbound pass and a
			// return pass and listed every stop twice.
			html += renderMixedItinerary({
				orderedStops, firstTimeISO, lastTimeISO, accommodation: homeCamp,
				qoaTime: legs.qoa_time,
				// The camp the run leaves from carries the minutes of the FIRST drive,
				// and nothing else knows them: the site stops each carry the leg out of
				// themselves, so without this the opening leg had to be guessed.
				originLeg: (legs.camps_ordered || [])[0] || null,
				// A merged run can still load at more than one camp, and each is a
				// stop the driver has to make.
				campGroups: Object.values(boardingByCamp).sort((a, b) => a.seq - b.seq),
				campLegs: legs.camps_ordered || [],
				activeStop, manifestName, vehicleLabel: pr.label, calcTransit,
				tripId: trip.id, tripLabel
			});
		} else {

		// The journey, top to bottom, in the order the bus drives it: it loads at
		// each camp in turn and only then starts calling at sites. Grouped by camp
		// instead, a run loading at two camps read as two separate blocks whose
		// times interleaved - Mahboula's 08:37 drop was printed above Farwaniya's
		// 08:15 departure - which is not a sequence any driver can follow.
		const campGroups = Object.values(boardingByCamp).sort((a, b) => a.seq - b.seq);
		const campLegs = legs.camps_ordered || [];

		let prevTime = firstTimeISO;
		let prevStop = null;
		// Where the run has got to, as a POSITION in its own camp list: the first camp
		// the bus has not passed. The pointer is stored as a stop_sequence numbered
		// across the vehicle, so ">= activeStop" steps over the other runs' stops that
		// sit in the gaps. Before anything is triggered it is the first camp.
		const activeIndex = activeStop
			? campGroups.findIndex((cg) => (cg.seq || 1) >= activeStop)
			: 0;
		campGroups.forEach((cg, index) => {
			// Matched by position: both lists are in the order the run needs them.
			const leg = campLegs[index] || {};
			const departAt = leg.departure
				? new Date(leg.departure).toISOString() : firstTimeISO;
			if (index > 0) html += renderTransit(calcTransit(prevTime, departAt, prevStop));
			html += renderDepartCard(departAt, cg, activeStop, manifestName, pr.label,
				false, leg.qoa_time || (index === 0 ? legs.qoa_time : null),
				trip.id, tripLabel, index, activeIndex);
			prevTime = departAt;
			prevStop = leg;
		});

		// Then every stop the bus calls at, once, in the order it reaches them.
		orderedStops
			.slice()
			.sort((a, b) => new Date(a.stop.time) - new Date(b.stop.time))
			.forEach(item => {
				html += renderTransit(calcTransit(prevTime, item.stop.time, prevStop));
				html += renderSiteStopCard({ ...item, runStartISO: firstTimeISO });
				prevTime = item.stop.time;
				prevStop = item.stop;
			});

		// Return employees
		const returningEmployees = [];
		const returningNames = new Set();
		orderedStops.forEach(item => {
			if (item.stop.type === "pickup") {
				const stopEmps = item.stop._isVirtualReturn ? item.stop._virtualEmps : (shipmentEmployees[item.stop.raw] ?? []);
				stopEmps.forEach(e => {
					const eName = (typeof e === "object" && e !== null) ? (e.name || "") : (e || "");
					if (eName && !returningNames.has(eName)) {
						returningNames.add(eName);
						returningEmployees.push(e);
					}
				});
			}
		});

		// Transit to return - timed by the last stop the bus called at.
		html += renderTransit(calcTransit(prevTime, lastTimeISO, prevStop));

		// RETURN card
		html += renderReturnCard(lastTimeISO, homeCamp, returningEmployees, firstTimeISO);

		}

		html += `</div></div>`;

		return {
			html,
			stopCount: (html.match(/class="mfst-stop-card /g) || []).length,
			startISO: firstTimeISO,
			endISO: lastTimeISO,
		};
	}

	function buildTrips(pr) {
		const tripMap = {};
		const soloStops = [];

		pr.stops.forEach(stop => {
			if (stop.type === "depot" || stop.type === "end") return;
			if (stop.tripId) {
				if (!tripMap[stop.tripId]) tripMap[stop.tripId] = [];
				tripMap[stop.tripId].push(stop);
			} else {
				soloStops.push(stop);
			}
		});

		const tripIds = Object.keys(tripMap);
		const allTrips = [];
		tripIds.forEach((tid, i) => {
			const tripStops = tripMap[tid];
			const name = tripStops.find(s => s.tripName)?.tripName || `Trip ${i + 1}`;
			allTrips.push({ id: tid, label: name, stops: tripStops });
		});
		if (soloStops.length > 0) {
			allTrips.push({ id: null, label: allTrips.length > 0 ? `Trip ${allTrips.length + 1} (Independent)` : "Trip 1", stops: soloStops });
		}
		if (allTrips.length === 0) {
			allTrips.push({ id: null, label: "Trip 1", stops: pr.stops.filter(s => s.type !== "depot" && s.type !== "end") });
		}
		return allTrips;
	}

	// Per-camp DEPART card (MA2-11). `camp` = { seq, label, employees }.
	// A merged run reads differently from an ordinary one: it leaves one origin, calls at
	// several stops dropping and collecting, and comes back. These three answer "is it one",
	// "how many stops does it make" and "how many people does it carry".
	function isMixedRun(meta) {
		return String((meta && meta.trip_direction) || "").toLowerCase() === "mixed";
	}

	// Every stop the run actually calls at. `pr.stops` carries the depot bookends, which
	// are not stops the driver works, and each card contributes one visit once the
	// pickup/drop-off pair is collapsed.
	function mixedItineraryStops(pr) {
		return (pr.stops || []).filter(s => s.type !== "depot" && s.type !== "end" && !s.isRest);
	}

	function mixedStopCount(pr) {
		const seen = new Set();
		mixedItineraryStops(pr).forEach(s => seen.add(`${s.raw}|${s.type}`));
		return seen.size;
	}

	function mixedPassengerCount(pr, employeesByShipment) {
		const seen = new Set();
		mixedItineraryStops(pr).forEach(stop => {
			((employeesByShipment || {})[stop.raw] || []).forEach(e => {
				const name = (typeof e === "object" && e !== null) ? (e.name || "") : (e || "");
				if (name) seen.add(name);
			});
		});
		return seen.size;
	}

	// ── A merged run's itinerary ──
	// One list, top to bottom, in the order the driver drives it:
	//   {Origin Depart (Boarding)} -> {stop} -> ... -> {Final Return}
	// Each stop is one card: an Outward card's riders are set down there, a Return card's
	// riders join there. Two stops due at the same moment put the drop-off first, because
	// the seats one load vacates are what the next load boards into. A stop the run comes
	// back to is a separate card further down the list, since it is a second visit.
	function renderMixedItinerary(o) {
		const stops = o.orderedStops
			.map(item => item.stop)
			.slice()
			.sort((a, b) => (new Date(a.time) - new Date(b.time))
				|| ((a.type === "dropoff" ? 0 : 1) - (b.type === "dropoff" ? 0 : 1)));

		const names = (stop) => {
			const emps = stop._isVirtualReturn ? stop._virtualEmps : (shipmentEmployees[stop.raw] ?? []);
			return emps.filter(e => (typeof e === "object" && e !== null) ? e.name : e);
		};

		// Who is on the bus when it leaves the origin: the riders it carries out to be
		// set down. Who comes home: the riders it collects along the way.
		const boarding = [], returning = [];
		const boardingSeen = new Set(), returningSeen = new Set();
		stops.forEach(stop => {
			const into = stop.type === "dropoff" ? boarding : returning;
			const seen = stop.type === "dropoff" ? boardingSeen : returningSeen;
			names(stop).forEach(e => {
				const name = (typeof e === "object" && e !== null) ? e.name : e;
				if (name && !seen.has(name)) { seen.add(name); into.push(e); }
			});
		});

		// A merged run is one journey, but it is not necessarily one pickup. S-401 leaves
		// Mahboula at 03:52 and Mangaf at 04:04 before it drops anybody, and rendering a
		// single origin card lost the second camp entirely: the sheet jumped 03:52 to
		// 04:46 under a 12-minute label on a 54-minute gap, and the driver was never told
		// to collect at Mangaf at all.
		//
		// isMixed stays true for every camp card. That is what keeps the attendance
		// trigger on the FIRST pickup only - renderDepartCard reads it to
		// decide, so a mid-route camp still cannot start a check.
		const campGroups = o.campGroups || [];
		const campLegs = o.campLegs || [];

		// The stop the bus is LEAVING carries the leg, so the gap above each card is
		// timed by the one before it - each camp in turn, then each stop, and the last
		// stop for the ride home.
		let html = "";
		let prevTime = o.firstTimeISO;
		let prevStop = null;

		if (campGroups.length) {
			// The first camp of this run the bus has not passed - see renderDepartCard.
			const activeIndex = o.activeStop
				? campGroups.findIndex((cg) => (cg.seq || 1) >= o.activeStop)
				: 0;
			campGroups.forEach((cg, index) => {
				// Matched by position: the groups are ordered by the earliest sequence
				// their riders carry, and camps_ordered by stop_index - both are the
				// order the run loads at them.
				const leg = campLegs[index] || {};
				const departAt = leg.departure
					? new Date(leg.departure).toISOString()
					: (index === 0 ? o.firstTimeISO : prevTime);
				if (index > 0) html += renderTransit(o.calcTransit(prevTime, departAt, prevStop));
				html += renderDepartCard(departAt, cg, o.activeStop, o.manifestName,
					o.vehicleLabel, true, leg.qoa_time || (index === 0 ? o.qoaTime : null),
					o.tripId, o.tripLabel, index, activeIndex);
				prevTime = departAt;
				prevStop = leg;
			});
		} else {
			// Nothing said which camp anybody boarded at: one origin card with the lot.
			html += renderDepartCard(
				o.firstTimeISO,
				{ seq: 1, label: o.accommodation, employees: boarding },
				o.activeStop, o.manifestName, o.vehicleLabel, true, o.qoaTime,
				o.tripId, o.tripLabel, 0, o.activeStop ? -1 : 0
			);
			prevStop = o.originLeg;
		}

		// The stops the driver calls at start after the camps, so a run loading at two of
		// them numbers its first drop-off 3 rather than 2.
		const firstSiteNum = Math.max(campGroups.length, 1) + 1;
		stops.forEach((stop, i) => {
			html += renderTransit(o.calcTransit(prevTime, stop.time, prevStop));
			html += renderSiteStopCard({ stop: stop, siteNum: i + firstSiteNum, runStartISO: o.firstTimeISO });
			prevTime = stop.time;
			prevStop = stop;
		});

		html += renderTransit(o.calcTransit(prevTime, o.lastTimeISO, prevStop));
		html += renderReturnCard(o.lastTimeISO, o.accommodation, returning, o.firstTimeISO);
		return html;
	}

	// Lock state is derived from the manifest's active_stop_sequence:
	//   seq <  active → Completed (read-only)   seq === active → Active (editable)
	//   seq === active+1 → next (can Trigger)    seq >  active+1 → Locked
	// A stored Time reads back as HH:MM:SS; the manifest shows clock times.
	function fmtClockValue(value) {
		return value ? String(value).slice(0, 5) : "";
	}

	// ── These timestamps carry a DATE that is not the run's day ──────
	// A Route Plan Assignment's start_time/end_time hold two different things: the TIME
	// is the daily trip window, the DATE is the multi-day vehicle lock's lifespan (TR-8).
	// Two stops of one run therefore routinely carry unrelated dates, and anything that
	// subtracts them whole gets its answer in days.
	//
	// That one fact is behind both of the defects below: "+11 DAY" badges on a run that
	// finished the same afternoon, and 24-hour drives between two stops twenty minutes
	// apart. Every reader takes the time of day and nothing else - in Asia/Kuwait, the
	// clock every time on this page is printed in (fmtTime), so a stop never disagrees
	// with the arithmetic done about it.
	function secondsOfDay(value) {
		if (!value) return null;
		const d = new Date(value);
		if (isNaN(d)) return null;
		const [h, m, sec] = d.toLocaleTimeString("en-GB", {
			hour: "2-digit", minute: "2-digit", second: "2-digit",
			hour12: false, timeZone: "Asia/Kuwait"
		}).split(":").map(Number);
		return h * 3600 + m * 60 + sec;
	}

	// AC2: a leg crosses midnight when it arrives at a clock time EARLIER than the run
	// left at - which is the only thing these timestamps can honestly report. Capped at
	// one day: a vehicle's shift cycle is a day's work, and "+27 DAY" was never anything
	// but arithmetic done on the lock lifespan.
	// (AC 1.6 still holds - a leg that really does cross 00:00 still says so.)
	function dayOffset(fromISO, toISO) {
		const from = secondsOfDay(fromISO), to = secondsOfDay(toISO);
		if (from === null || to === null) return 0;
		return to < from ? 1 : 0;
	}

	function rolloverBadge(offset) {
		return offset > 0 ? `<span class="mfst-stop-tag tag-stop">+${offset} Day</span>` : "";
	}

	function renderDepartCard(time, camp, activeStop, manifestName, vehicleLabel, isMixed,
							 qoaTime, tripId, tripLabel, campIndex, activeIndex) {
		const employees = camp.employees || [];
		const seq = camp.seq || 1;
		const isCompleted = activeStop && seq < activeStop;
		const isActive = activeStop && seq === activeStop;
		// On an ordinary run the check walks camp by camp, so each camp in turn can be
		// triggered. A merged run is one vehicle leaving one origin: the second criterion
		// puts the button in the very first DEPART card and nowhere else, so a driver
		// cannot start a check at a mid-route pickup they have not reached.
		//
		// Decided by the camp's POSITION in the run, not by its seq. `seq` is the rider's
		// stop number across the whole run, not an ordinal for the camp they board at, so
		// only a trip whose boarders happen to start at stop 1 ever matched `seq === 1`.
		// On VHL-L-0004 that was S-101 alone - S-102 through S-107 carry seqs 3, 5, 8, 9,
		// 3 and 13, and six of the seven runs had no way to start a check at all.
		//
		// seq is still what the trigger SENDS and what the lock state is read back
		// against, so the bookkeeping either side of this is untouched.
		// The next camp of THIS run the bus has not passed. `activeIndex` is that camp's
		// position, found by the caller from the run's own camp list - not activeStop + 1,
		// because stop_sequence is numbered across the VEHICLE: S-401 loads at stops 1 and
		// 5 with another run's stops in between.
		//
		// A merged run gets the same walk as an ordinary one. It was pinned to the first
		// camp and nowhere else, on the reading that a merged run leaves ONE origin - but
		// it can load at two, and then the second camp's passengers could never mark
		// attendance at all: the card stayed "Locked until triggered" for the rest of the
		// day. The original concern still holds either way, because a camp is only
		// offered once the one before it is COMPLETE.
		const position = (campIndex === null || campIndex === undefined) ? null : campIndex;
		const canTrigger = position !== null && position === activeIndex && !isActive;
		const status = isCompleted ? "completed" : (isActive ? "active" : "locked");

		let statusChip;
		if (isCompleted) {
			statusChip = `<span class="mfst-depart-status completed"><span class="material-symbols-outlined" style="font-size:14px;vertical-align:middle">check_circle</span> Completed</span>`;
		} else if (isActive) {
			statusChip = `<span class="mfst-depart-status active"><span class="material-symbols-outlined" style="font-size:14px;vertical-align:middle">fact_check</span> In Progress</span>`;
		} else {
			statusChip = `<span class="mfst-depart-status locked"><span class="material-symbols-outlined" style="font-size:14px;vertical-align:middle">lock</span> Locked</span>`;
		}

		let actionBtn = "";
		const safeVeh = (vehicleLabel || "").replace(/'/g, "\\'");
		const safeTrip = String(tripId || "").replace(/'/g, "\\'");
		// AC2: the button says WHICH run it acts on. With several runs on one vehicle
		// page, two identical "Trigger Attendance Check" buttons is an invitation to
		// check in the wrong one.
		const runSuffix = tripLabel ? ` — ${escHtml(tripLabel)}` : "";
		const lockSuffix = tripLabel ? ` (${escHtml(tripLabel)})` : "";
		// AC3: nobody boards here, so there is nobody to check. A return-only run
		// leaving its camp empty used to offer a check over an empty list, and running
		// it advanced the run's pointer past a stop that never had anything to verify.
		const nobodyBoards = employees.length === 0;
		if (manifestName && canTrigger && !nobodyBoards) {
			actionBtn = `<button class="mfst-depart-btn trigger" onclick="window._mfst_triggerStop('${manifestName}', ${seq}, '${safeVeh}', '${safeTrip}')">
				<span class="material-symbols-outlined" style="font-size:18px;vertical-align:middle">fact_check</span> Trigger Attendance Check${runSuffix}</button>`;
		} else if (manifestName && isActive) {
			// Locked only once every boarding row is checked in.
			const pendingChecks = uncheckedRowIds(employees).length;
			const lockState = pendingChecks
				? ` disabled title="${escHtml(__("Check in every employee before locking this stop"))}"` : "";
			const cardRows = escHtml(employees.map((e) => (e && e.row_id) || "").filter(Boolean).join(","));
			actionBtn = `<button class="mfst-depart-btn complete"${lockState} onclick="window._mfst_completeStop('${manifestName}', ${seq}, '${safeVeh}', '${safeTrip}', '${cardRows}')">
				<span class="material-symbols-outlined" style="font-size:18px;vertical-align:middle">lock</span> Complete &amp; Lock Stop ${seq}${lockSuffix}</button>`;
		}

		let empHtml = "";
		if (employees.length > 0) {
			const hint = isActive ? "Tap name to check in"
				: (isCompleted ? "Verified — locked" : "Locked until triggered");
			// AC1/AC2: a bulk action beside the tap hint, on an active stop only, and only
			// while somebody is still unchecked. A departure is not the moment to open
			// twenty modals one at a time.
			const bulkBtn = isActive ? bulkPresentBtnHtml(employees) : "";
			empHtml = `<div class="mfst-stop-emp-section">
				<div class="mfst-depart-emp-header">
					<div class="mfst-stop-emp-label" style="color:var(--mfst-green)">
						<span class="material-symbols-outlined" style="font-size:16px;vertical-align:middle">groups</span>
						EMPLOYEES BOARDING &middot; ${ridingCount(employees)}
					</div>
					<div class="mfst-depart-check-badge">
						<span class="material-symbols-outlined" style="font-size:14px;vertical-align:middle">fact_check</span>
						${hint}
					</div>
					${bulkBtn}
				</div>
				<div class="mfst-stop-employees">${employees.map(n => empChipHtml(n, null, isActive)).join("")}</div>
			</div>`;
		}

		return `
			<div class="mfst-stop-card depart ${status}">
				<div class="mfst-stop-card-header">
					<div class="mfst-stop-card-left">
						<span class="mfst-stop-tag tag-depart">
							<span class="material-symbols-outlined" style="font-size:14px;vertical-align:middle">play_arrow</span>
							DEPART
						</span>
						<span class="mfst-stop-tag tag-stop">STOP ${seq}</span>
					</div>
					<div class="mfst-stop-card-time">
						<span class="material-symbols-outlined" style="font-size:16px;vertical-align:middle">schedule</span>
						${fmtTime(time)}
					</div>
				</div>
				<div class="mfst-depart-camp-row">
					<div class="mfst-stop-card-title">${escHtml(camp.label)}</div>
					${statusChip}
				</div>
				${qoaTime ? `<div class="mfst-stop-card-shift">
					<span class="material-symbols-outlined" style="font-size:14px;vertical-align:middle">alarm</span>
					Driver QOA report time &middot; ${escHtml(fmtClockValue(qoaTime))}
				</div>` : ""}
				${actionBtn ? `<div class="mfst-depart-actions">${actionBtn}</div>` : ""}
				${empHtml}
			</div>
		`;
	}

	// One site stop card (DROP OFF / PICK UP). Extracted so drop-offs can be
	// rendered nested under their pickup camp's DEPART banner (MA2-11).
	function renderSiteStopCard(item) {
		const stop = item.stop;
		const siteNum = item.siteNum;
		const site = shipmentSiteLocations[stop.raw] || stop.title || "Unknown";
		const emps = stop._isVirtualReturn ? stop._virtualEmps : (shipmentEmployees[stop.raw] ?? []);
		const shift = shipmentShiftNames[stop.raw] || "";
		const isDropoff = stop.type === "dropoff";

		let empHtml = "";
		if (emps.length > 0) {
			const actionWord = isDropoff ? "DROPPING OFF EMPLOYEES" : "EMPLOYEES BOARDING";
			const actionColor = isDropoff ? "var(--mfst-accent)" : "var(--mfst-green)";
			const actionIcon = isDropoff ? "south" : "north";
			empHtml = `<div class="mfst-stop-emp-section">
				<div class="mfst-stop-emp-label" style="color:${actionColor}">
					<span class="material-symbols-outlined" style="font-size:16px;vertical-align:middle">${actionIcon}</span>
					${actionWord} &middot; ${ridingCount(emps)}
				</div>
				<div class="mfst-stop-employees">${emps.map(n => empChipHtml(n)).join("")}</div>
			</div>`;
		}

		return `
			<div class="mfst-stop-card ${isDropoff ? 'dropoff' : 'pickup'}">
				<div class="mfst-stop-card-header">
					<div class="mfst-stop-card-left">
						<span class="mfst-stop-tag ${isDropoff ? 'tag-dropoff' : 'tag-pickup'}">${isDropoff ? 'DROP OFF' : 'PICK UP'}</span>
						<span class="mfst-stop-tag tag-stop">STOP ${siteNum}</span>
					</div>
					<div class="mfst-stop-card-time">
						<span class="material-symbols-outlined" style="font-size:16px;vertical-align:middle">schedule</span>
						${fmtTime(stop.time)}
						${rolloverBadge(dayOffset(item.runStartISO, stop.time))}
					</div>
				</div>
				<div class="mfst-stop-card-title">${escHtml(site)}</div>
				${shift ? `<div class="mfst-stop-card-shift">${escHtml(shift)}</div>` : ""}
				${empHtml}
			</div>
		`;
	}

	function renderReturnCard(time, accommodation, employees, runStartISO) {
		let empHtml = "";
		if (employees.length > 0) {
			empHtml = `<div class="mfst-stop-emp-section">
				<div class="mfst-stop-emp-label" style="color:var(--mfst-text-muted)">
					<span class="material-symbols-outlined" style="font-size:16px;vertical-align:middle">directions_bus</span>
					Returning ${ridingCount(employees)} employee${ridingCount(employees) !== 1 ? "s" : ""}
				</div>
				<div class="mfst-stop-employees">${employees.map(n => empChipHtml(n)).join("")}</div>
			</div>`;
		}

		return `
			<div class="mfst-stop-card return-card">
				<div class="mfst-stop-card-header">
					<div class="mfst-stop-card-left">
						<span class="mfst-stop-tag tag-return">
							<span class="material-symbols-outlined" style="font-size:14px;vertical-align:middle">keyboard_return</span>
							RETURN
						</span>
					</div>
					<div class="mfst-stop-card-time">
						<span class="material-symbols-outlined" style="font-size:16px;vertical-align:middle">schedule</span>
						${fmtTime(time)}
						${rolloverBadge(dayOffset(runStartISO, time))}
					</div>
				</div>
				<div class="mfst-stop-card-title">Return to ${accommodation}</div>
				${empHtml}
			</div>
		`;
	}

	function renderTransit(t) {
		const d = fmtDuration(t.travelDuration);
		// The buffer the planner entered for this stop. Shown next to the drive because
		// the two together are the leg the driver is actually asked to run.
		const w = fmtDuration(t.waitDuration);
		if (!d && !w) return "";
		const label = [d ? `${d} drive` : "", w ? `${w} buffer` : ""].filter(Boolean).join(" &middot; ");
		return `
			<div class="mfst-transit">
				<div class="mfst-transit-line"></div>
				<span class="material-symbols-outlined mfst-transit-icon">arrow_downward</span>
				<span class="mfst-transit-label">${label}</span>
				<div class="mfst-transit-line"></div>
			</div>
		`;
	}

	function renderSkipped(skipped) {
		let html = `<div style="padding:20px 0"><div class="mfst-vehicle-card" style="border-color:var(--mfst-red);background:var(--mfst-red-dim)"><div class="mfst-vehicle-name" style="color:var(--mfst-red)"><span class="material-symbols-outlined" style="font-size:28px;vertical-align:middle;margin-right:8px">warning</span>Skipped Shipments (${skipped.length})</div></div>`;
		skipped.forEach(s => {
			const reasons = escHtml((s.reasons ?? []).map(r => r.code ?? r.exampleVehicleIndex ?? JSON.stringify(r)).join(", "));
			html += `
				<div class="mfst-stop-card" style="border-left-color:var(--mfst-red)">
					<div class="mfst-stop-card-title">${escHtml(s.label ?? "Unlabelled shipment")}</div>
					<div class="mfst-stop-card-shift">${reasons || "No reason provided"}</div>
				</div>
			`;
		});
		html += `</div>`;
		$container.find("#mfst-main").html(html);
	}

	// ── CHECK-IN MODAL LOGIC ──
	let currentCheckInEmpId = null;
	let currentCheckInEmpName = null;
	let tempAttendance = null;
	let tempQoa = null;
	let tempQoaFailReason = null;

	window._mfst_openCheckInModal = function(rowId, empName) {
		currentCheckInEmpId = rowId;
		currentCheckInEmpName = empName;

		const state = window.checkerState[rowId] || {};
		tempAttendance = state.attendance || null;
		tempQoa = state.qoa || null;
		tempQoaFailReason = state.qoa_fail_reason || null;

		// Pre-fill the reason dropdown with any previously saved value
		$container.find("#mfst-qoaFailReasonSelect").val(tempQoaFailReason || "");
		$container.find("#mfst-qoaReasonError").hide();

		$container.find("#mfst-checkinEmpName").text(empName);
		updateCheckInUI();
		$container.find("#mfst-checkinModal").addClass("active");
	};

	function closeCheckInModal() {
		// Reset transient state and close
		tempQoaFailReason = null;
		$container.find("#mfst-qoaFailReasonSelect").val("");
		$container.find("#mfst-qoaReasonError").hide();
		$container.find("#mfst-checkinModal").removeClass("active");
	}

	$container.on("click", "#mfst-btn-close-checkin", closeCheckInModal);

	$container.on("click", "#mfst-btn-present", function() {
		tempAttendance = "Present";
		updateCheckInUI();
	});
	$container.on("click", "#mfst-btn-absent", function() {
		tempAttendance = "Absent";
		tempQoa = null;
		updateCheckInUI();
	});
	$container.on("click", "#mfst-btn-pass", function() {
		if (tempAttendance === "Absent") return;
		tempQoa = "Pass";
		updateCheckInUI();
	});
	$container.on("click", "#mfst-btn-fail", function() {
		if (tempAttendance === "Absent") return;
		tempQoa = "Fail";
		updateCheckInUI();
	});

	// Live update of QOA failure reason
	$container.on("change", "#mfst-qoaFailReasonSelect", function() {
		tempQoaFailReason = $(this).val() || null;
		if (tempQoaFailReason) {
			$container.find("#mfst-qoaReasonError").hide();
		}
	});

	$container.on("click", "#mfst-btn-qoa-save", saveCheckIn);

	function updateCheckInUI() {
		$container.find("#mfst-btn-present").attr("class", "mfst-toggle-btn" + (tempAttendance === "Present" ? " active-present" : ""));
		$container.find("#mfst-btn-absent").attr("class", "mfst-toggle-btn" + (tempAttendance === "Absent" ? " active-absent" : ""));
		const qoaDisabled = (tempAttendance === "Absent");
		$container.find("#mfst-btn-pass").attr("class", "mfst-toggle-btn" + (tempQoa === "Pass" ? " active-pass" : ""));
		$container.find("#mfst-btn-fail").attr("class", "mfst-toggle-btn" + (tempQoa === "Fail" ? " active-fail" : ""));
		$container.find("#mfst-btn-pass").css("opacity", qoaDisabled ? "0.4" : "1");
		$container.find("#mfst-btn-fail").css("opacity", qoaDisabled ? "0.4" : "1");

		// Show/hide the QOA Failure Reason section
		const complete = tempAttendance === "Absent" || (tempAttendance === "Present" && !!tempQoa);
		$container.find("#mfst-btn-qoa-save").prop("disabled", !complete);
		const showReason = (tempAttendance === "Present" && tempQoa === "Fail");
		if (showReason) {
			$container.find("#mfst-qoaReasonSection").show();
		} else {
			$container.find("#mfst-qoaReasonSection").hide();
			$container.find("#mfst-qoaReasonError").hide();
			// Clear reason when hidden so stale value can't carry over
			if (!showReason) {
				tempQoaFailReason = null;
				$container.find("#mfst-qoaFailReasonSelect").val("");
			}
		}
	}

	// AC3: a vehicle running five trips is a long page, and the pills are
	// the index to it. Delegated from the container so the handler survives every
	// re-render rather than being rebound with the tabs.
	$container.on("click", ".mfst-jump-pill", function () {
		const idx = this.dataset.tripIndex;
		const target = $container.find(`.mfst-trip-group[data-trip-index="${idx}"]`)[0];
		if (!target) return;
		target.scrollIntoView({ behavior: "smooth", block: "start" });
		$container.find(".mfst-jump-pill").removeClass("active");
		$(this).addClass("active");
	});

	// ── One check-in write at a time ──
	// Every chip on the sheet writes through the SAME parent Transportation Manifest:
	// the API reads the whole manifest, stamps one row and saves it. Two of those
	// overlapping — a supervisor tapping Present then Pass, or working down a camp
	// faster than the manifest saves — meant the slower request had opened the
	// document before the quicker one committed, and it came back with "Document has
	// been modified after you have opened it". Queueing keeps the writes in the order
	// the supervisor made them and keeps only one manifest open at a time. Every job
	// is kept: two taps on two different chips are two different rows, so unlike the
	// schedule board nothing here may be coalesced away.
	let checkInBusy = false;
	const checkInQueue = [];

	function queueCheckIn(callOpts) {
		checkInQueue.push(callOpts);
		drainCheckInQueue();
	}

	function drainCheckInQueue() {
		if (checkInBusy || !checkInQueue.length) return;
		const opts = checkInQueue.shift();
		checkInBusy = true;
		frappe.call(Object.assign({}, opts, {
			// always() fires for success, failure and "no connection" alike, so the
			// queue never jams on a call that ends any other way than a clean
			// callback. Releasing the next job on the following tick lets this call's
			// own error handler run first — jQuery runs always() before the failure
			// handler.
			always: function (data) {
				checkInBusy = false;
				setTimeout(drainCheckInQueue, 0);
				if (opts.always) opts.always(data);
			}
		}));
	}

	function saveCheckIn() {
		const rowId = currentCheckInEmpId;
		const empName = currentCheckInEmpName;
		const att = tempAttendance;
		const qoa = tempQoa;

		if (att === "Present" && qoa === "Fail" && !tempQoaFailReason) {
			$container.find("#mfst-qoaReasonError").show();
			$container.find("#mfst-qoaReasonSection").css("animation", "none");
			requestAnimationFrame(() => {
				$container.find("#mfst-qoaReasonSection").css("animation", "mfst-shake 0.35s ease");
			});
			return;
		}

		queueCheckIn({
			method: "one_fm.one_fm.api.doc_methods.transportation_manifest.update_manifest_row_checkin",
			args: {
				row_name: rowId,
				attendance_status: att,
				qoa_status: qoa,
				qoa_reason: (att === "Present" && qoa === "Fail") ? tempQoaFailReason : null
			},
			callback: function(r) {
				if (r.message && r.message.status === "success") {
					const row_data = r.message.row;
					window.checkerState[rowId] = window.checkerState[rowId] || {};
					window.checkerState[rowId].attendance = row_data.attendance_status;
					window.checkerState[rowId].qoa = row_data.qoa_status;
					window.checkerState[rowId].qoa_fail_reason = row_data.qoa_reason;

					rerender();

					if (att === "Absent") {
						setTimeout(() => {
							closeCheckInModal();
							openRamboPrompt(rowId, empName, "absent");
						}, 150);
					} else if (att === "Present" && qoa === "Fail") {
						setTimeout(() => {
							closeCheckInModal();
							openRamboPrompt(rowId, empName, "qoa_fail");
						}, 150);
					} else if (att === "Present" && qoa === "Pass") {
						setTimeout(() => {
							closeCheckInModal();
						}, 150);
					}
				}
			},
			error: function() {
				// Revert UI to saved values on error/validation fail
				const state = window.checkerState[rowId] || {};
				tempAttendance = state.attendance || null;
				tempQoa = state.qoa || null;
				tempQoaFailReason = state.qoa_fail_reason || null;
				updateCheckInUI();
			}
		});
	}

	// ── RAMBO PROMPT MODAL LOGIC ──
	let ramboPromptEmpId = null;
	let ramboPromptEmpName = null;
	let ramboPromptReason = null;

	function openRamboPrompt(empId, empName, reason) {
		ramboPromptEmpId = empId;
		ramboPromptEmpName = empName;
		ramboPromptReason = reason;
		$container.find("#mfst-ramboPromptEmpName").text(empName);
		if (reason === "qoa_fail") {
			const failReason = (window.checkerState[empId] || {}).qoa_fail_reason || "";
			$container.find("#mfst-ramboPromptTitle").text(__("Quality of Appearance failed"));
			$container.find("#mfst-ramboPromptReason").text(
				__("failed the Quality of Appearance check ({0})", [__(failReason)])
			);
		} else {
			$container.find("#mfst-ramboPromptTitle").text(__("Employee absent"));
			$container.find("#mfst-ramboPromptReason").text(__("is marked as Absent."));
		}
		$container.find("#mfst-ramboPromptModal").addClass("active");
	}

	function closeRamboPrompt() {
		$container.find("#mfst-ramboPromptModal").removeClass("active");
	}

	$container.on("click", "#mfst-btn-rambo-yes", function() {
		closeRamboPrompt();
		openReplacementModal(ramboPromptEmpId, ramboPromptEmpName);
	});

	$container.on("click", "#mfst-btn-rambo-no", function() {
		closeRamboPrompt();
		// The seat stays unfilled; the row is flagged as needing a reliever.
		const rowId = ramboPromptEmpId;
		queueCheckIn({
			method: "one_fm.one_fm.api.doc_methods.transportation_manifest.update_manifest_row_checkin",
			args: { row_name: rowId, requires_reliever: 1 },
			callback: () => window.mfstFind.load(),
		});
		rerender();
	});

	$container.on("click", "#mfst-btn-close-rambo", closeRamboPrompt);

	// ── REPLACEMENT MODAL LOGIC ──
	let availableRelievers = [];

	let selectedRelieverId = null;
	let relieverFilter = "all";
	let relieverRambo = false;

	function relieverTiming(start, end) {
		return start && end ? `${start} → ${end}` : "—";
	}

	function relieverCardHtml(r) {
		const badge = r.is_ot
			? `<span class="mfst-reliever-badge mfst-reliever-badge-ot">⚡ ${__("OT Assigned")}</span>`
			: `<span class="mfst-reliever-badge mfst-reliever-badge-regular">⚪ ${__("Regular Shift")}</span>`;
		const overlapTag = r.overlap
			? `<span class="mfst-reliever-overlap-tag">⚠️ ${__("Shift Overlap")}</span>`
			: "";
		const lines = [[__("Allocated Shift (Master)"), r.master_shift || "—"]];
		if (r.has_roster) {
			lines.push([__("Today's Assigned Shift"), r.shift_name || "—"]);
			lines.push([__("Shift Timing"), relieverTiming(r.shift_start_time, r.shift_end_time)]);
			if (r.ot_shift) {
				lines.push([__("Overtime Shift"), `${r.ot_shift} (${relieverTiming(r.ot_start_time, r.ot_end_time)})`]);
			}
		} else {
			lines.push([__("Today's Assigned Shift"), __("Not rostered today")]);
		}
		const linesHtml = lines.map(([label, value]) =>
			`<div class="mfst-reliever-line"><span class="mfst-reliever-label">${escHtml(label)}</span><span class="mfst-reliever-label">:</span><span class="mfst-reliever-value">${escHtml(value)}</span></div>`
		).join("");
		const search = [r.employee_name, r.master_shift, r.shift_name, r.ot_shift].filter(Boolean).join(" ").toLowerCase();
		return `<button type="button" class="mfst-reliever-card" aria-pressed="false"
				data-reliever="${escHtml(r.name)}" data-search="${escHtml(search)}" data-ot="${r.is_ot ? 1 : 0}" data-rambo="${r.is_rambo_reliever ? 1 : 0}">
			<div class="mfst-reliever-head">
				<span class="mfst-reliever-name">${escHtml(r.employee_name || r.name)}</span>
				<span class="mfst-reliever-tags">${overlapTag}${badge}</span>
			</div>
			${linesHtml}
		</button>`;
	}

	function setRelieverListMessage(msg) {
		const list = $container.find("#mfst-relieverList")[0];
		list.innerHTML = `<div class="mfst-reliever-empty">${escHtml(msg)}</div>`;
	}

	function applyRelieverFilter() {
		const list = $container.find("#mfst-relieverList")[0];
		const q = ($container.find("#mfst-relieverSearch").val() || "").trim().toLowerCase();
		let shown = 0;
		list.querySelectorAll(".mfst-reliever-card").forEach(card => {
			const isOt = card.dataset.ot === "1";
			const match = (!q || card.dataset.search.includes(q))
				&& (relieverFilter === "all" || (relieverFilter === "ot") === isOt)
				&& (!relieverRambo || card.dataset.rambo === "1");
			card.hidden = !match;
			if (match) shown++;
			// A filtered-out pick cannot be confirmed unseen.
			else if (card.dataset.reliever === selectedRelieverId) selectReliever(null);
		});
		const empty = list.querySelector(".mfst-reliever-nomatch");
		if (empty) {
			empty.hidden = shown > 0 || !availableRelievers.length;
			empty.textContent = relieverRambo
				? __("No Rambo relievers at this camp for this shift")
				: __("No reliever matches the search or filter.");
		}
	}

	function selectReliever(relieverId) {
		selectedRelieverId = relieverId;
		const reliever = availableRelievers.find(r => r.name === relieverId);
		$container.find(".mfst-reliever-card").each(function() {
			const on = this.dataset.reliever === relieverId;
			this.classList.toggle("is-selected", on);
			this.setAttribute("aria-pressed", on ? "true" : "false");
		});
		const banner = $container.find("#mfst-relieverOverlapBanner")[0];
		banner.hidden = !(reliever && reliever.overlap);
		banner.textContent = reliever && reliever.overlap
			? `⚠️ ${__("Shift Overlap")}: ${reliever.overlap_note || ""} ${__("You can still assign this reliever.")}`
			: "";
		// Non-blocking: an overlapping reliever can still be confirmed.
		$container.find("#mfst-btn-confirm-replace").prop("disabled", !reliever);
	}

	function populateRelieverList(relievers) {
		if (!relievers.length) {
			setRelieverListMessage(__("No available relievers found for this time slot."));
			return;
		}
		const list = $container.find("#mfst-relieverList")[0];
		list.innerHTML = relievers.map(relieverCardHtml).join("")
			+ `<div class="mfst-reliever-empty mfst-reliever-nomatch" hidden>${escHtml(__("No reliever matches the search or filter."))}</div>`;
		applyRelieverFilter();
	}

	$container.on("click", ".mfst-reliever-card", function() {
		selectReliever(this.dataset.reliever);
	});

	$container.on("input", "#mfst-relieverSearch", applyRelieverFilter);

	// Roster-type chips (All / Regular / Overtime): one active at a time; re-clicking the
	// active Regular or Overtime chip returns to All.
	$container.on("click", ".mfst-reliever-filter-btn[data-filter]", function() {
		relieverFilter = this.dataset.filter === relieverFilter ? "all" : this.dataset.filter;
		$container.find(".mfst-reliever-filter-btn[data-filter]").each(function() {
			const on = this.dataset.filter === relieverFilter;
			this.classList.toggle("is-selected", on);
			this.setAttribute("aria-pressed", on ? "true" : "false");
		});
		applyRelieverFilter();
	});

	// Rambo chip: an independent toggle that combines with the roster chips and the search.
	function setRelieverRambo(on) {
		relieverRambo = on;
		$container.find(".mfst-reliever-filter-btn[data-rambo-toggle]").each(function() {
			this.classList.toggle("is-selected", on);
			this.setAttribute("aria-pressed", on ? "true" : "false");
		});
	}

	$container.on("click", ".mfst-reliever-filter-btn[data-rambo-toggle]", function() {
		setRelieverRambo(!relieverRambo);
		applyRelieverFilter();
	});

	function openReplacementModal(rowId, empName) {
		$container.find("#mfst-replaceOrigName").text(empName);
		availableRelievers = [];
		$container.find("#mfst-relieverSearch").val("");
		// Reset to All: a click on All is a no-op when it is already active, so set it directly.
		relieverFilter = "all";
		$container.find(".mfst-reliever-filter-btn[data-filter]").each(function() {
			const on = this.dataset.filter === "all";
			this.classList.toggle("is-selected", on);
			this.setAttribute("aria-pressed", on ? "true" : "false");
		});
		setRelieverRambo(false);
		// When the setting already restricts the list to Rambo, the chip is redundant.
		$container.find(".mfst-reliever-filter-btn[data-rambo-toggle]").prop("hidden", restrictRambo);
		selectReliever(null);
		setRelieverListMessage(__("Loading available relievers..."));
		$container.find("#mfst-btn-confirm-replace").prop("disabled", true).text(__("Confirm Replacement"));
		$container.find("#mfst-replacementModal").addClass("active");

		// The server takes the date, covered shift and trip window from the row.
		frappe.call({
			method: "one_fm.one_fm.page.transportation_schedule.transportation_schedule.get_available_rambo_relievers",
			args: { row_name: rowId },
			async: true,
			callback: function(r) {
				availableRelievers = r.message || [];
				populateRelieverList(availableRelievers);
			},
			error: function() {
				setRelieverListMessage(__("Error loading relievers."));
			}
		});
	}

	function closeReplacementModal() {
		$container.find("#mfst-replacementModal").removeClass("active");
		rerender();
	}

	$container.on("click", "#mfst-btn-close-replacement", closeReplacementModal);

	$container.on("click", "#mfst-btn-confirm-replace", function() {
		if (!selectedRelieverId) return;

		const reliever = availableRelievers.find(r => r.name === selectedRelieverId);
		if (!reliever) return;

		const rowId = currentCheckInEmpId;

		$container.find("#mfst-btn-confirm-replace").text("Processing...").prop("disabled", true);

		// 1. Immediately write to database row (update_manifest_row_checkin).
		// Through the same queue as the chip toggles: this writes the same parent
		// manifest, so it has to wait its turn rather than open a second copy.
		queueCheckIn({
			method: "one_fm.one_fm.api.doc_methods.transportation_manifest.update_manifest_row_checkin",
			args: {
				row_name: rowId,
				// Attendance is not sent: the row keeps the Absent or Present + Fail it was saved with.
				reliever_employee: reliever.name
			},
			callback: function(r) {
				if (r.message && r.message.status === "success") {
					// The Rambo Assignment map emails the shift supervisor.
					$container.find("#mfst-btn-confirm-replace").text("Confirm Replacement").prop("disabled", false);

					// Update local checkerState
					window.checkerState[rowId] = window.checkerState[rowId] || {};
					window.checkerState[rowId].replacement = {
						id: reliever.name,
						name: reliever.employee_name,
						mobile: reliever.mobile
					};

					showToast(__("Replacement processed."));
					closeReplacementModal();
				} else {
					$container.find("#mfst-btn-confirm-replace").text("Confirm Replacement").prop("disabled", false);
				}
			},
			error: function() {
				$container.find("#mfst-btn-confirm-replace").text("Confirm Replacement").prop("disabled", false);
			}
		});
	});
}


// ════════════════════════════════════════════════════════════════════════════
//  HTML SKELETON — Driver-Friendly Layout
// ════════════════════════════════════════════════════════════════════════════

function getManifestHTML() {
	return `
		<link rel="preconnect" href="https://fonts.googleapis.com">
		<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
		<link href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:opsz,wght,FILL,GRAD@20..48,100..700,0..1,-50..200" rel="stylesheet">

		<div class="mfst-wrapper">
			<!-- HEADER -->
			<div class="mfst-header">
				<div class="mfst-header-top">
					<div class="mfst-header-brand">
						<span class="material-symbols-outlined" style="font-size:24px">directions_bus</span>
						<span>Transportation Manifest</span>
					</div>
					<div class="mfst-header-actions">
						<button class="mfst-icon-btn" id="mfst-btn-help" title="Help">
							<span class="material-symbols-outlined">help_outline</span>
						</button>
						<button class="mfst-icon-btn" id="mfst-btn-print" title="Print">
							<span class="material-symbols-outlined">print</span>
						</button>
					</div>
				</div>
				<div class="mfst-header-info">
					<span class="material-symbols-outlined" style="font-size:16px;opacity:0.7">calendar_today</span>
					<span id="mfst-run-date">—</span>
					<span id="mfst-plan-title" style="opacity:0.7"></span>
				</div>
				<div class="mfst-controls">
					<select id="mfst-acc-select" class="mfst-acc-select" aria-label="${__("Accommodation")}"></select>
					<div class="mfst-view-toggle" role="group" aria-label="${__("View")}">
						<button type="button" class="mfst-view-btn active" data-view="vehicle" aria-pressed="true">${__("Vehicle view")}</button>
						<button type="button" class="mfst-view-btn" data-view="time" aria-pressed="false">${__("Trip time view")}</button>
					</div>
				</div>
			</div>

			<!-- HELP PANEL -->
			<div class="mfst-help-panel" id="mfst-helpPanel">
				<div class="mfst-help-inner">
					<div class="mfst-help-title">
						<span class="material-symbols-outlined" style="font-size:20px;color:#f97316">lightbulb</span>
						Quick Guide
						<button class="mfst-help-close" id="mfst-btn-close-help"><span class="material-symbols-outlined" style="font-size:18px">close</span></button>
					</div>
					<div class="mfst-help-steps">
						<div class="mfst-help-step">
							<span class="mfst-help-num">1</span>
							<span><strong>Select a vehicle</strong> from the tabs above to see its route.</span>
						</div>
						<div class="mfst-help-step">
							<span class="mfst-help-num">2</span>
							<span><strong>Tap an employee name</strong> at the DEPART card to mark attendance.</span>
						</div>
						<div class="mfst-help-step">
							<span class="mfst-help-num">3</span>
							<span><strong>Tap the phone icon</strong> next to any name to call them.</span>
						</div>
						<div class="mfst-help-step">
							<span class="mfst-help-num">4</span>
							<span><strong>Bookmark this page</strong> — the URL is permanent.</span>
						</div>
					</div>
				</div>
			</div>

			<div class="mfst-day" id="mfst-day"></div>

			<!-- VEHICLE TAB BAR -->
			<div class="mfst-tab-bar-wrapper">
				<!-- AC2: a fleet of twenty-five tabs is a scroll, not a list. Matching
				     on id, plate and driver because those are the three things a
				     supervisor is holding when they come looking. -->
				<div class="mfst-tab-search" id="mfst-vehicle-search-box">
					<span class="material-symbols-outlined mfst-tab-search-icon">search</span>
					<input type="text" id="mfst-vehicle-search" placeholder="Search vehicle, plate or driver...">
					<button type="button" id="mfst-vehicle-search-clear" class="mfst-tab-search-clear" hidden>&#x2715;</button>
					<span id="mfst-tab-overflow" class="mfst-tab-overflow"></span>
				</div>
				<div class="mfst-tab-bar-scroller">
					<!-- AC3: for a mouse, which has no sideways scroll. -->
					<button type="button" id="mfst-tab-prev" class="mfst-tab-nav mfst-tab-nav-prev"
							aria-label="Scroll vehicle tabs left">&#x25c4;</button>
					<div class="mfst-tab-bar" id="mfst-tab-bar"></div>
					<button type="button" id="mfst-tab-next" class="mfst-tab-nav mfst-tab-nav-next"
							aria-label="Scroll vehicle tabs right">&#x25ba;</button>
				</div>
			</div>

			<!-- MAIN CONTENT -->
			<main class="mfst-main" id="mfst-main"></main>

			<!-- CHECK-IN MODAL -->
			<div class="mfst-modal-overlay" id="mfst-checkinModal">
				<div class="mfst-modal-content">
					<div class="mfst-modal-header">
						<div>
							<div class="mfst-modal-subtitle">${__("Step 1 of 2 · Attendance")}</div>
							<span id="mfst-checkinEmpName">Employee Name</span>
						</div>
						<button class="mfst-modal-close" id="mfst-btn-close-checkin"><span class="material-symbols-outlined">close</span></button>
					</div>
					<div class="mfst-checker-section">
						<div class="mfst-checker-label">
							<span class="material-symbols-outlined" style="font-size:18px;vertical-align:middle;margin-right:4px">how_to_reg</span>
							${__("Step 1 of 2 · Attendance")}
						</div>
						<div class="mfst-toggle-group">
							<button class="mfst-toggle-btn" id="mfst-btn-present">
								<span class="material-symbols-outlined" style="font-size:20px;vertical-align:middle;margin-right:6px">check_circle</span>
								Present
							</button>
							<button class="mfst-toggle-btn" id="mfst-btn-absent">
								<span class="material-symbols-outlined" style="font-size:20px;vertical-align:middle;margin-right:6px">cancel</span>
								Absent
							</button>
						</div>
					</div>
					<div class="mfst-checker-section">
						<div class="mfst-checker-label">
							<span class="material-symbols-outlined" style="font-size:18px;vertical-align:middle;margin-right:4px">checkroom</span>
							${__("Step 2 of 2 · Quality of Appearance")}
						</div>
						<div class="mfst-toggle-group" style="margin-bottom:0;">
							<button class="mfst-toggle-btn" id="mfst-btn-pass">
								<span class="material-symbols-outlined" style="font-size:20px;vertical-align:middle;margin-right:6px">thumb_up</span>
								Pass
							</button>
							<button class="mfst-toggle-btn" id="mfst-btn-fail">
								<span class="material-symbols-outlined" style="font-size:20px;vertical-align:middle;margin-right:6px">thumb_down</span>
								Fail
							</button>
						</div>
					</div>

					<!-- QOA FAILURE REASON — Step 3, only visible when QOA = Fail -->
					<div class="mfst-checker-section mfst-qoa-reason-section" id="mfst-qoaReasonSection" style="display:none;">
						<div class="mfst-checker-label">
							<span class="material-symbols-outlined" style="font-size:18px;vertical-align:middle;margin-right:4px;color:#dc2626">report_problem</span>
							${__("Select the reason for failure")}
						</div>
						<select id="mfst-qoaFailReasonSelect" class="mfst-reliever-select mfst-qoa-reason-select">
							<option value="">-- Select Reason --</option>
							<option value="Grooming">Grooming</option>
							<option value="Uniform">Uniform</option>
						</select>
						<div class="mfst-qoa-reason-error" id="mfst-qoaReasonError" style="display:none;">
							<span class="material-symbols-outlined" style="font-size:15px;vertical-align:middle;margin-right:4px">error</span>
							Please select a QOA Failure Reason before continuing.
						</div>
					</div>
					<button class="mfst-qoa-save-btn" id="mfst-btn-qoa-save">
						<span class="material-symbols-outlined" style="font-size:18px">check_circle</span>
						Save &amp; Continue
					</button>
				</div>
			</div>

			<!-- RAMBO PROMPT MODAL -->
			<div class="mfst-modal-overlay" id="mfst-ramboPromptModal">
				<div class="mfst-modal-content">
					<div class="mfst-modal-header">
						<div>
							<div class="mfst-modal-subtitle">${__("Replacement Needed?")}</div>
							<span id="mfst-ramboPromptTitle">${__("Employee absent")}</span>
						</div>
						<button class="mfst-modal-close" id="mfst-btn-close-rambo"><span class="material-symbols-outlined">close</span></button>
					</div>
					<div style="margin-bottom:16px; font-size:15px; color:var(--mfst-text-muted); line-height:1.6">
						<strong id="mfst-ramboPromptEmpName" style="color:var(--mfst-text)"></strong>
						<span id="mfst-ramboPromptReason"></span>
					</div>
					<div style="font-size:16px; font-weight:600; color:var(--mfst-text); margin-bottom:20px;">
						<span class="material-symbols-outlined" style="font-size:22px;vertical-align:middle;margin-right:6px;color:var(--mfst-accent)">person_search</span>
						${__("Do you want to look for a reliever?")}
					</div>
					<div style="display:flex; gap:10px;">
						<button class="mfst-rambo-btn mfst-rambo-btn-no" id="mfst-btn-rambo-no">
							<span class="material-symbols-outlined" style="font-size:20px">close</span>
							${__("No, skip")}
						</button>
						<button class="mfst-rambo-btn mfst-rambo-btn-yes" id="mfst-btn-rambo-yes">
							<span class="material-symbols-outlined" style="font-size:20px">person_search</span>
							${__("Yes, find reliever")}
						</button>
					</div>
				</div>
			</div>

			<!-- REPLACEMENT MODAL -->
			<div class="mfst-modal-overlay" id="mfst-replacementModal">
				<div class="mfst-modal-content">
					<div class="mfst-modal-header">
						<div>
							<div class="mfst-modal-subtitle">${__("Reliever")}</div>
							<span>Assign Replacement</span>
						</div>
						<button class="mfst-modal-close" id="mfst-btn-close-replacement"><span class="material-symbols-outlined">close</span></button>
					</div>
					<div style="margin-bottom:16px; font-size:15px; color:var(--mfst-text-muted)">
						<span class="material-symbols-outlined" style="font-size:18px;vertical-align:middle;margin-right:4px;color:var(--mfst-red)">swap_horiz</span>
						Replacing: <strong id="mfst-replaceOrigName" style="color:var(--mfst-text)"></strong>
					</div>
					<div class="mfst-checker-label">
						<span class="material-symbols-outlined" style="font-size:18px;vertical-align:middle;margin-right:4px">group</span>
						Select Available Reliever
					</div>
					<div class="mfst-tab-search mfst-reliever-search">
						<span class="material-symbols-outlined mfst-tab-search-icon">search</span>
						<input type="text" id="mfst-relieverSearch" placeholder="${__("Search reliever name or shift")}">
					</div>
					<div class="mfst-reliever-filter" role="group" aria-label="${__("Filter relievers")}">
						<button type="button" class="mfst-reliever-filter-btn is-selected" data-filter="all" aria-pressed="true">${__("All")}</button>
						<button type="button" class="mfst-reliever-filter-btn" data-filter="regular" aria-pressed="false">${__("Regular")}</button>
						<button type="button" class="mfst-reliever-filter-btn" data-filter="ot" aria-pressed="false">${__("Overtime")}</button>
						<button type="button" class="mfst-reliever-filter-btn" data-rambo-toggle aria-pressed="false">${__("Rambo")}</button>
					</div>
					<div id="mfst-relieverOverlapBanner" class="mfst-reliever-banner" role="status" hidden></div>
					<div id="mfst-relieverList" class="mfst-reliever-list"></div>
					<button class="mfst-rambo-btn mfst-rambo-btn-yes" id="mfst-btn-confirm-replace" style="width:100%;margin-top:14px;justify-content:center">
						<span class="material-symbols-outlined" style="font-size:20px">check_circle</span>
						Confirm Replacement
					</button>
				</div>
			</div>
		</div>
	`;
}


// ════════════════════════════════════════════════════════════════════════════
//  CSS — Driver-Friendly, Mobile-First Design
// ════════════════════════════════════════════════════════════════════════════

function getManifestCSS() {
	return `
		@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

		.mfst-wrapper {
			--mfst-accent: #f97316;
			--mfst-accent-dim: rgba(249, 115, 22, 0.12);
			--mfst-green: #16a34a;
			--mfst-green-dim: rgba(22, 163, 74, 0.10);
			--mfst-red: #dc2626;
			--mfst-red-dim: rgba(220, 38, 38, 0.08);
			--mfst-amber: #d97706;
			--mfst-amber-dim: rgba(217, 119, 6, 0.12);
			--mfst-blue: #2563eb;
			--mfst-blue-dim: rgba(37, 99, 235, 0.08);
			--mfst-purple: #c2410c;
			--mfst-purple-dim: rgba(194, 65, 12, 0.06);
			/* WI-002074: the merge colour the story names, shared with the schedule lane. */
			--mfst-mixed: #819171;
			--mfst-mixed-dim: rgba(129, 145, 113, 0.10);
			--mfst-text: #111827;
			--mfst-text-muted: #6b7280;
			--mfst-text-dim: #9ca3af;
			--mfst-bg: #f3f4f6;
			--mfst-bg-card: #ffffff;
			--mfst-bg-raised: #f9fafb;
			--mfst-border: #e5e7eb;
			--mfst-font-body: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;

			background: var(--mfst-bg);
			color: var(--mfst-text);
			font-family: var(--mfst-font-body);
			font-size: 15px;
			min-height: 100vh;
			-webkit-font-smoothing: antialiased;
		}

		.mfst-wrapper .page-head { display: none; }

		/* ── HEADER ── */
		.mfst-header { background: linear-gradient(135deg, #ea580c 0%, #f97316 100%); color: #fff; padding: 14px 20px 12px; position: sticky; top: 0; z-index: 100; box-shadow: 0 2px 8px rgba(0,0,0,0.15); }
		.mfst-header-top { display: flex; align-items: center; justify-content: space-between; }
		.mfst-header-brand { display: flex; align-items: center; gap: 10px; font-size: 18px; font-weight: 700; letter-spacing: -0.01em; }
		.mfst-header-actions { display: flex; gap: 6px; }
		.mfst-icon-btn { background: rgba(255,255,255,0.15); border: none; border-radius: 10px; padding: 8px; cursor: pointer; color: #fff; display: flex; align-items: center; justify-content: center; transition: background 0.15s; }
		.mfst-icon-btn:hover { background: rgba(255,255,255,0.25); }
		.mfst-icon-btn .material-symbols-outlined { font-size: 22px; }
		.mfst-header-info { display: flex; align-items: center; gap: 8px; margin-top: 6px; font-size: 13px; opacity: 0.9; font-weight: 500; }

		/* ── HELP PANEL ── */
		.mfst-help-panel { max-height: 0; overflow: hidden; transition: max-height 0.3s ease-out; background: #fffbeb; border-bottom: 2px solid #fbbf24; }
		.mfst-help-panel.active { max-height: 350px; }
		.mfst-help-inner { padding: 16px 20px; }
		.mfst-help-title { font-size: 15px; font-weight: 700; color: #92400e; margin-bottom: 12px; display: flex; align-items: center; gap: 8px; }
		.mfst-help-close { background: none; border: none; cursor: pointer; color: #92400e; margin-left: auto; padding: 4px; border-radius: 6px; display: flex; }
		.mfst-help-close:hover { background: rgba(146, 64, 14, 0.1); }
		.mfst-help-steps { display: flex; flex-direction: column; gap: 8px; }
		.mfst-help-step { display: flex; align-items: flex-start; gap: 10px; font-size: 14px; color: #78350f; line-height: 1.5; }
		.mfst-help-num { flex-shrink: 0; width: 26px; height: 26px; border-radius: 50%; background: #f97316; color: #fff; font-size: 13px; font-weight: 700; display: flex; align-items: center; justify-content: center; }

		/* ── VEHICLE TAB BAR ── */
		.mfst-tab-bar-wrapper { background: var(--mfst-bg-card); border-bottom: 1px solid var(--mfst-border); position: sticky; top: var(--mfst-header-h, 62px); z-index: 99; }
		.mfst-tab-bar { display: flex; overflow-x: auto; -webkit-overflow-scrolling: touch; scrollbar-width: none; padding: 0 8px; gap: 4px; scroll-behavior: smooth; flex: 1; }
		.mfst-tab-bar::-webkit-scrollbar { display: none; }

		/* ── Vehicle tab navigation ───────────────────────────── */
		.mfst-tab-search {
			display: flex; align-items: center; gap: 6px;
			padding: 6px 12px 0 12px;
		}
		.mfst-tab-search input {
			flex: 1 1 auto; min-width: 0; max-width: 320px;
			padding: 5px 10px; font-size: 13px;
			border: 1px solid var(--mfst-border); border-radius: 8px;
			background: transparent; color: inherit; outline: none;
		}
		.mfst-tab-search-icon { font-size: 18px; opacity: 0.5; }
		.mfst-tab-search-clear {
			border: 0; background: transparent; cursor: pointer; font-size: 12px;
			opacity: 0.6; padding: 2px 4px;
		}
		.mfst-tab-search-clear:hover { opacity: 1; }
		/* AC4: how much is off each edge, in words rather than a guess. */
		.mfst-tab-overflow { margin-left: auto; font-size: 11px; opacity: 0.65; white-space: nowrap; }

		.mfst-tab-bar-scroller { position: relative; display: flex; align-items: stretch; }
		.mfst-tab-nav {
			flex: 0 0 auto; border: 0; background: var(--mfst-bg-card); cursor: pointer;
			padding: 0 8px; font-size: 12px; color: inherit; opacity: 0.75; z-index: 2;
		}
		.mfst-tab-nav:hover:not(:disabled) { opacity: 1; }
		/* AC4: disabled at the ends, rather than clicking into nothing. */
		.mfst-tab-nav:disabled { opacity: 0.2; cursor: default; }
		/* AC4: the fade says there is more without taking a row to say it. It must not
		   eat clicks on the tab underneath. */
		.mfst-tab-bar-scroller::before,
		.mfst-tab-bar-scroller::after {
			content: ""; position: absolute; top: 0; bottom: 0; width: 26px;
			pointer-events: none; z-index: 1; opacity: 0;
			transition: opacity 0.15s;
		}
		.mfst-tab-bar-scroller::before {
			left: 24px;
			background: linear-gradient(to right, var(--mfst-bg-card), transparent);
		}
		.mfst-tab-bar-scroller::after {
			right: 24px;
			background: linear-gradient(to left, var(--mfst-bg-card), transparent);
		}
		.mfst-tab-bar-scroller.mfst-more-left::before { opacity: 1; }
		.mfst-tab-bar-scroller.mfst-more-right::after { opacity: 1; }
		.mfst-tab { display: flex; flex-direction: column; align-items: flex-start; padding: 12px 16px; border: none; background: none; cursor: pointer; border-bottom: 3px solid transparent; min-width: 140px; flex-shrink: 0; transition: all 0.15s; text-align: left; }
		.mfst-tab:hover { background: var(--mfst-bg); }
		.mfst-tab.active { border-bottom-color: var(--mfst-accent); background: var(--mfst-accent-dim); }
		.mfst-tab-name { font-family: var(--mfst-font-body); font-size: 14px; font-weight: 700; color: var(--mfst-text); white-space: nowrap; }
		.mfst-tab.active .mfst-tab-name { color: var(--mfst-accent); }
		.mfst-tab-plate { font-size: 11px; font-weight: 600; color: var(--mfst-text-muted); margin-top: 1px; }
		.mfst-tab-time { font-size: 11px; color: var(--mfst-text-dim); margin-top: 2px; white-space: nowrap; }

		/* ── MAIN ── */
		.mfst-main { padding: 16px 16px 80px; max-width: 800px; margin: 0 auto; }

		/* ── VEHICLE INFO CARD ── */
		.mfst-vehicle-card { background: var(--mfst-bg-card); border: 1px solid var(--mfst-border); border-radius: 16px; padding: 18px 20px; margin-bottom: 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); }
		.mfst-vehicle-card-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
		.mfst-vehicle-name { font-size: 22px; font-weight: 800; color: var(--mfst-text); display: flex; align-items: center; letter-spacing: -0.02em; }
		.mfst-vehicle-plate { font-size: 14px; font-weight: 700; color: var(--mfst-accent); background: var(--mfst-accent-dim); padding: 4px 12px; border-radius: 8px; margin-top: 6px; display: inline-block; letter-spacing: 0.05em; }
		.mfst-vehicle-card-right { text-align: right; }
		.mfst-vehicle-time-badge { font-size: 15px; font-weight: 700; color: var(--mfst-text); display: flex; align-items: center; gap: 6px; }
		.mfst-vehicle-trips { font-size: 13px; color: var(--mfst-text-muted); margin-top: 4px; }
		.mfst-vehicle-stats { display: flex; gap: 16px; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--mfst-border); }
		.mfst-stat-box { text-align: center; min-width: 80px; }
		.mfst-stat-val { font-size: 18px; font-weight: 700; color: var(--mfst-text); }
		.mfst-stat-lbl { font-size: 11px; font-weight: 600; color: var(--mfst-text-muted); text-transform: uppercase; letter-spacing: 0.05em; margin-top: 2px; }
		.mfst-vehicle-card-details { margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--mfst-border); font-size: 14px; color: var(--mfst-text-muted); display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
		.mfst-info-icon { font-size: 16px; vertical-align: middle; }

		/* ── TRIP GROUP ── */
		.mfst-trip-group { border: 2px solid var(--mfst-blue); border-radius: 16px; margin-bottom: 16px; overflow: hidden; background: var(--mfst-bg-card); }
		.mfst-trip-group.return { border-color: var(--mfst-purple); }
		.mfst-trip-group.mixed { border-color: var(--mfst-mixed); }
		/* ── Trip breakdown, jump pills and the shift timeline ──── */
		.mfst-stat-trip-time { cursor: help; }
		.mfst-stat-hint { opacity: 0.55; font-size: 11px; }
		/* AC3: pinned under the vehicle header, so the index stays reachable while the
		   dispatcher is deep in a trip. */
		.mfst-jump-bar {
			position: sticky; top: 132px; z-index: 90;
			display: flex; flex-wrap: wrap; gap: 6px;
			padding: 8px 20px; background: var(--mfst-bg-card);
			border-bottom: 1px solid var(--mfst-border);
		}
		.mfst-jump-pill {
			border: 1px solid var(--mfst-border); background: transparent; color: inherit;
			border-radius: 999px; padding: 4px 12px; font-size: 12px; cursor: pointer;
		}
		.mfst-jump-pill:hover { border-color: var(--mfst-blue); color: var(--mfst-blue); }
		.mfst-jump-pill.active { background: var(--mfst-blue); border-color: var(--mfst-blue); color: #fff; }
		/* AC4: the whole shift as one bar. Light ground is the waiting; the solid
		   segments are the runs. Percentages, so it needs no measured width to draw. */
		.mfst-timeline {
			position: relative; height: 8px; margin: 10px 0 2px;
			border-radius: 4px; background: var(--mfst-border); overflow: hidden;
		}
		.mfst-timeline-seg { position: absolute; top: 0; bottom: 0; border-radius: 4px; }
		.mfst-timeline-drive { background: var(--mfst-blue); }
		/* Idle is drawn explicitly as well as being the ground, so AC5 has something to
		   hover for a Waiting Segment. */
		.mfst-timeline-idle { background: var(--mfst-border); opacity: 0.85; }

		.mfst-trip-header { display: flex; align-items: center; gap: 10px; padding: 14px 20px; background: var(--mfst-blue-dim); border-bottom: 1px solid rgba(37,99,235,0.1); flex-wrap: wrap; }
		.mfst-trip-group.return .mfst-trip-header { background: var(--mfst-purple-dim); border-bottom-color: rgba(194,65,12,0.1); }
		.mfst-trip-group.mixed .mfst-trip-header { background: var(--mfst-mixed-dim); border-bottom-color: rgba(129,145,113,0.15); }
		.mfst-trip-header-icon { font-size: 20px; color: var(--mfst-blue); }
		.mfst-trip-group.mixed .mfst-trip-header-icon { color: var(--mfst-mixed); }
		.mfst-trip-group.return .mfst-trip-header-icon { color: var(--mfst-purple); }
		.mfst-trip-header-title { font-size: 16px; font-weight: 700; color: var(--mfst-blue); }
		.mfst-trip-group.mixed .mfst-trip-header-title { color: var(--mfst-mixed); }
		.mfst-trip-group.return .mfst-trip-header-title { color: var(--mfst-purple); }
		.mfst-trip-header-meta { font-size: 12px; color: var(--mfst-text-dim); margin-left: auto; }
		.mfst-trip-body { padding: 12px 16px 16px; }

		/* ── STOP CARDS ── */
		.mfst-stop-card { background: var(--mfst-bg-card); border: 1px solid var(--mfst-border); border-left: 4px solid var(--mfst-border); border-radius: 12px; padding: 16px 18px; margin-bottom: 8px; transition: box-shadow 0.15s; }
		.mfst-stop-card:hover { box-shadow: 0 2px 8px rgba(0,0,0,0.06); }
		.mfst-stop-card.pickup { border-left-color: var(--mfst-green); }
		.mfst-stop-card.dropoff { border-left-color: var(--mfst-accent); }
		.mfst-stop-card.depart { border-left-color: var(--mfst-green); background: linear-gradient(135deg, rgba(22,163,74,0.04) 0%, var(--mfst-bg-card) 100%); }
		.mfst-stop-card.return-card { border-left-color: var(--mfst-text-dim); background: var(--mfst-bg-raised); }

		.mfst-stop-card-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; gap: 8px; flex-wrap: wrap; }
		.mfst-stop-card-left { display: flex; gap: 6px; flex-wrap: wrap; }
		.mfst-stop-card-time { font-size: 16px; font-weight: 700; color: var(--mfst-text); display: flex; align-items: center; gap: 4px; white-space: nowrap; }
		.mfst-stop-card-title { font-size: 18px; font-weight: 700; color: var(--mfst-text); line-height: 1.3; }
		.mfst-stop-card-shift { font-size: 13px; color: var(--mfst-text-muted); margin-top: 2px; }

		/* Stop tags */
		.mfst-stop-tag { font-size: 11px; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; padding: 4px 10px; border-radius: 6px; display: inline-flex; align-items: center; gap: 4px; }
		.tag-pickup { background: var(--mfst-green-dim); color: var(--mfst-green); }
		.tag-dropoff { background: var(--mfst-accent-dim); color: var(--mfst-accent); }
		.tag-depart { background: var(--mfst-green-dim); color: var(--mfst-green); }
		.tag-return { background: var(--mfst-bg); color: var(--mfst-text-dim); }
		.tag-stop { background: var(--mfst-bg); color: var(--mfst-text-dim); }

		/* Employee section in stop cards */
		.mfst-stop-emp-section { margin-top: 12px; }
		.mfst-stop-emp-label { font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; margin-bottom: 8px; display: flex; align-items: center; gap: 6px; }
		.mfst-depart-emp-header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 8px; }
		.mfst-mixed-badge { font-size: 12px; font-weight: 700; letter-spacing: .04em; color: #fff; background: #819171; padding: 3px 10px; border-radius: 6px; margin-top: 6px; display: inline-block; }
		.mfst-depart-check-badge { font-size: 12px; font-weight: 600; color: var(--mfst-accent); background: var(--mfst-accent-dim); border: 1px solid rgba(249,115,22,0.2); padding: 4px 10px; border-radius: 6px; display: flex; align-items: center; gap: 4px; }

		/* ── Per-camp DEPART attendance-check lock (MA2-11) ── */
		.mfst-depart-camp-row { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; }
		.mfst-depart-status { font-size: 12px; font-weight: 700; padding: 4px 10px; border-radius: 999px; display: inline-flex; align-items: center; gap: 4px; }
		.mfst-depart-status.locked { color: var(--mfst-text-muted); background: rgba(148,163,184,0.15); }
		.mfst-depart-status.active { color: var(--mfst-accent); background: var(--mfst-accent-dim); }
		.mfst-depart-status.completed { color: var(--mfst-green); background: var(--mfst-green-dim); }
		.mfst-depart-actions { margin: 12px 0 4px; }
		.mfst-depart-btn { width: 100%; display: flex; align-items: center; justify-content: center; gap: 8px; padding: 13px 18px; border: none; border-radius: 12px; font-family: var(--mfst-font-body); font-size: 15px; font-weight: 700; cursor: pointer; transition: all 0.15s; min-height: 48px; }
		.mfst-depart-btn.trigger { background: var(--mfst-accent); color: #fff; }
		.mfst-depart-btn.trigger:active { transform: scale(0.98); }
		.mfst-depart-btn.complete { background: var(--mfst-green); color: #fff; }
		.mfst-depart-btn.complete:active { transform: scale(0.98); }
		/* The bulk check-in sits IN the employee header beside the tap hint,
		   so it is not full width like the two stop-level buttons above it. */
		.mfst-depart-btn.mfst-bulk-present { width: auto; padding: 4px 12px; min-height: 32px; font-size: 12px; gap: 4px; background: var(--mfst-green); color: #fff; }
		.mfst-depart-btn.mfst-bulk-present:active { transform: scale(0.98); }
		.mfst-depart-btn.mfst-bulk-present:disabled { opacity: 0.6; cursor: default; }
		.mfst-stop-card.depart.completed { border-left-color: var(--mfst-green); opacity: 0.85; }
		.mfst-stop-card.depart.locked { border-left-color: var(--mfst-border); background: var(--mfst-bg-card); }
		.mfst-stop-card.depart.locked .mfst-stop-employees { opacity: 0.6; }

		/* ── EMPLOYEE CHIPS — Large & Tappable ── */
		.mfst-stop-employees { display: flex; flex-wrap: wrap; gap: 6px; }
		.mfst-emp-chip { font-family: var(--mfst-font-body); font-size: 14px; font-weight: 500; color: var(--mfst-text); background: var(--mfst-bg-raised); border: 1px solid var(--mfst-border); border-radius: 10px; padding: 10px 14px; min-height: 44px; display: inline-flex; align-items: center; gap: 8px; transition: all 0.15s; box-sizing: border-box; }
		.mfst-chip-name { flex: 1; }
		.mfst-chip-status-icon { font-size: 16px; }
		.mfst-emp-call-btn { color: var(--mfst-green); cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; transition: color 0.15s; padding: 2px; border-radius: 6px; }
		.mfst-emp-call-btn .material-symbols-outlined { font-size: 18px; }
		.mfst-emp-call-btn:hover { color: #15803d; background: var(--mfst-green-dim); }
		.mfst-emp-call-disabled { color: var(--mfst-text-dim) !important; opacity: 0.35; cursor: default; }
		.mfst-emp-chip.mfst-interactive { cursor: pointer; }
		.mfst-emp-chip.mfst-interactive:hover { border-color: var(--mfst-accent); background: var(--mfst-accent-dim); }
		.mfst-emp-chip.mfst-interactive:active { transform: scale(0.97); }
		.mfst-emp-chip.mfst-state-success { background: var(--mfst-green-dim); border-color: var(--mfst-green); }
		.mfst-emp-chip.mfst-state-success .mfst-chip-status-icon { color: var(--mfst-green); }
		.mfst-emp-chip.mfst-state-warning { background: rgba(245,158,11,0.10); border-color: #f59e0b; }
		.mfst-emp-chip.mfst-state-warning .mfst-chip-status-icon { color: #d97706; }
		.mfst-emp-chip.mfst-state-error { background: var(--mfst-red-dim); border-color: var(--mfst-red); text-decoration: line-through; }
		.mfst-emp-chip.mfst-state-error .mfst-chip-status-icon { color: var(--mfst-red); }
		.mfst-emp-chip.mfst-state-replacement { background: var(--mfst-blue-dim); border-color: var(--mfst-blue); }
		.mfst-emp-chip.mfst-state-replacement .mfst-chip-status-icon { color: var(--mfst-blue); }
		.mfst-chip-names { display: flex; flex-direction: column; flex: 1; gap: 2px; line-height: 1.3; }
		.mfst-chip-original { font-size: 12px; color: var(--mfst-text-dim); text-decoration: line-through; opacity: 0.7; }
		.mfst-chip-reliever { font-size: 13px; font-weight: 600; color: var(--mfst-blue); display: flex; align-items: center; gap: 4px; }
		.mfst-emp-chip.mfst-state-covering { border-left-width: 4px; border-left-style: solid; }
		.mfst-chip-covering { font-size: 11px; font-weight: 500; color: var(--mfst-text-dim); line-height: 1.3; }
		.mfst-emp-chip.mfst-state-off-duty { background: var(--mfst-bg-raised); color: var(--mfst-text-muted); border-style: dashed; }
		.mfst-chip-off-duty { font-size: 11px; font-weight: 600; color: #fff; background: var(--mfst-text-muted); border-radius: 6px; padding: 2px 8px; white-space: nowrap; text-transform: uppercase; letter-spacing: 0.03em; }

		/* ── TRANSIT ── */
		.mfst-transit { display: flex; align-items: center; gap: 8px; padding: 6px 0; color: var(--mfst-text-dim); }
		.mfst-transit-line { flex: 1; height: 1px; background: var(--mfst-border); }
		.mfst-transit-icon { font-size: 16px; }
		.mfst-transit-label { font-size: 16px; font-weight: 700; white-space: nowrap; background: rgba(245,158,11,0.10); border: 1px solid rgba(245,158,11,0.25); padding: 3px 12px; border-radius: 100px; color: var(--mfst-text); }

		/* ── MODALS ── */
		.mfst-modal-overlay { position: fixed; top: 0; left: 0; right: 0; bottom: 0; background: rgba(0,0,0,0.5); display: flex; align-items: center; justify-content: center; z-index: 1000; opacity: 0; pointer-events: none; transition: opacity 0.2s; }
		.mfst-modal-overlay.active { opacity: 1; pointer-events: auto; }
		.mfst-modal-content { background: var(--mfst-bg-card); border-radius: 20px; width: 95%; max-width: 420px; padding: 24px; box-shadow: 0 25px 50px rgba(0,0,0,0.25); transform: scale(0.95); transition: transform 0.2s; }
		.mfst-modal-overlay.active .mfst-modal-content { transform: scale(1); }
		.mfst-modal-header { font-size: 20px; font-weight: 700; margin-bottom: 20px; color: var(--mfst-text); display: flex; justify-content: space-between; align-items: flex-start; }
		.mfst-modal-close { background: var(--mfst-bg); border: none; cursor: pointer; color: var(--mfst-text-muted); border-radius: 10px; padding: 8px; display: flex; }
		.mfst-modal-close:hover { background: var(--mfst-border); }
		.mfst-modal-subtitle { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; color: var(--mfst-accent); margin-bottom: 4px; }
		.mfst-checker-section { margin-bottom: 8px; }
		.mfst-checker-label { font-size: 14px; font-weight: 600; color: var(--mfst-text-muted); margin-bottom: 10px; display: flex; align-items: center; }
		.mfst-toggle-group { display: flex; gap: 10px; margin-bottom: 20px; }
		.mfst-toggle-btn { flex: 1; padding: 16px; border: 2px solid var(--mfst-border); border-radius: 14px; background: transparent; color: var(--mfst-text); font-family: var(--mfst-font-body); font-size: 16px; font-weight: 600; cursor: pointer; transition: all 0.2s; display: flex; align-items: center; justify-content: center; min-height: 54px; }
		.mfst-toggle-btn:hover { background: var(--mfst-bg); }
		.mfst-toggle-btn:active { transform: scale(0.97); }
		.mfst-toggle-btn.active-present, .mfst-toggle-btn.active-pass { background: var(--mfst-green); border-color: var(--mfst-green); color: #fff; }
		.mfst-toggle-btn.active-absent, .mfst-toggle-btn.active-fail { background: var(--mfst-red); border-color: var(--mfst-red); color: #fff; }

		/* ── QOA FAILURE REASON ── */
		.mfst-qoa-reason-section { border-top: 1px solid var(--mfst-border); padding-top: 16px; margin-top: 4px; }
		.mfst-qoa-reason-select { border-color: #dc2626 !important; }
		.mfst-qoa-reason-select:focus { border-color: #dc2626 !important; box-shadow: 0 0 0 3px rgba(220,38,38,0.15) !important; }
		.mfst-qoa-reason-error { margin-top: 8px; font-size: 13px; font-weight: 600; color: #dc2626; display: flex; align-items: center; background: rgba(220,38,38,0.07); border: 1px solid rgba(220,38,38,0.25); border-radius: 8px; padding: 8px 12px; }
		.mfst-qoa-save-btn { margin-top: 14px; width: 100%; display: flex; align-items: center; justify-content: center; gap: 8px; padding: 15px 20px; border: none; border-radius: 14px; background: var(--mfst-accent); color: #fff; font-family: var(--mfst-font-body); font-size: 16px; font-weight: 600; cursor: pointer; transition: all 0.2s; min-height: 52px; }
		.mfst-qoa-save-btn:hover { background: #ea580c; }
		.mfst-qoa-save-btn:active { transform: scale(0.97); }
		@keyframes mfst-shake { 0%,100% { transform: translateX(0); } 20%,60% { transform: translateX(-5px); } 40%,80% { transform: translateX(5px); } }

		/* ── RAMBO BUTTONS ── */
		.mfst-rambo-btn { flex: 1; display: inline-flex; align-items: center; justify-content: center; padding: 14px 20px; border-radius: 14px; font-family: var(--mfst-font-body); font-size: 16px; font-weight: 600; cursor: pointer; border: none; transition: all 0.2s; gap: 8px; min-height: 52px; }
		.mfst-rambo-btn-no { background: var(--mfst-bg); color: var(--mfst-text-muted); }
		.mfst-rambo-btn-no:hover { background: var(--mfst-border); }
		.mfst-rambo-btn-yes { background: var(--mfst-accent); color: #fff; }
		.mfst-rambo-btn-yes:hover { background: #ea580c; }
		.mfst-rambo-btn-yes:active { transform: scale(0.97); }
		.mfst-rambo-btn-yes:disabled { opacity: 0.5; cursor: not-allowed; }
		.mfst-reliever-select { width: 100%; padding: 14px 16px; border: 2px solid var(--mfst-border); border-radius: 12px; font-family: var(--mfst-font-body); font-size: 15px; color: var(--mfst-text); background: var(--mfst-bg-card); cursor: pointer; }
		.mfst-reliever-select:focus { outline: none; border-color: var(--mfst-accent); box-shadow: 0 0 0 3px var(--mfst-accent-dim); }

		/* ── RELIEVER CARDS ── */
		.mfst-reliever-search { padding: 0 0 8px 0; }
		.mfst-reliever-search input { max-width: none; min-height: 44px; font-size: 15px; }
		.mfst-reliever-filter { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
		.mfst-reliever-filter-btn[hidden] { display: none; }
		.mfst-reliever-filter-btn { flex: 1 1 auto; min-width: 0; min-height: 44px; border: 1px solid var(--mfst-border); border-radius: 10px; background: var(--mfst-bg-card); color: var(--mfst-text); font-family: var(--mfst-font-body); font-size: 14px; font-weight: 600; cursor: pointer; }
		.mfst-reliever-filter-btn.is-selected { border-color: var(--mfst-accent); background: var(--mfst-accent-dim); color: var(--mfst-accent); }
		@media (max-width: 767px) { .mfst-reliever-filter-btn { flex: 1 1 calc(50% - 6px); } }
		.mfst-reliever-banner { margin-bottom: 8px; padding: 10px 12px; border: 1px solid var(--mfst-amber); border-radius: 10px; background: var(--mfst-amber-dim); color: var(--mfst-text); font-size: 13px; line-height: 1.4; }
		.mfst-reliever-banner[hidden] { display: none; }
		.mfst-reliever-list { display: flex; flex-direction: column; gap: 8px; max-height: 50vh; overflow-y: auto; }
		.mfst-reliever-card { display: block; flex: 0 0 auto; width: 100%; min-height: 44px; padding: 12px; text-align: left; border: 2px solid var(--mfst-border); border-radius: 12px; background: var(--mfst-bg-card); color: var(--mfst-text); font-family: var(--mfst-font-body); cursor: pointer; }
		.mfst-reliever-card[hidden] { display: none; }
		.mfst-reliever-card.is-selected { border-color: var(--mfst-accent); box-shadow: 0 0 0 3px var(--mfst-accent-dim); }
		.mfst-reliever-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; padding-bottom: 6px; margin-bottom: 6px; border-bottom: 1px solid var(--mfst-border); }
		.mfst-reliever-name { min-width: 0; font-size: 15px; font-weight: 700; text-transform: uppercase; overflow-wrap: anywhere; }
		.mfst-reliever-tags { display: flex; flex-direction: column; align-items: flex-end; flex-shrink: 0; gap: 4px; }
		.mfst-reliever-badge, .mfst-reliever-overlap-tag { padding: 2px 8px; border-radius: 10px; font-size: 12px; font-weight: 600; white-space: nowrap; }
		.mfst-reliever-badge-ot { background: var(--mfst-amber); color: #fff; }
		.mfst-reliever-badge-regular { background: var(--mfst-bg); color: var(--mfst-text-muted); }
		.mfst-reliever-overlap-tag { background: var(--mfst-amber-dim); color: var(--mfst-amber); border: 1px solid var(--mfst-amber); }
		.mfst-reliever-line { display: grid; grid-template-columns: 9.5em auto 1fr; column-gap: 6px; font-size: 13px; line-height: 1.6; }
		.mfst-reliever-value { min-width: 0; overflow-wrap: anywhere; font-weight: 600; }
		.mfst-reliever-label { color: var(--mfst-text-muted); }
		.mfst-reliever-empty { padding: 16px; text-align: center; font-size: 14px; color: var(--mfst-text-muted); }
		.mfst-reliever-empty[hidden] { display: none; }

		/* ── EMPTY STATE ── */
		.mfst-empty-state { text-align: center; padding: 60px 20px; color: var(--mfst-text-muted); }
		.mfst-empty-state h2 { font-size: 22px; font-weight: 700; margin-bottom: 8px; color: var(--mfst-text); }
		.mfst-empty-state p { font-size: 15px; line-height: 1.6; }
		.mfst-empty-icon { font-size: 56px; color: var(--mfst-text-dim); margin-bottom: 16px; }
		.mfst-hidden { display: none !important; }

		/* ── CAMP FILTER, VIEW TOGGLE, COUNTERS ── */
		.mfst-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 10px; }
		.mfst-acc-select { min-height: 44px; border-radius: 10px; border: none; padding: 0 12px; font-family: var(--mfst-font-body); font-size: 14px; font-weight: 600; color: var(--mfst-text); background: #fff; max-width: 100%; }
		.mfst-view-toggle { display: inline-flex; background: rgba(255,255,255,0.18); border-radius: 10px; padding: 3px; gap: 3px; }
		.mfst-view-btn { min-height: 44px; padding: 0 14px; border: none; border-radius: 8px; background: transparent; color: #fff; font-family: var(--mfst-font-body); font-size: 14px; font-weight: 600; cursor: pointer; }
		.mfst-view-btn.active { background: #fff; color: var(--mfst-accent); }
		.mfst-day { padding: 12px 16px; min-width: 0; }
		.mfst-day-tabs { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
		.mfst-day-tab { border: 1px solid var(--mfst-border); background: var(--mfst-bg-card); border-radius: 999px; padding: 6px 14px; font-weight: 600; }
		.mfst-day-tab[aria-selected="true"] { background: #f97316; border-color: #f97316; color: #fff; }
		.mfst-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px; margin-bottom: 12px; }
		.mfst-tile { background: var(--mfst-bg-card); border: 1px solid var(--mfst-border); border-radius: 10px; padding: 10px 12px; }
		.mfst-tile-val { font-size: 22px; font-weight: 800; line-height: 1.2; }
		.mfst-tile-val small { font-size: 13px; font-weight: 600; opacity: 0.7; }
		.mfst-tile-lbl { font-size: 13px; font-weight: 700; }
		.mfst-tile-def { font-size: 12px; opacity: 0.75; margin-top: 2px; }
		.mfst-day-total { font-weight: 700; margin-bottom: 8px; }
		.mfst-day-empty { padding: 20px; text-align: center; opacity: 0.7; }
		.mfst-proj, .mfst-note { background: var(--mfst-bg-card); border: 1px solid var(--mfst-border); border-radius: 10px; margin-bottom: 8px; min-width: 0; }
		.mfst-note { padding: 10px 12px; }
		.mfst-note-to { font-size: 12px; font-weight: 600; margin-top: 4px; }
		.mfst-proj-row { display: flex; align-items: center; gap: 12px; width: 100%; border: 0; background: none; padding: 10px 12px; text-align: left; }
		.mfst-proj-count { font-size: 20px; font-weight: 800; min-width: 32px; }
		.mfst-proj-name { flex: 1; min-width: 0; font-weight: 600; overflow-wrap: anywhere; }
		.mfst-proj-name small { display: block; font-weight: 400; opacity: 0.75; }
		.mfst-proj-bar { width: 30%; height: 8px; border-radius: 4px; background: var(--mfst-border); overflow: hidden; }
		.mfst-proj-bar i { display: block; height: 100%; background: #f97316; }
		.mfst-proj-share { min-width: 52px; text-align: right; font-weight: 700; }
		.mfst-day-scroll { overflow-x: auto; max-width: 100%; }
		.mfst-day-table { width: 100%; border-collapse: collapse; font-size: 13px; }
		.mfst-day-table th, .mfst-day-table td { padding: 6px 10px; border-top: 1px solid var(--mfst-border); text-align: left; white-space: nowrap; }
		.mfst-tab-camp { display: block; font-size: 11px; font-weight: 600; }
		.mfst-tab-camp:empty { display: none; }
		@media (max-width: 719px) { .mfst-proj-bar { display: none; } }

		/* ── TRIP TIME VIEW ── */
		.mfst-slot-header { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 14px; padding: 14px 18px; margin-bottom: 14px; border-radius: 14px; background: var(--mfst-bg-card); border: 1px solid var(--mfst-border); }
		.mfst-slot-time { font-size: 28px; font-weight: 800; color: var(--mfst-accent); }
		.mfst-slot-label { font-size: 13px; font-weight: 700; text-transform: uppercase; color: var(--mfst-text-muted); }
		.mfst-slot-qoa, .mfst-slot-count { font-size: 14px; font-weight: 600; color: var(--mfst-text); }
		.mfst-slot-trip { margin-bottom: 16px; }
		.mfst-slot-trip-header { padding: 12px 16px; border-radius: 14px 14px 0 0; background: var(--mfst-bg-raised); border: 1px solid var(--mfst-border); border-bottom: none; }
		.mfst-slot-trip-title { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 17px; font-weight: 700; }
		.mfst-slot-vehicle { font-size: 14px; color: var(--mfst-text-muted); }
		.mfst-slot-trip-meta { font-size: 13px; color: var(--mfst-text-muted); margin-top: 4px; display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
		.mfst-mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
		.mfst-direction-tag { font-size: 12px; font-weight: 700; padding: 2px 8px; border-radius: 8px; background: var(--mfst-accent-dim); color: var(--mfst-accent); }
		.mfst-direction-tag.return { background: var(--mfst-blue-dim); color: var(--mfst-blue); }
		.mfst-direction-tag.mixed { background: var(--mfst-mixed-dim); color: var(--mfst-mixed); }
		.mfst-slot-pending { padding: 14px; color: var(--mfst-text-muted); }
		.mfst-depart-btn:disabled { opacity: 0.5; cursor: not-allowed; }

		/* ── TABLET ── */
		.mfst-tab-bar { scroll-snap-type: x mandatory; }
		.mfst-tab { scroll-snap-align: start; min-height: 44px; }
		.mfst-toggle-btn, .mfst-rambo-btn, .mfst-qoa-save-btn, .mfst-qoa-reason-select, .mfst-modal-close { min-height: 44px; }
		.mfst-modal-content { max-height: 90vh; overflow-y: auto; }
		.mfst-wrapper { overflow-x: clip; }

		/* ── DESKTOP (>768px) ── */
		@media (min-width: 768px) {
			.mfst-main { padding: 24px 32px 80px; }
			.mfst-help-steps { flex-direction: row; flex-wrap: wrap; gap: 16px; }
			.mfst-help-step { flex: 1; min-width: 200px; }
			.mfst-tab { min-width: 160px; }
		}

		/* ── PRINT ── */
		@media print {
			.mfst-header, .mfst-day, .mfst-tab-bar-wrapper, .mfst-help-panel { display: none; }
			.mfst-main { padding: 20px; }
			.mfst-wrapper { background: white; color: black; }
			.mfst-stop-card, .mfst-vehicle-card, .mfst-trip-group { border-color: #ccc; background: white; box-shadow: none; }
			.mfst-emp-chip { border-color: #ccc; background: white; }
		}
	`;
}
