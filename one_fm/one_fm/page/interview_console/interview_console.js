/**
 * Interview Console - Bulk Recruitment Evaluation Interface
 *
 * CSS is auto-loaded from interview_console.css in this page directory
 * and scoped via body[data-route="interview_console"] to prevent leakage.
 */

	// HTML escape helper to prevent XSS
	function esc(str) {
		if (!str) return '';
		return String(str).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
	}

frappe.pages['interview_console'].on_page_load = function (wrapper) {
	try {

		// 1. Dynamic Font & CSS Loading
		if (!$('link[href*="Roboto"]').length) {
			$('head').append('<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Roboto:wght@400;500;600;700&display=swap">');
		}



		// 2. Initialize Page Structure
		var page = frappe.ui.make_app_page({
			parent: wrapper,
			title: '',
			single_column: true
		});

		// 3. Render Template into the Main Container
		var content = frappe.render_template('interview_console', {});
		if (!content) throw new Error("Template failed to render");

        // The template should have #ic-root at its top level, ensuring it can receive classes
		$(page.main).empty().append(content);




		setTimeout(function () {
			try {
				init_interview_console(wrapper, page);
			} catch (e) {
				console.error("Logic Init Error:", e);
			}
		}, 150);
	} catch (err) {
		console.error("Global Page Load Error:", err);
		$(wrapper).html('<div style="padding:100px; text-align:center; color:red;"><h3>Page Builder Error</h3><p>' + err.message + '</p></div>');
	}
};

// Handle re-navigation to the page (e.g., from Job Applicant button)
frappe.pages['interview_console'].on_page_show = function (wrapper) {
	if (frappe.route_options && frappe.route_options.applicant && wrapper._ic_state) {
		var target = frappe.route_options.applicant;
		frappe.route_options = null; // Consume the option
		// Re-fetch with the auto-select target
		wrapper._ic_fetch_applicants(target);
	}
};

function init_interview_console(wrapper, page) {
	var $w = function (selector) { return $(wrapper).find(selector); };

	// Helper to ensure scores structure holds the right size


	var state = {
		selected_applicant: null,
		scores: [], // Dynamic: will be array of selected row (1-5) for each question
		matrix: [],
		applicants: [],
		locked: false,
		loading: false,
		load_seq: 0,
		list_seq: 0,
		rated_by_others: false,
		queued_saves: 0,
		failed_saves: new Map(),
		last_saved_payload: null,
		search: "",
		list_start: 0
	};
	const SAVE_DEBOUNCE_MS = 500;
	const REMARKS_DEBOUNCE_MS = 1500;
	const LIST_PAGE_LENGTH = 200;
	const LOCKED_STATUSES = ["Accepted", "Job Offer Issued", "Hired"];
	// Same condition as the phone rules in interview_console.css
	const PHONE_SCREEN = window.matchMedia("(max-width: 600px), (max-width: 1280px) and (max-height: 500px)");
	const NEXT_QUESTION_DELAY_MS = 300;
	let saveTimeoutId = null;
	let pendingSaveFn = null;
	let last_save = Promise.resolve(true);

	// Runs saves one at a time, in order. Resolves to false when the save failed.
	function run_serialized_save(saveFn) {
		state.queued_saves++;
		last_save = last_save.then(saveFn).then(
			function () {
				state.queued_saves--;
				return true;
			},
			function () {
				state.queued_saves--;
				frappe.show_alert({ message: __("The interview was not saved. Check the message and try again."), indicator: "red" }, 8);
				return false;
			}
		);
		return last_save;
	}

	function save_key(applicant_name, interview_round) {
		return `${applicant_name}|${interview_round || ""}`;
	}

	// Failed saves stay on screen, whichever candidate is open, until they are saved.
	function show_save_status(status) {
		const failed = [...state.failed_saves.values()];
		let text = { saving: __("Saving..."), saved: __("Saved") }[status] || "";
		if (failed.length && status !== "saving") {
			status = "failed";
			const names = new Set(failed.map((entry) => entry.app.name));
			const is_open = names.size === 1 && failed[0].app === state.selected_applicant;
			text = __("Not saved: {0}", [names.size === 1 ? failed[0].app.applicant_name : __("{0} candidates", [names.size])]);
			if (is_open) text = __("Not saved");
		}
		$w(".ic-save-status").attr("data-status", status || "");
		$w(".ic-save-text").text(text);
	}

	// Saves again what failed, for one candidate or for all. What is still on screen is read again.
	function retry_failed_saves(applicant_name) {
		const open_key = !state.loading && state.selected_applicant && save_key(state.selected_applicant.name, state.interview_round);
		const failed = [...state.failed_saves].filter(([, entry]) => !applicant_name || entry.app.name === applicant_name);
		failed.forEach(([key, entry]) => {
			if (key !== open_key) run_serialized_save(entry.save);
			else if (entry.repeat_decision) entry.repeat_decision();
			else run_serialized_save(prepare_save(entry.app.status, false));
		});
		return failed.length ? last_save : Promise.resolve(true);
	}

	function forget_failed_saves(applicant_name) {
		[...state.failed_saves].forEach(([key, entry]) => {
			if (entry.app.name === applicant_name) state.failed_saves.delete(key);
		});
	}

	function cancel_pending_save() {
		clearTimeout(saveTimeoutId);
		saveTimeoutId = null;
		pendingSaveFn = null;
	}

	// pendingSaveFn reads the screen when called, so it must run before the applicant or round changes.
	function flush_pending_save() {
		if (!pendingSaveFn) return last_save;
		const saveFn = pendingSaveFn();
		cancel_pending_save();
		return run_serialized_save(saveFn);
	}

	function init() {
		// Check for deep-link: if arriving from Job Applicant with applicant route_option
		var auto_select_applicant = null;
		if (frappe.route_options && frappe.route_options.applicant) {
			auto_select_applicant = frappe.route_options.applicant;
			frappe.route_options = null; // Consume the option
		}
		
		if (!wrapper._ic_handlers_bound) {
			window.addEventListener('visibilitychange', function() {
				if (document.visibilityState === 'hidden') {
					flush_pending_save();
				}
			});
			if (frappe.router) frappe.router.on('change', flush_pending_save);
			wrapper._ic_handlers_bound = true;
		}

		fetch_applicants(auto_select_applicant);
		setup_handlers();

		// Expose for on_page_show re-navigation
		wrapper._ic_state = state;
		wrapper._ic_select_applicant = select_applicant;
		wrapper._ic_fetch_applicants = fetch_applicants;
	}

	function render_dynamic_matrix(matrix, errorMsg) {
		$w("#ic-root").toggleClass("no-matrix", !matrix || matrix.length === 0);
		$w("#ic-sections").empty();
		if (!matrix || matrix.length === 0) {
			$w(".ic-table-scroll").hide();
			$w('.ic-remarks-area').hide();
			var errMsg = errorMsg || 'Click the <span style="display:inline-flex; align-items:center; justify-content:center; padding:4px; margin:0 2px; color:#64748b; background:transparent; vertical-align:middle;"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="3" x2="12" y2="21"></line><line x1="3" y1="12" x2="21" y2="12"></line></svg></span> button above and <strong style="color:#0f172a; font-weight:800;">select a round</strong> to launch the evaluation matrix.';
			$w('#ic-no-matrix-msg-text').html(errMsg);
			$w('#ic-no-matrix-msg').css('display', 'flex');
			return;
		}

		$w(".ic-table-scroll").show();
		$w('.ic-remarks-area').show();
		$w('#ic-no-matrix-msg').hide();

		// Group Matrix by Category
		var categories = [];
		var currentCat = null;
		for (var i = 0; i < matrix.length; i++) {
			var catName = matrix[i].category || "General";
			if (!currentCat || currentCat.name !== catName) {
				currentCat = { name: catName, weight: matrix[i].category_weight || "", count: 0, questions: [] };
				categories.push(currentCat);
			}
			currentCat.count++;
			currentCat.questions.push(matrix[i]);
		}

		// Update Headers (Two-Row Header)
		var headerHtml = '<tr><th rowspan="2" style="width: 40px; border: none; background: transparent; box-shadow: none;">Rate</th>';
		
		// Row 1: Categories
		var categoryColors = {
			"PHYSICAL": "#dcfce7",
			"CULTURE / ATTITUDE": "#fff9c4",
			"MOTIVATION": "#f3e8ff",
			"KNOWLEDGE / SKILLSET": "#fee2e2",
			"COMMUNICATION": "#e0f2fe",
			"COMMUNICATION SKILLS": "#e0f2fe"
		};
		var categoryTextColors = {
			"PHYSICAL": "#166534",
			"CULTURE / ATTITUDE": "#854d0e",
			"MOTIVATION": "#6b21a8",
			"KNOWLEDGE / SKILLSET": "#991b1b",
			"COMMUNICATION": "#0369a1",
			"COMMUNICATION SKILLS": "#0369a1"
		};

		var categoryClassMap = {
			"PHYSICAL": "ic-category-physical",
			"CULTURE / ATTITUDE": "ic-category-culture",
			"MOTIVATION": "ic-category-motivation",
			"KNOWLEDGE / SKILLSET": "ic-category-knowledge",
			"COMMUNICATION": "ic-category-communication",
			"COMMUNICATION SKILLS": "ic-category-communication"
		};

		for (var j = 0; j < categories.length; j++) {
			var cat = categories[j];
			var catKey = cat.name.trim().toUpperCase();
			var cssClass = categoryClassMap[catKey] || "ic-category-default";
			var display_name = cat.name.trim();
			
			headerHtml += '<th colspan="' + cat.count + '">';
			headerHtml += '<div class="ic-category-pill ' + cssClass + '">' + esc(display_name) + '</div></th>';
		}
		headerHtml += '</tr><tr>';

		// Row 2: Questions
		for (var k = 0; k < matrix.length; k++) {
			var q = matrix[k];
			var question_name = q.question;
			var cat_name = q.category || "General";
			var full_color = categoryTextColors[cat_name.trim().toUpperCase()] || "#475569";
			headerHtml += '<th class="ic-question-header" style="border-top-color: ' + full_color + ';">' + 
						  esc(question_name) + "</th>";
		}
		headerHtml += '</tr>';
		$w('#ic-thead').html(headerHtml);

		// Update Body (5 Rating Rows)
		var bodyHtml = '';
		for (var r = 0; r < 5; r++) {
			var rowNum = 5 - r;
			bodyHtml += '<tr><td class="ic-row-num">' + rowNum + '</td>';
			for (var c = 0; c < matrix.length; c++) {
				const cellText = esc(matrix[c].ratings[r] || "").replace(/\n/g, "<br>");
				// If cellText is empty and weight is > 0, we could auto-calculate if we wanted, 
				// but let's stick to showing the value from DB for now as per the existing logic.
				bodyHtml += '<td><div class="ic-cell" tabindex="0" data-score="' + rowNum + '" data-index="' + c + '">' + cellText + '</div></td>';
			}
			bodyHtml += '</tr>';
		}
		$w('#ic-tbody').html(bodyHtml);
		render_sections(categories, categoryClassMap);
		
		// Initialize scores array if not set
		if (state.scores.length !== matrix.length) {
			state.scores = new Array(matrix.length).fill(0);
		}
	}

	// The tablet and phone view of the same matrix. CSS decides whether this or the table is shown.
	function render_sections(categories, class_map) {
		let index = 0;
		const sections = categories.map((category) => {
			const name = category.name.trim();
			const questions = category.questions.map((q) => {
				const answers = [5, 4, 3, 2, 1].map((score) => {
					const text = esc((q.ratings[5 - score] || "").trim()).replace(/\n/g, "<br>");
					return `<button type="button" class="ic-cell ic-answer" data-score="${score}" data-index="${index}"><b>${score}</b><span>${text}</span></button>`;
				}).join("");
				return `<div class="ic-question" data-question="${index++}"><h4>${esc(q.question)}</h4><div class="ic-answers">${answers}</div></div>`;
			}).join("");
			const colour_class = class_map[name.toUpperCase()] || "ic-category-default";
			return `<div class="ic-section"><button type="button" class="ic-section-head ${colour_class}"><span>${esc(name)}</span><span class="ic-section-count"></span></button><div class="ic-section-body">${questions}</div></div>`;
		});
		$w("#ic-sections").html(sections.join(""));
	}

	function open_section($section) {
		$w(".ic-section").removeClass("open").find(".ic-section-head").attr("aria-expanded", "false");
		$section.addClass("open").find(".ic-section-head").attr("aria-expanded", "true");
	}

	function show_question(index) {
		if (index < 0 || index >= state.matrix.length) return;
		state.current_question = index;
		$w(".ic-question, .ic-section").removeClass("current");
		const $section = $w(`.ic-question[data-question="${index}"]`).addClass("current").closest(".ic-section").addClass("current");
		open_section($section);
		$w("#ic-question-position").text(__("Question {0} of {1}", [index + 1, state.matrix.length]));
		$w("#ic-question-bar").attr({ value: index + 1, max: state.matrix.length });
		$w("#ic-question-back").prop("disabled", index === 0);
		$w("#ic-question-next").prop("disabled", index === state.matrix.length - 1);
		$w(".ic-main").scrollTop(0);
	}

	// Marks one question in both the table and the sections, so turning the screen keeps the ratings.
	function mark_answer(index, score) {
		$w(`.ic-cell[data-index="${index}"]`).removeClass("selected").filter(`[data-score="${score}"]`).addClass("selected");
	}

	function update_section_counts() {
		$w(".ic-section").each(function () {
			const $questions = $(this).find(".ic-question");
			$(this).find(".ic-section-count").text(`${$questions.has(".ic-cell.selected").length}/${$questions.length}`);
		});
	}

	function show_score(score) {
		$w("#ic-score-pill, #ic-topbar-score").text(`${score}/100`);
	}

	// Marks the cells saved for this applicant so a graded matrix reopens as it was left.
	function apply_saved_scores(saved_scores) {
		saved_scores = saved_scores || [];
		state.scores = state.matrix.map(function (q, i) { return parseInt(saved_scores[i]) || 0; });
		state.scores.forEach(function (score, i) { mark_answer(i, score); });
		update_section_counts();
		show_question(Math.max(0, state.scores.indexOf(0)));
	}

	// Other interviewers' ratings are shown for reading only and are never saved under this user's name.
	function render_other_feedback(data) {
		state.rated_by_others = Boolean(data.rated_by_others);
		const cards = (data.other_feedback || []).map((feedback) => {
			const rows = feedback.ratings.map((rating) => `<li>${esc(rating.question)}: <b>${rating.score || "-"}</b></li>`).join("");
			const remarks = feedback.remarks ? `<p>${esc(feedback.remarks)}</p>` : "";
			return `<details><summary>${__("Rated by {0}: {1}/100", [esc(feedback.interviewer_name), feedback.score])}</summary>${remarks}<ul>${rows}</ul></details>`;
		});
		$w("#ic-other-feedback").html(cards.join(""));
	}

	function fetch_applicants(auto_select_name, append) {
		if (auto_select_name) {
			state.search = auto_select_name;
			$w("#ic-search").val(auto_select_name);
		}
		state.list_start = append ? state.applicants.length : 0;
		const seq = ++state.list_seq;
		frappe.call({
			method: "one_fm.one_fm.page.interview_console.interview_console.get_applicant_list",
			args: {
				hiring_method: "Bulk Recruitment",
				start: state.list_start,
				page_length: LIST_PAGE_LENGTH,
				search: state.search || null
			},
			callback: function (r) {
				if (seq !== state.list_seq) return;
				const page_rows = r.message || [];
				state.applicants = append ? state.applicants.concat(page_rows) : page_rows;
				state.has_more = page_rows.length === LIST_PAGE_LENGTH;
				$w("#ic-candidate-count").text(state.applicants.length + (state.has_more ? "+" : ""));
				render_list(state.applicants);

				if (auto_select_name) {
					const target_app = state.applicants.find(function(a) { return a.name === auto_select_name; });
					if (target_app) {
						select_applicant(target_app);
					} else {
						frappe.show_alert({ message: __("Applicant {0} not found in list", [auto_select_name]), indicator: "orange" });
					}
				} else if (!append && !state.selected_applicant) {
					render_dynamic_matrix([]);
				}
			}
		});
	}

	function load_matrix_for_round(applicant_name, round_name) {
		flush_pending_save();
		state.loading = true;
		const seq = ++state.load_seq;
		retry_failed_saves(applicant_name).then(() => frappe.call({
			method: "one_fm.one_fm.page.interview_console.interview_console.get_applicant_data",
			args: { applicant: applicant_name, interview_round_name: round_name },
			callback: function (r) {
				var data = r.message;
				if (!is_current_load(seq, applicant_name)) return;
				state.loading = false;
				if (data) {
					state.last_saved_payload = null;
					state.matrix = data.matrix || [];
					state.interview_round = data.interview_round || null;
					render_dynamic_matrix(state.matrix, data.matrix_error || null);
					apply_saved_scores(data.saved_scores);
					$w("#ic-remarks").val(data.remarks);
					render_other_feedback(data);
					show_score(data.score);
					
					// Flash visual feedback that round changed
					frappe.show_alert({message: __('Switched to round: {0}', [round_name]), indicator: "blue"});
				}
			},
			error: function () {
				if (is_current_load(seq, applicant_name)) state.loading = false;
			}
		}));
	}

	function render_list(list) {
		var html = '';
		for (var i = 0; i < list.length; i++) {
			var app = list[i];
			var score = app.interview_score || 0;
			var status = app.status || "Open";
			var display_status = status;
			if (["Accepted", "Job Offer Issued", "Shortlisted", "Hired", "Rejected", "Hold"].indexOf(status) === -1) {
				display_status = (score > 0) ? "Scored" : "Not Scored";
			}

			var status_class = "status-not-scored";
			if (display_status === "Scored") status_class = "status-scored";
			if (display_status === "Rejected") status_class = "status-rejected";
			if (display_status === "Hold") status_class = "status-hold";
			if (["Accepted", "Job Offer Issued", "Shortlisted", "Hired"].indexOf(display_status) !== -1) status_class = "status-accepted";

			var job_code = app.job_title || '';
			var desg = app.designation || '';
			var sub_text = esc(desg) + (job_code ? ' · ' : '');

			html += '<div class="ic-item" data-name="' + esc(app.name) + '">' +
				'<div class="ic-item-right">' +
				'<span class="ic-status-pill ' + status_class + '">' + esc(display_status) + '</span>' +
				'<span style="font-size:9px;font-weight:700;color:#475569;">' + esc(score) + '</span>' +
				'</div>' +
				'<div class="ic-item-name"><a class="ic-name-link" data-applicant="' + esc(app.name) + '" style="cursor:pointer;color:inherit;text-decoration:none;">' + esc(app.applicant_name) + '</a></div>' +
				'<div class="ic-item-sub">' + sub_text + 
				(job_code ? '<a class="ic-job-link" data-job="' + esc(job_code) + '" title="Open Job Opening" style="cursor:pointer;color:#0369a1;text-decoration:underline;font-size:inherit;">' + esc(job_code) + '</a>' : '') +
				'</div>' +
				'</div>';
		}
		if (!list.length) {
			html = '<div class="ic-list-note">' + __("No applicants found.") + '</div>';
		} else if (state.has_more) {
			html += '<button class="btn btn-default btn-sm ic-load-more">' + __("Load more") + '</button>';
		}
		$w('#ic-list').html(html);

		$w(".ic-load-more").off("click").on("click", function () {
			$(this).prop("disabled", true);
			fetch_applicants(null, true);
		});

		$w('.ic-item').off('click').on('click', function (e) {
			// If clicking the candidate name, open Job Applicant form
			if ($(e.target).hasClass('ic-name-link')) {
				e.stopPropagation();
				var applicant_id = $(e.target).data('applicant');
				if (applicant_id) {
					window.open('/app/job-applicant/' + applicant_id, '_blank');
				}
				return;
			}
			// If clicking job opening link, open Job Opening form
			if ($(e.target).hasClass('ic-job-link')) {
				e.stopPropagation();
				var job_id = $(e.target).data('job');
				if (job_id) {
					window.open('/app/job-opening/' + job_id, '_blank');
				}
				return;
			}
			// Everything else selects the candidate
			var name = $(this).data('name');
			var app = state.applicants.find(function (a) { return a.name === name; });
			select_applicant(app);
		});
	}

	function select_applicant(app) {
		flush_pending_save();
		// A failed save of the previous applicant must not hold back this one
		last_save = last_save.then(function () { return true; });
		state.selected_applicant = app;
        
        $w("#ic-root").addClass("has-selection").removeClass("drawer-open");
		$w("#ic-topbar-name").text(app.applicant_name).attr("href", `/app/job-applicant/${encodeURIComponent(app.name)}`);
		$w('.ic-item').removeClass('selected');
		var $selected_item = $w('.ic-item[data-name="' + app.name + '"]');
		$selected_item.addClass("selected");
		
		// Auto-scroll the sidebar to ensure the candidate is physically visible on the screen
		if ($selected_item.length) {
			var container = $w('.ic-list'); // Changed from .ic-left to correctly target the candidate list
			if (container.length) {
				var container_offset = container.offset();
				var item_offset = $selected_item.offset();
				if (container_offset && item_offset) {
					var item_top_in_container = item_offset.top - container_offset.top + container.scrollTop();
					var offset = item_top_in_container - (container.height() / 2) + ($selected_item.height() / 2);
					container.animate({ scrollTop: offset }, 300);
				}
			}
		}

		state.last_saved_payload = null;
		state.loading = true;
		set_action_buttons(app.status, LOCKED_STATUSES.indexOf(app.status) !== -1);

		const seq = ++state.load_seq;
		show_save_status();
		retry_failed_saves(app.name).then(() => frappe.call({
			method: "one_fm.one_fm.page.interview_console.interview_console.get_applicant_data",
			args: { applicant: app.name },
			callback: function (r) {
				if (!is_current_load(seq, app.name)) return;
				state.loading = false;
				var data = r.message || { age: "--", height: "", remarks: "", score: 0, status: "Open", job_offers: 0, matrix: [] };
				$w('#ic-age').text(data.age);
				$w('#ic-height').val(data.height || "");
				$w('#ic-remarks').val(data.remarks);
				show_score(data.score);
				
				// Reset photo thumbnail and data
				$w('#ic-photo-thumbnail-container').hide();
				$w('#ic-photo-thumbnail').attr('src', '');
				state.selected_applicant.photo_data_url = "";
				
				$w('#ic-job-offers-count').text(data.job_offers || 0);
				$w('#ic-feedback-count').text(data.interview_count || 0);
				
				// Photo Attachments Counter
				if (data.photo_count !== undefined) {
					$w('#ic-photo-count').text(data.photo_count || 0);
				}

				state.selected_applicant.interview_score = data.score;
				state.selected_applicant.status = data.status;
				state.selected_applicant.job_offer_id = data.job_offer_id || null;
				state.selected_applicant.job_offers = data.job_offers || 0;
				state.selected_applicant.one_fm_erf = data.erf;
				state.matrix = data.matrix || [];
				state.interview_round = data.interview_round || null;
				
				// Render dynamic matrix (pass error message if any)
				render_dynamic_matrix(state.matrix, data.matrix_error || null);

				apply_saved_scores(data.saved_scores);
				render_other_feedback(data);
				
				// Populate Available Rounds Dropdown only when provided by the backend
				var roundsHtml = '';
				var has_available_rounds = Array.isArray(data.available_rounds) && data.available_rounds.length > 0;
				if (has_available_rounds) {
					data.available_rounds.forEach(function(round_name) {
						roundsHtml += '<div class="ic-dropdown-item">' + esc(round_name) + '</div>';
					});
					$w('#ic-interview-dropdown-list').html(roundsHtml);
					$w('#ic-interview-dropdown-list').show();
					$w('#ic-interview-round-selector, #ic-interview-round-dropdown-trigger').show();
				} else {
					$w('#ic-interview-dropdown-list').empty().hide();
					$w('#ic-interview-dropdown').hide();
					$w('#ic-interview-round-selector, #ic-interview-round-dropdown-trigger').hide();
				}

				// Bind Dropdown Items securely
				$w('.ic-dropdown-item').off('click').on('click', function() {
					$w('#ic-interview-dropdown').hide();
					var selected_round = $(this).text();
					load_matrix_for_round(app.name, selected_round);
				});

				// Update Sidebar UI
				var $item = $w('.ic-item[data-name="' + app.name + '"]');
				$item.find('.ic-item-right span:last').text(data.score);

				var display_status = data.status;
				if (["Accepted", "Job Offer Issued", "Shortlisted", "Hired", "Rejected", "Hold"].indexOf(data.status) === -1) {
					display_status = (data.score > 0) ? "Scored" : "Not Scored";
				}
				var status_class = "status-not-scored";
				if (display_status === "Scored") status_class = "status-scored";
				if (display_status === "Rejected") status_class = "status-rejected";
				if (display_status === "Hold") status_class = "status-hold";
				if (["Accepted", "Job Offer Issued", "Shortlisted", "Hired"].indexOf(display_status) !== -1) status_class = "status-accepted";

				$item.find('.ic-status-pill').text(display_status)
					.removeClass('status-scored status-rejected status-hold status-accepted status-not-scored')
					.addClass(status_class);

				set_action_buttons(data.status, !!data.locked);
				if (data.locked) {
					forget_failed_saves(app.name);
					show_save_status();
				}
			}
		}));
	}

	// Ignores an applicant load that finished after the interviewer moved to another applicant.
	function is_current_load(seq, applicant_name) {
		return seq === state.load_seq && state.selected_applicant && state.selected_applicant.name === applicant_name;
	}

	// Locked applicants (accepted, hired or with an issued job offer) are shown read-only.
	function set_lock(locked) {
		state.locked = locked;
		$w("#ic-root").toggleClass("is-locked", locked);
		$w("#ic-remarks, #ic-height").prop("readonly", locked);
	}

	function set_action_buttons(status, locked) {
		set_lock(locked);
		enable_action_buttons();
		if (status === "Rejected") disable_action_buttons("ic-reject-btn");
		else if (status === "Hold") disable_action_buttons("ic-hold-btn");
		else if (LOCKED_STATUSES.indexOf(status) !== -1) disable_action_buttons("ic-save-btn");
		if (locked) {
			$w("#ic-reject-btn, #ic-hold-btn, #ic-save-btn").addClass("disabled");
		}
		const can_change_erf = status !== 'Rejected' && frappe.user.has_role("Job Applicant ERF Changer");
		$w("#ic-change-erf-btn").css("display", can_change_erf ? "flex" : "none");
	}

	function show_change_erf_dialog() {
		if (!state.selected_applicant || state.loading) return;
		const app = state.selected_applicant;
		const dialog = new frappe.ui.Dialog({
			title: __("Change ERF for {0}", [esc(app.applicant_name)]),
			fields: [
				{ fieldtype: "Data", label: __("Current ERF"), fieldname: "current_erf", read_only: 1, default: app.one_fm_erf },
				{ fieldtype: "Link", options: "ERF", label: __("New ERF"), fieldname: "erf", reqd: 1 }
			],
			primary_action_label: __("Change ERF"),
			primary_action: function (values) {
				if (values.erf === app.one_fm_erf) {
					frappe.show_alert({ message: __("The applicant is already on this ERF."), indicator: "orange" });
					return;
				}
				confirm_erf_change(app, values.erf, dialog);
			}
		});
		dialog.show();
	}

	function confirm_erf_change(app, new_erf, dialog) {
		Promise.all([
			frappe.db.get_value("ERF", new_erf, "hiring_method"),
			frappe.db.get_value("Job Opening", { one_fm_erf: new_erf }, "name")
		]).then(function (results) {
			const hiring_method = (results[0].message || {}).hiring_method;
			const job_opening = (results[1].message || {}).name;
			const lines = [__("Move <b>{0}</b> from ERF {1} to <b>{2}</b>?", [esc(app.applicant_name), esc(app.one_fm_erf || "-"), esc(new_erf)])];
			if (app.job_offers) lines.push(__("Their Job Offer will be updated to the new ERF too."));
			if (!job_opening) lines.push(__("This ERF has no Job Opening, so the applicant's job opening and designation will be cleared."));
			if (hiring_method !== "Bulk Recruitment") lines.push(__("This ERF is not Bulk Recruitment, so the applicant will leave this console."));
			frappe.confirm(lines.join("<br><br>"), function () {
				dialog.hide();
				// Scores still waiting to be saved go first; the reload after the change would lose them
				flush_pending_save().then(function (saved) {
					if (!saved) {
						frappe.msgprint({ title: __("ERF not changed"), message: __("The scores on screen could not be saved, so the ERF was left as it is. Fix the problem and press Try again."), indicator: "red" });
						return;
					}
					run_serialized_save(function () { return change_erf(app, new_erf); });
				});
			});
		});
	}

	function change_erf(app, new_erf) {
		return new Promise(function (resolve) {
			frappe.call({
				method: "one_fm.overrides.job_applicant.change_applicant_erf",
				args: { job_applicant: app.name, old_erf: app.one_fm_erf || null, new_erf: new_erf },
				freeze: true,
				freeze_message: __("Changing ERF..."),
				callback: function () {
					refresh_after_erf_change(app, new_erf);
					resolve();
				},
				error: function () { resolve(); }
			});
		});
	}

	// The server method returns nothing when it skips the change, so the result is read back.
	function refresh_after_erf_change(app, new_erf) {
		frappe.call({
			method: "one_fm.one_fm.page.interview_console.interview_console.get_applicant_list",
			args: { hiring_method: "Bulk Recruitment", search: app.name },
			callback: function (r) {
				const row = (r.message || []).find(function (a) { return a.name === app.name; });
				if (row && row.one_fm_erf !== new_erf) {
					frappe.msgprint({ title: __("ERF not changed"), message: __("The applicant is still on ERF {0}. Reload the page and try again.", [esc(row.one_fm_erf || "-")]), indicator: "red" });
					return;
				}
				const is_open = state.selected_applicant && state.selected_applicant.name === app.name;
				if (row) {
					state.applicants = state.applicants.map(function (a) { return a.name === app.name ? Object.assign(a, row) : a; });
				} else {
					state.applicants = state.applicants.filter(function (a) { return a.name !== app.name; });
				}
				render_list(state.applicants);
				$w("#ic-candidate-count").text(state.applicants.length + (state.has_more ? "+" : ""));
				if (is_open && row) {
					select_applicant(Object.assign(state.selected_applicant, row));
				} else if (is_open) {
					close_applicant();
				} else if (state.selected_applicant) {
					$w('.ic-item[data-name="' + state.selected_applicant.name + '"]').addClass('selected');
				}
				frappe.show_alert({ message: __("ERF changed to {0}", [esc(new_erf)]), indicator: "green" });
			}
		});
	}

	function close_applicant() {
		cancel_pending_save();
		state.load_seq++;
		state.selected_applicant = null;
		state.matrix = [];
		state.scores = [];
		state.interview_round = null;
		render_other_feedback({});
		set_action_buttons("Open", false);
		$w("#ic-change-erf-btn").hide();
		$w("#ic-root").removeClass("has-selection");
		$w("#ic-age").text("-");
		$w("#ic-height, #ic-remarks").val("");
		show_score(0);
		$w("#ic-feedback-count, #ic-photo-count, #ic-job-offers-count").text("0");
		$w("#ic-interview-dropdown-list").empty();
		render_dynamic_matrix([]);
	}

	function still_loading() {
		if (state.loading) {
			frappe.show_alert({ message: __("Wait for the candidate to finish loading."), indicator: "orange" });
		}
		return state.loading;
	}

	function locked_alert() {
		frappe.show_alert({ message: __("This candidate is already accepted or has an issued job offer, so the interview is read-only."), indicator: "orange" });
	}

	function setup_handlers() {
		// Cell Keyboard Navigation (Arrow Keys + Enter)
		$w('#ic-tbody').off('keydown', '.ic-cell').on('keydown', '.ic-cell', function (e) {
			if (!state.selected_applicant) return;
            
			// Enter key to select
			if (e.key === "Enter" || e.keyCode === 13) {
				e.preventDefault();
				$(this).click();
				return;
			}
            
			// Arrow Key Navigation
			if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].indexOf(e.key) !== -1) {
				e.preventDefault();
				var currentScore = parseInt($(this).data('score'));
				var currentIndex = parseInt($(this).data('index'));
                
				var targetScore = currentScore;
				var targetIndex = currentIndex;
                
				if (e.key === "ArrowUp") {
					targetScore = currentScore < 5 ? currentScore + 1 : 1; 
				} else if (e.key === "ArrowDown") {
					targetScore = currentScore > 1 ? currentScore - 1 : 5;
				} else if (e.key === "ArrowLeft") {
					targetIndex = currentIndex > 0 ? currentIndex - 1 : state.matrix.length - 1;
				} else if (e.key === "ArrowRight") {
					var maxIndex = state.matrix.length - 1;
					targetIndex = currentIndex < maxIndex ? currentIndex + 1 : 0;
				}
                
				var targetCell = $w('.ic-cell[data-score="' + targetScore + '"][data-index="' + targetIndex + '"]');
				if (targetCell.length) {
					targetCell.focus();
				}
			}
		});

		// Cell Click Handler (Delegated since matrix is dynamic)
		$w("#ic-matrix-wrapper").off("click", ".ic-cell").on("click", ".ic-cell", function () {
			if (!state.selected_applicant) {
				frappe.show_alert({ message: __("Select a candidate first"), indicator: "orange" });
				return;
			}
			if (still_loading()) return;
			if (state.locked) return locked_alert();
			var score = $(this).data('score'); // 1-5
			var index = $(this).data('index'); // column index

			const first_rating = !state.scores[index];
			state.scores[index] = state.scores[index] === score ? 0 : score;
			mark_answer(index, state.scores[index]);
			update_section_counts();
			update_and_save();
			if (first_rating && PHONE_SCREEN.matches) {
				const seq = state.load_seq;
				setTimeout(() => {
					if (seq === state.load_seq && state.current_question === index) show_question(index + 1);
				}, NEXT_QUESTION_DELAY_MS);
			}
		});

		$w("#ic-sections").off("click", ".ic-section-head").on("click", ".ic-section-head", function () {
			const $section = $(this).closest(".ic-section");
			if ($section.hasClass("open")) {
				$section.removeClass("open");
				$(this).attr("aria-expanded", "false");
				return;
			}
			open_section($section);
			$section[0].scrollIntoView({ block: "start" });
		});

		$w("#ic-question-back").off("click").on("click", () => show_question(state.current_question - 1));
		$w("#ic-question-next").off("click").on("click", () => show_question(state.current_question + 1));
		$w("#ic-menu-btn, #ic-drawer-shade").off("click").on("click", () => $w("#ic-root").toggleClass("drawer-open"));
		$w("#ic-details-btn").off("click").on("click", function () {
			const is_open = $w("#ic-root").toggleClass("details-open").hasClass("details-open");
			$(this).attr("aria-expanded", String(is_open)).text(is_open ? __("Hide") : __("Details"));
		});

		$w("#ic-change-erf-btn").off("click").on("click", show_change_erf_dialog);
		$w(".ic-save-retry").off("click").on("click", () => retry_failed_saves());

		$w('#ic-reset-btn').on('click', function () {
			if (!state.selected_applicant || still_loading()) return;
			if (state.locked) return locked_alert();
			const app = state.selected_applicant;
			frappe.confirm(
				__("Reset the interview for <b>{0}</b>? This deletes all of their interviews and every interviewer's feedback, and sets the applicant back to Open. It cannot be undone.", [esc(app.applicant_name)]),
				function () {
					if (state.selected_applicant === app) cancel_pending_save();
					run_serialized_save(function () { return new Promise(function (resolve) { frappe.call({
						method: "one_fm.one_fm.page.interview_console.interview_console.clear_interview_data",
						args: { applicant: app.name },
						callback: function () {
							app.status = "Open";
							app.interview_score = 0;
							forget_failed_saves(app.name);
							show_save_status();
							if (state.selected_applicant === app) {
								apply_saved_scores([]);
								render_other_feedback({});
								state.last_saved_payload = null;
								set_action_buttons("Open", false);
								show_score(0);
							}
							fetch_applicants();
							resolve();
						},
						error: function () { resolve(); }
					}); }); });
				}
			);
		});

		// Searches all Bulk Recruitment applicants on the server, not only the loaded page.
		$w("#ic-search").on("input", frappe.utils.debounce(function () {
			state.search = ($w('#ic-search').val() || "").trim();
			fetch_applicants();
		}, 400));

		$w('#ic-remarks').on('input', function () {
			if (state.selected_applicant && !state.locked) update_and_save(REMARKS_DEBOUNCE_MS);
		});

		$w('#ic-job-offers-pill').on('click', function () {
			if (!state.selected_applicant) return;
			var count = parseInt($w('#ic-job-offers-count').text()) || 0;
			if (count === 1 && state.selected_applicant.job_offer_id) {
				frappe.set_route('Form', 'Job Offer', state.selected_applicant.job_offer_id);
			} else if (count > 1) {
				frappe.set_route('List', 'Job Offer', { job_applicant: state.selected_applicant.name });
			} else {
				frappe.show_alert({ message: "This candidate does not have a Job Offer yet.", indicator: "orange" });
			}
		});

		$w('.ic-btn-circular, .ic-clear-btn, .ic-dashboard-link, #ic-camera-btn').on('click', function () {
			var $btn = $(this);
			$btn.addClass('expanded');
			setTimeout(function () { $btn.removeClass('expanded'); }, 800);
		});

		// Dropdown logic for Plus Button
		$w('#ic-add-interview-btn').off('click').on('click', function(e) {
			e.stopPropagation();
			var dropdown = $w('#ic-interview-dropdown');
			if (dropdown.is(':visible')) {
				dropdown.hide();
			} else {
				dropdown.show();
			}
		});

		// Hide dropdown if clicked outside
		$(document)
			.off('click.ic_interview_dropdown')
			.on('click.ic_interview_dropdown', function(e) {
				if (!$(e.target).closest('#ic-add-interview-btn, #ic-interview-dropdown').length) {
					$w('#ic-interview-dropdown').hide();
				}
			});
		
		// Camera Photo Counter Navigation
		$w('#ic-photo-count-btn').off('click').on('click', function(e) {
			e.stopPropagation();
			if (!state.selected_applicant) return;
			// Route to the global File List pre-filtered by this exact Applicant
			frappe.set_route('List', 'File', {
				attached_to_doctype: 'Job Applicant', 
				attached_to_name: state.selected_applicant.name 
			});
		});

		// Camera Setup Helpers
		let stream = null;
		// Cameras the Flip button can move between. Desk View cameras are
		// virtual crops that macOS adds, never a useful way to photograph a candidate.
		let usable_cameras = [];
		let current_camera = { device_id: null, facing_mode: null };
		let camera_switching = false;
		// Quarter turns applied to the preview and the captured photo, kept per browser.
		let camera_rotation = parseInt(localStorage.getItem("ic_camera_rotation")) || 0;

		function applyRotation() {
			const view = $w(".ic-camera-view")[0];
			const video = document.getElementById("ic-video-stream");
			if (!view || !video) return;
			const sideways = camera_rotation % 180 !== 0;
			video.style.width = (sideways ? view.clientHeight : view.clientWidth) + "px";
			video.style.height = (sideways ? view.clientWidth : view.clientHeight) + "px";
			video.style.transform = "translate(-50%, -50%) rotate(" + camera_rotation + "deg)";
		}

		function stopStream() {
			if (stream) {
				stream.getTracks().forEach(track => track.stop());
				stream = null;
			}
		}

		function stopCamera() {
			stopStream();
			$w('#ic-camera-modal').hide();
		}

		function updateFlipButton() {
			var preview_shown = $w('#ic-photo-preview-large').is(":visible");
			$w("#ic-camera-flip-btn").css("display", usable_cameras.length > 1 && !preview_shown ? "inline-flex" : "none");
		}

		// Opens a camera with the given video constraints. The previous stream is
		// stopped first because iPad Safari cannot keep two cameras open at once.
		function startCamera(video_constraints) {
			stopStream();
			// Browsers expose the camera API only on HTTPS (or localhost), e.g. not on http://<ip>:8000.
			if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
				return Promise.reject(new Error(__("The camera needs a secure (HTTPS) connection.")));
			}
			return navigator.mediaDevices.getUserMedia({ video: video_constraints, audio: false })
				.then(function(media_stream) {
					stream = media_stream;
					var video = document.getElementById('ic-video-stream');
					video.srcObject = stream;
					video.play();

					var track = stream.getVideoTracks()[0];
					var settings = (track && track.getSettings) ? track.getSettings() : {};
					current_camera = {
						device_id: settings.deviceId || null,
						facing_mode: settings.facingMode || null
					};
					// Labels are only filled in once camera permission is granted,
					// so the list is read after getUserMedia succeeds.
					return navigator.mediaDevices.enumerateDevices();
				})
				.then(function(devices) {
					usable_cameras = devices.filter(function(d) {
						return d.kind === "videoinput" && !/desk view/i.test(d.label || "");
					});
					updateFlipButton();
				});
		}

		// Moves to the next usable camera by device id (desktop browsers, where
		// cameras do not report whether they face the user or the environment).
		function startNextCamera() {
			if (usable_cameras.length < 2) {
				return Promise.reject(new Error(__("No other camera available")));
			}
			var index = usable_cameras.findIndex(function(d) {
				return d.deviceId === current_camera.device_id;
			});
			var next_camera = usable_cameras[(index + 1) % usable_cameras.length];
			return startCamera({ deviceId: { exact: next_camera.deviceId } });
		}

		function flipCamera() {
			var facing = current_camera.facing_mode;
			if (facing === "user" || facing === "environment") {
				// Tablets and phones: switch between front and back, letting the
				// browser pick its main lens instead of stepping through every lens.
				var target = facing === "user" ? "environment" : "user";
				return startCamera({ facingMode: { exact: target } })
					.catch(function() { return startNextCamera(); });
			}
			return startNextCamera();
		}

		// Keeps the window open so a photo can still be attached without a camera.
		function showCameraError(err) {
			frappe.show_alert({
				message: __("Camera access denied or unavailable: {0}", [err && err.message ? err.message : err]),
				indicator: "red"
			});
			stopStream();
			$w("#ic-video-stream, #ic-camera-capture-btn, #ic-camera-rotate-btn, #ic-camera-flip-btn").hide();
			$w("#ic-camera-unavailable").css("display", "flex");
		}

		function showPhotoPreview(dataUrl) {
			$w("#ic-photo-preview-large").attr("src", dataUrl).show();
			$w(".ic-camera-view").hide();
			$w("#ic-camera-capture-btn, #ic-camera-rotate-btn, #ic-camera-attach-btn").hide();
			$w("#ic-camera-flip-btn").css("display", "none");
			$w("#ic-camera-retake-btn, #ic-camera-save-btn").show();
		}

		// Shrinks a chosen photo to at most 1600 px on its long side, as JPEG, to stay under the upload limit.
		function readPhotoFile(file) {
			return new Promise(function(resolve, reject) {
				const url = URL.createObjectURL(file);
				const img = new Image();
				img.onload = function() {
					const scale = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
					const canvas = document.createElement("canvas");
					canvas.width = Math.round(img.naturalWidth * scale);
					canvas.height = Math.round(img.naturalHeight * scale);
					canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
					URL.revokeObjectURL(url);
					resolve(canvas.toDataURL("image/jpeg", 0.85));
				};
				img.onerror = function() {
					URL.revokeObjectURL(url);
					reject(new Error(__("This file could not be read as a photo.")));
				};
				img.src = url;
			});
		}

		$w('#ic-camera-btn').off('click').on('click', function() {
			if (!state.selected_applicant) {
				frappe.show_alert({ message: __("Select a candidate first."), indicator: "orange" });
				return;
			}
			if (state.locked) return locked_alert();
			$w('#ic-camera-modal').css('display', 'flex');
			$w('#ic-photo-preview-large').hide();
			$w("#ic-camera-unavailable").hide();
			$w(".ic-camera-view, #ic-video-stream, #ic-camera-attach-btn").show();
			$w('#ic-camera-capture-btn').show();
			$w('#ic-camera-retake-btn').hide();
			$w('#ic-camera-save-btn').hide();
			$w('#ic-camera-flip-btn').hide();
			$w("#ic-camera-rotate-btn").show();
			applyRotation();

			// Prefer the back camera so the interviewer can photograph the candidate
			// facing them. "ideal" falls back to any camera on laptops with only a webcam.
			startCamera({ facingMode: { ideal: "environment" } }).catch(showCameraError);
		});

		$w("#ic-camera-attach-btn").off("click").on("click", function() {
			$w("#ic-photo-file").val("").trigger("click");
		});

		$w("#ic-photo-file").off("change").on("change", function() {
			const file = this.files && this.files[0];
			if (!file) return;
			readPhotoFile(file)
				.then(showPhotoPreview)
				.catch(function(err) {
					frappe.show_alert({ message: err.message, indicator: "red" });
				});
		});

		$w("#ic-camera-rotate-btn").off("click").on("click", function() {
			camera_rotation = (camera_rotation + 90) % 360;
			localStorage.setItem("ic_camera_rotation", camera_rotation);
			applyRotation();
		});

		$(window).off("resize.ic_camera").on("resize.ic_camera", applyRotation);

		$w('#ic-camera-flip-btn').off('click').on('click', function() {
			if (camera_switching) return;
			camera_switching = true;
			var $btn = $(this).prop("disabled", true);
			flipCamera()
				.catch(showCameraError)
				.finally(function() {
					camera_switching = false;
					$btn.prop("disabled", false);
				});
		});
		
		$w('#ic-camera-capture-btn').off('click').on('click', function() {
			var video = document.getElementById('ic-video-stream');
			var canvas = document.getElementById('ic-video-canvas');
			const sideways = camera_rotation % 180 !== 0;
			canvas.width = sideways ? video.videoHeight : video.videoWidth;
			canvas.height = sideways ? video.videoWidth : video.videoHeight;
			const ctx = canvas.getContext("2d");
			ctx.translate(canvas.width / 2, canvas.height / 2);
			ctx.rotate(camera_rotation * Math.PI / 180);
			ctx.drawImage(video, -video.videoWidth / 2, -video.videoHeight / 2, video.videoWidth, video.videoHeight);
			
			showPhotoPreview(canvas.toDataURL("image/jpeg", 0.85));
		});
		
		$w('#ic-camera-retake-btn').off('click').on('click', function() {
			$w('#ic-photo-preview-large').hide();
			$w(".ic-camera-view, #ic-camera-attach-btn").show();
			$w('#ic-camera-retake-btn').hide();
			$w('#ic-camera-save-btn').hide();
			if (stream) {
				$w("#ic-camera-capture-btn, #ic-camera-rotate-btn").show();
				applyRotation();
				updateFlipButton();
			}
		});
		
		$w('#ic-camera-close-btn').off('click').on('click', stopCamera);
		
		$w('#ic-camera-save-btn').off('click').on('click', function() {
			var dataUrl = $w('#ic-photo-preview-large').attr('src');
			state.selected_applicant.photo_data_url = dataUrl;
			$w('#ic-photo-thumbnail').attr('src', dataUrl);
			$w('#ic-photo-thumbnail-container').css('display', 'flex');
			stopCamera();
			update_and_save(); // Immediately save when photo is attached
		});
		
		$w('#ic-remove-photo').off('click').on('click', function(e) {
			e.stopPropagation();
			state.selected_applicant.photo_data_url = "";
			$w('#ic-photo-thumbnail').attr('src', '');
			$w('#ic-photo-thumbnail-container').hide();
			update_and_save();
		});

		$w('#ic-feedbacks-pill').off('click').on('click', function () {
			if (!state.selected_applicant) return;
			var count = parseInt($w('#ic-feedback-count').text()) || 0;
			if (count > 0) {
				frappe.set_route('List', 'Interview', { job_applicant: state.selected_applicant.name });
			} else {
				frappe.show_alert({ message: "No interviews yet for this candidate.", indicator: "orange" });
			}
		});

		$w('#ic-reject-btn').off('click').on('click', function () {
			if (!state.selected_applicant) {
				frappe.show_alert({ message: __("Select a candidate first"), indicator: "orange" });
				return;
			}
			if (still_loading()) return;
			if (state.locked) return locked_alert();
			const app = state.selected_applicant;
			update_status("Rejected").then(function () {
				if (state.selected_applicant === app) set_action_buttons("Rejected", false);
			});
		});
		$w('#ic-hold-btn').off('click').on('click', function () {
			if (!state.selected_applicant) {
				frappe.show_alert({ message: __("Select a candidate first"), indicator: "orange" });
				return;
			}
			if (still_loading()) return;
			if (state.locked) return locked_alert();
			const app = state.selected_applicant;
			update_status("Hold").then(function () {
				if (state.selected_applicant === app) set_action_buttons("Hold", false);
			});
		});
		$w('#ic-save-btn').off('click').on('click', function () {
			if (!state.selected_applicant) {
				frappe.show_alert({ message: __("Select a candidate first"), indicator: "orange" });
				return;
			}

			if (still_loading()) return;
			if (state.locked) return locked_alert();
			const app = state.selected_applicant;
			const missing = decision_blocker();
			if (missing) {
				frappe.msgprint({ title: __("Not ready to accept"), message: missing, indicator: "orange" });
				show_first_unrated();
				return;
			}

			let d = new frappe.ui.Dialog({
				title: __("Accept Candidate"),
				fields: [
					{
						fieldname: "info",
						fieldtype: "HTML",
						options: `<p>How would you like to proceed with <b>${esc(state.selected_applicant.applicant_name)}</b>?</p>`
					}
				],
				primary_action_label: __("Accept & Issue Job Offer"),
				primary_action: function () {
					d.hide();
					update_status("Accepted").then(function () {
						if (state.selected_applicant === app) set_action_buttons("Accepted", true);
						frappe.show_alert({
							message: __("Applicant Accepted. Magic Link sent to candidate."),
							indicator: "green"
						});
					});
				},
				secondary_action_label: __("Mark as Shortlisted"),
				secondary_action: function () {
					d.hide();
					update_status("Shortlisted");
				}
			});
			d.show();
		});
	}

	function show_first_unrated() {
		const index = state.scores.indexOf(0);
		if (index === -1) return;
		show_question(index);
		$w(".ic-question.current")[0].scrollIntoView({ block: "center" });
	}

	// Returns why the candidate cannot be accepted yet, or an empty string when they can.
	function decision_blocker() {
		if (!state.interview_round || !state.matrix.length) {
			return __("Choose an interview round with the + button and rate the candidate first.");
		}
		if (state.rated_by_others && !state.scores.some((score) => score > 0)) return "";
		const unrated = state.matrix.filter(function (q, i) { return !(state.scores[i] > 0); });
		if (unrated.length) {
			return __("Rate every question first. Still unrated: {0}", [unrated.map(function (q) { return esc(q.question); }).join(", ")]);
		}
		return "";
	}

	function update_and_save(delay_ms) {
		if (!state.selected_applicant || state.locked || state.loading) return;
		
		// CALCULATE WEIGHTED SCORE
		// Formula: Sum of ((Selected_Rate / 5) * Weight)
		var weighted_score_sum = 0;
		var total_weight = 0;
		
		for (var i = 0; i < state.matrix.length; i++) {
			var weight = state.matrix[i].weight || 0;
			var selected_rate = state.scores[i] || 0; // 0-5
			
			weighted_score_sum += (selected_rate / 5) * weight;
			total_weight += weight;
		}
		
		var percentage = 0;
		if (total_weight > 0) {
			percentage = Math.round((weighted_score_sum / total_weight) * 100);
		} else {
			// Fallback: If no weights are set, use simple average if scores exist
			var total = 0;
			var active_cols = 0;
			for (var j = 0; j < state.scores.length; j++) {
				if (state.scores[j] > 0) {
					total += state.scores[j];
					active_cols++;
				}
			}
			if (active_cols > 0) percentage = Math.round((total / (active_cols * 5)) * 100);
		}

		var status = state.selected_applicant.status;
		show_score(percentage);
		$w("#ic-score-pill").css({ "background": "#e0f2fe", "color": "#0369a1" });
		if (percentage > 0 && status === "Open") status = "Replied";

		if (saveTimeoutId !== null) clearTimeout(saveTimeoutId);
		
		pendingSaveFn = function() {
			return prepare_save(status, false);
		};

		saveTimeoutId = setTimeout(flush_pending_save, delay_ms || SAVE_DEBOUNCE_MS);
		show_save_status("saving");

		state.selected_applicant.interview_score = percentage;
		state.selected_applicant.status = status;

		// Refresh UI Pill
		var display_status = status;
		if (["Accepted", "Job Offer Issued", "Shortlisted", "Hired", "Rejected", "Hold"].indexOf(status) === -1) {
			display_status = (percentage > 0) ? "Scored" : "Not Scored";
		}
		var status_class = "status-not-scored";
		if (display_status === "Scored") status_class = "status-scored";
		if (display_status === "Rejected") status_class = "status-rejected";
		if (display_status === "Hold") status_class = "status-hold";
		if (["Accepted", "Job Offer Issued", "Shortlisted", "Hired"].indexOf(display_status) !== -1) status_class = "status-accepted";

		var $item = $w('.ic-item[data-name="' + state.selected_applicant.name + '"]');
		$item.find('.ic-item-right span:last').text(percentage);
		$item.find('.ic-status-pill').text(display_status)
			.removeClass('status-scored status-rejected status-hold status-accepted status-not-scored')
			.addClass(status_class);
	}

	function disable_action_buttons(active_id) {
		// First reset all buttons, then highlight only the active one
		enable_action_buttons();
		var $btn = $w('#' + active_id);
		$btn.addClass('active-state disabled');
		// Change text to past tense
		const labels = { "ic-reject-btn": __("Rejected"), "ic-hold-btn": __("On Hold"), "ic-save-btn": __("Accepted") };
		if (labels[active_id]) {
			$btn.find('.btn-text').text(labels[active_id]);
		}
	}

	function enable_action_buttons() {
		// Re-enable all buttons and restore original text
		$w('#ic-reject-btn, #ic-hold-btn, #ic-save-btn')
			.removeClass('disabled active-state');
		$w("#ic-reject-btn .btn-text").text(__("Reject"));
		$w("#ic-hold-btn .btn-text").text(__("Hold"));
		$w("#ic-save-btn .btn-text").text(__("Accept"));
	}
	// Captures the applicant, round and scores on screen now and returns the function that saves them.
	function prepare_save(status, is_decision, decision = {}) {
		const app = state.selected_applicant;
		const scores_detail = state.matrix.map((q, i) => ({ question: q.question, score: state.scores[i] || 0 }));
		const args = {
			applicant: app.name,
			remarks: $w("#ic-remarks").val(),
			status: status,
			scores_detail: JSON.stringify(scores_detail),
			interview_round: state.interview_round || "",
			height: $w("#ic-height").val() || "",
			is_decision: is_decision ? 1 : 0
		};
		const payload = JSON.stringify(args);
		const key = save_key(app.name, args.interview_round);
		// The photo belongs to this save only, so a save queued behind it does not upload it again
		const photo_data = app.photo_data_url || "";
		app.photo_data_url = "";
		show_save_status("saving");

		const save = () => new Promise((resolve, reject) => {
			const on_saved = (r) => {
				state.last_saved_payload = payload;
				state.failed_saves.delete(key);
				if (app.photo_data_url === photo_data) app.photo_data_url = "";
				if (r && r.message && r.message.score !== undefined) {
					app.interview_score = r.message.score;
					$w(`.ic-item[data-name="${app.name}"] .ic-item-right span:last`).text(r.message.score);
				}
				if (decision.on_saved) decision.on_saved();
				show_save_status(state.queued_saves > 1 || pendingSaveFn ? "saving" : "saved");
				resolve(r);
			};
			if (!photo_data && payload === state.last_saved_payload) return on_saved();

			let is_done = false;
			const on_failed = () => {
				if (is_done) return;
				is_done = true;
				app.photo_data_url = app.photo_data_url || photo_data;
				if (decision.on_failed) decision.on_failed();
				// The server may have saved before the reply was lost, so nothing counts as saved
				state.last_saved_payload = null;
				state.failed_saves.set(key, { app, save, repeat_decision: decision.repeat });
				show_save_status("failed");
				reject(new Error("save failed"));
			};
			show_save_status("saving");
			// Frappe skips the error callback when the session has ended or the browser is offline
			frappe.call({
				method: "one_fm.one_fm.page.interview_console.interview_console.save_interview_data",
				args: { ...args, photo_data: photo_data },
				callback: (r) => {
					is_done = true;
					on_saved(r);
					if (state.selected_applicant === app) refresh_counts(app.name);
				}
			}).then(on_failed, on_failed);
		});
		return save;
	}

	function refresh_counts(applicant_name) {
		frappe.call({
			method: "one_fm.one_fm.page.interview_console.interview_console.get_applicant_data",
			args: { applicant: applicant_name },
			callback: function (r) {
				if (!state.selected_applicant || state.selected_applicant.name !== applicant_name || !r.message) return;
				if (r.message.interview_count !== undefined) $w("#ic-feedback-count").text(r.message.interview_count);
				if (r.message.photo_count !== undefined) $w("#ic-photo-count").text(r.message.photo_count);
				$w("#ic-job-offers-count").text(r.message.job_offers || 0);
			}
		});
	}

	// Saves a decision and resolves only once the server has accepted it.
	function update_status(status) {
		if (!state.selected_applicant) return Promise.reject(new Error("no applicant"));
		const app = state.selected_applicant;

		return new Promise((resolve) => {
			const decide = () => {
				// Cancel any pending debounced save to prevent it from overwriting this hard save in the future
				cancel_pending_save();
				const previous_status = app.status;
				app.status = status;
				run_serialized_save(prepare_save(status, true, {
					repeat: decide,
					on_failed: () => { app.status = previous_status; },
					on_saved: () => {
						app.status = status;
						show_decision(app, status);
						resolve();
					}
				}));
			};
			decide();
		});
	}

	function show_decision(app, status) {
		const status_class = { Rejected: "status-rejected", Hold: "status-hold" }[status] || "status-accepted";
		const indicator = { Rejected: "red", Hold: "orange" }[status] || "green";
		$w(`.ic-item[data-name="${app.name}"] .ic-status-pill`).text(status)
			.removeClass("status-scored status-rejected status-hold status-accepted status-not-scored")
			.addClass(status_class);
		frappe.show_alert({ message: __("Status updated to {0}", [status]), indicator: indicator });
	}

	init();
}
