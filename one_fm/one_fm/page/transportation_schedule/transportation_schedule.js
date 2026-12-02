// ── Baseline leg timings ──────────────────────────────────────────
// Every modal that asks for a drive seeds these, and the server's own
// DEFAULT_TRANSIT_MINUTES matches, so the itinerary a modal prints is the one the
// blocks get drawn from. A stop chained without minutes used to arrive at 30/0.
const DEFAULT_TRANSIT_MIN = 15;
const DEFAULT_BUFFER_MIN = 5;

// A leg that actually drives somewhere is never stored as nothing (AC3). This is a
// floor on what is SAVED, not a default nobody chose: the Trip Builder still refuses
// to confirm a blank drive ("Every drive needs its minutes"), so all this catches is a
// leg that reached the canvas at 0 anyway — which would otherwise reach the manifest
// as an instantaneous drive. A stop with nowhere onward legitimately carries none.
const MIN_LEG_TRANSIT_MIN = 1;

// ── Search text normalising ─────────────────────────────────────────────────────
// Stored names carry doubled, leading and trailing spaces ("Samir  Basnet"), so a
// filter has to flatten BOTH the typed query and the stored text before comparing.
// test_search_normalize.js reads this helper out of the file by these two banners.
function normalizeSearchText(s) {
    return String(s || "").toLowerCase().replace(/\s+/g, " ").trim();
}
// ── End search text normalising ─────────────────────────────────────────────────

// ── Traceability matrix filter ──────────────────────────────────────────────
// The pure predicate behind the Employee Traceability Matrix drawer. Date is not
// tested here: it is a server-side argument (the rows are fetched for that day).
// test_matrix_filter.js reads this block out of the file by these two banners and
// needs normalizeSearchText above, so keep it free of anything else.
const MATRIX_LIVE_OUT = 'Live-Out';

function matrixMatches(row, filters) {
    const r = row || {};
    const f = filters || {};
    if (f.issuesOnly && r.status !== 'Missing' && r.status !== 'Stale') return false;
    // Shift is typed: a picked shift name matches exactly, partial text matches anywhere.
    const shift = normalizeSearchText(f.shift);
    if (shift) {
        const rostered = normalizeSearchText(r.roster_shift);
        if (f.shiftExact ? rostered !== shift : !rostered.includes(shift)) return false;
    }
    if (f.accommodation && (r.camp || MATRIX_LIVE_OUT) !== f.accommodation) return false;
    if (f.project && r.project !== f.project) return false;
    const q = normalizeSearchText(f.q);
    if (!q) return true;
    return [
        r.name, r.id, r.designation, r.operations_role,
        r.reliever_name, r.relieving_employee_name,
        r.is_reliever ? 'reliever' : ''
    ].some(v => normalizeSearchText(v).includes(q));
}
// ── End traceability matrix filter ──────────────────────────────────────────

// ── Matrix card summary ─────────────────────────────────────────────────────
// What the Manage Card dialog reports for the ticked riders on the chosen legs.
// test_matrix_filter.js reads this block out of the file by these two banners.
function matrixCardSummary(riders, ticked, legs) {
    const onLegs = (riders || []).filter(r => (r.legs || []).some(l => legs.includes(l)));
    const going = onLegs.filter(r => ticked.has(r.id));
    return {
        employees: going.map(r => r.id),
        removing: going.length,
        staying: onLegs.length - going.length,
        seatsFreed: going.reduce((n, r) => n + r.legs.filter(l => legs.includes(l)).length, 0),
        activeLeaving: going.filter(r => !r.stale).length,
        allTicked: onLegs.length > 0 && going.length === onLegs.length,
    };
}
// ── End matrix card summary ─────────────────────────────────────────────────

// Reasons offered when a rider is removed from a card or a card is cancelled.
const MATRIX_REMOVAL_REASONS = [
    'Checked out of accommodation', 'Resigned / Left', 'On leave', 'Moved to another card', 'Other',
];

// ── Grid navigation ──────────────────────────────────────────────────────────────
// The pure arithmetic behind the floating navigation pad. test_grid_navigation.js
// reads this block out of the file by these two banners, so keep it free of anything
// else. All times are epoch milliseconds.
const NAV_HOUR_MS = 3600000;

// Shift a window by frac x its own duration, clamped into [minMs, maxMs] WITHOUT
// changing the duration (the wheel refuses a pan that would cross a bound; this slides
// to the bound instead). A window wider than the range can only be the whole range.
function panWindow(startMs, endMs, minMs, maxMs, frac) {
    const dur = endMs - startMs;
    if (dur >= maxMs - minMs) return { start: minMs, end: maxMs };
    const start = Math.min(Math.max(startMs + frac * dur, minMs), maxMs - dur);
    return { start, end: start + dur };
}

// Where a vertical scroll of one screen lands. Going down: the last row top that is
// within one viewport ahead; going up: the first row top within one viewport behind.
// With nothing in reach it takes the nearest row in that direction, and at the first or
// last row it stays where it is.
function snapScrollTop(rowTops, scrollTop, viewport, dir) {
    const tops = rowTops.slice().sort((a, b) => a - b);
    if (dir > 0) {
        const ahead = tops.filter(t => t > scrollTop);
        if (!ahead.length) return scrollTop;
        const fit = ahead.filter(t => t <= scrollTop + viewport);
        return fit.length ? fit[fit.length - 1] : ahead[0];
    }
    const behind = tops.filter(t => t < scrollTop);
    if (!behind.length) return scrollTop;
    const fit = behind.filter(t => t >= scrollTop - viewport);
    return fit.length ? fit[0] : behind[behind.length - 1];
}

// The toolbar's Work window, 05:00-19:00 Kuwait. planStart is 21:00 Kuwait the evening
// before, so the day itself starts 3 h after it - the same anchor the plan load uses.
function workWindow(planStartMs) {
    const day = planStartMs + 3 * NAV_HOUR_MS;
    return { start: day + 5 * NAV_HOUR_MS, end: day + 19 * NAV_HOUR_MS };
}
// ── End grid navigation ──────────────────────────────────────────────────────────

// ── Card filter ──────────────────────────────────────────────────────────
// One predicate for the unassigned pool AND the schedule blocks, so the two always
// agree. test_card_filter.js reads this block out of the file by these two banners
// and needs normalizeSearchText above, so keep it free of anything else.
// f = { q, emp, shift, shiftExact, shiftStart, shiftEnd }; every set criterion must pass.
function cardMatchesFilters(card, f) {
    const c = card || {};
    const x = f || {};
    if (x.shiftStart && c.shift_start !== x.shiftStart) return false;
    if (x.shiftEnd && c.shift_end !== x.shiftEnd) return false;
    // A shift picked from the list is an exact name; half-typed text narrows by contains.
    const shift = String(x.shift || '').trim();
    if (shift) {
        const name = c.shift_name || '';
        if (x.shiftExact ? name !== shift
                         : !normalizeSearchText(name).includes(normalizeSearchText(shift))) return false;
    }
    // Both sides are flattened: a stored "Samir  Basnet" matches a typed "samir basnet".
    const emp = normalizeSearchText(x.emp);
    if (emp && !(c.employees || []).some(e =>
        normalizeSearchText(e && e.name).includes(emp))) return false;
    const q = normalizeSearchText(x.q);
    if (!q) return true;
    return [c.shift_name, c.site_location, c.accommodation, c.stop_location, c.direction]
        .some(v => normalizeSearchText(v).includes(q));
}

// A drawn block matches when any one of its cards (or their riders) matches.
function blockMatchesFilters(cards, f) {
    return (cards || []).some(c => cardMatchesFilters(c, f));
}
// ── End card filter ──────────────────────────────────────────────────────────

// ── Lane grouping ──────────────────────────────────────────────────────────
// The pure rule behind the "Group by" control on the timeline. mode '' keeps the
// lanes flat, in the order they arrive; 'location' buckets by the printed
// accommodation (falling back to the raw location) and 'type' by vehicle type. A
// blank (or the server's '—') bucket sorts last. Every vehicle lands in exactly one
// bucket, in its original order. test_lane_grouping.js reads this block out of the
// file by these two banners, so keep it free of anything else.
function groupLaneRows(vehicles, mode, tripsByVehicle) {
    const list = vehicles || [];
    const trips = tripsByVehicle || {};
    if (mode !== 'location' && mode !== 'type') {
        return list.map(vehicle => ({ type: 'lane', vehicle }));
    }
    const clean = (v) => {
        const s = String(v == null ? '' : v).trim();
        return s === '\u2014' ? '' : s;
    };
    const keyOf = (vehicle) => (mode === 'location'
        ? (clean(vehicle.accommodation) || clean(vehicle.location))
        : clean(vehicle.type));
    const blankName = mode === 'location' ? 'No location' : 'No vehicle type';

    const buckets = new Map();
    list.forEach(vehicle => {
        const key = keyOf(vehicle);
        if (!buckets.has(key)) buckets.set(key, []);
        buckets.get(key).push(vehicle);
    });
    const keys = Array.from(buckets.keys()).sort((a, b) => {
        if (a === '' || b === '') return a === b ? 0 : (a === '' ? 1 : -1);
        return a.localeCompare(b, undefined, { sensitivity: 'base', numeric: true });
    });

    const rows = [];
    keys.forEach(key => {
        const members = buckets.get(key);
        rows.push({
            type: 'group',
            key,
            name: key === '' ? blankName : key,
            vehicleCount: members.length,
            tripCount: members.reduce((n, v) => n + (trips[v.id] || 0), 0),
        });
        members.forEach(vehicle => rows.push({ type: 'lane', vehicle }));
    });
    return rows;
}
// ── End lane grouping ──────────────────────────────────────────────────────

frappe.pages['transportation-schedule'].on_page_load = function (wrapper) {
    injectRPLoadingStyles();
    $(wrapper).html(`
        <div id="rp-loading">
            <div id="rp-loading-spinner"></div>
            <div id="rp-loading-text">Loading Transportation Schedule...</div>
            <div id="rp-loading-sub">Fetching vehicles, shifts and employee data</div>
        </div>
    `);

    if (!document.querySelector('#vue3-cdn')) {
        // Load Material Symbols font
        if (!document.querySelector('#material-symbols-css')) {
            const link = document.createElement('link');
            link.id = 'material-symbols-css';
            link.rel = 'stylesheet';
            link.href = 'https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:opsz,wght,FILL,GRAD@20..48,100..700,0..1,-50..200';
            document.head.appendChild(link);
        }
        const s = document.createElement('script');
        s.id = 'vue3-cdn';
        // Pinned: an unpinned @3 costs a redirect on every cold load and can change under us.
        s.src = 'https://unpkg.com/vue@3.5.45/dist/vue.global.prod.js';
        s.onload = () => fetchRPData(wrapper);
        document.head.appendChild(s);
    } else {
        fetchRPData(wrapper);
    }
};

// The plan list and the active plan do not depend on the board data, so all three
// requests go out together and the app mounts with the results (no second round trip).
// A failed plan call resolves to null and mounted() falls back to loadSavedAssignments().
function fetchRPData(wrapper) {
    const base = 'one_fm.one_fm.page.transportation_schedule.transportation_schedule.';
    const call = (method, args) => new Promise(resolve => frappe.call({
        method: base + method, args, async: true,
        callback: r => resolve(r),
        error: () => resolve(null),
    }));
    const plans = call('get_route_plans');
    const active = call('load_assignments', { plan_name: '' });
    call('get_route_planner_data').then(r => {
        if (!r) return;
        if (!r.message || r.message.status === 'error') {
            frappe.msgprint(r.message ? r.message.message : __('Failed to load data'));
            return;
        }
        Promise.all([plans, active]).then(([p, a]) => mountRoutePlannerApp(wrapper, r.message, { plans: p, active: a }));
    });
}

// ── Vue App ───────────────────────────────────────────────────────────────────

function mountRoutePlannerApp(wrapper, data, preloaded) {
    injectRPVueTemplate();
    injectRPStyles();
    $(wrapper).html('<div id="rp-app"></div>');

    Vue.createApp({
        template: '#rp-vue-template',

        // ── State ──────────────────────────────────────────────────────────
        data() {
            const planStart = new Date(data.global_start);
            const planEnd = new Date(data.global_end);

            // Smart initial zoom: show working-hours window
            // planStart is midnight-3h local, so +6h = 03:00 local, +20h = 17:00 local
            const h03utc = new Date(planStart.getTime() + (6 * 3600000));
            const h17utc = new Date(h03utc.getTime() + (14 * 3600000));
            const initStart = new Date(Math.max(planStart.getTime(), h03utc.getTime() - 3600000));
            const initEnd = new Date(Math.min(planEnd.getTime(), h17utc.getTime() + 3600000));

            return {
                planData: data,
                // swimItems: { id, cardId, vehicleId, direction, start, end, headcount, conflict }
                swimItems: [],
                // Minutes for the legs no card is filed against - the drive out of each
                // accommodation - as { tripId: { camp: {transit_minutes, buffer_minutes} } }.
                // Keyed by the camp rather than the stop index: adding a card renumbers
                // the stops, and the camp leg must keep what was typed against it.
                legTimings: {},
                assignedCards: new Set(),   // reactive Set<cardId>
                windowStart: initStart,
                windowEnd: initEnd,
                planStart,
                planEnd,
                svgWidth: 800,         // updated by ResizeObserver
                rowHeight: 120,
                selectedItem: null,        // highlighted swim block
                // Stops ticked in the RHS drawer for a multi-stop removal.
                // Reactive Set, like assignedCards: Vue 3 tracks add/delete on one.
                selectedStopIds: new Set(),
                draggingCard: null,        // card being dragged from pool
                isDraggingBlock: false,       // block being moved on lane
                navIdle: false,               // navigation pad faded after 2 s without movement
                lanesScrollTop: 0,            // #rp-lanes-area scrollTop, for the edge flags
                lanesScrollMax: 0,            // scrollHeight - clientHeight
                selectedPoolCard: null,    // mobile: tap-to-select card for assignment
                searchQuery: '',
                shiftStartFilter: '',         // WI-001683: selected shift start time, '' = all
                // the other three of the five filters. All AND together.
                employeeQuery: '',            // partial, case-insensitive, over the riders
                shiftFilter: '',              // Operation Shift, typed or picked
                shiftEndFilter: '',           // selected shift end time, '' = all
                // What the three text boxes held 300 ms after typing stopped. The
                // filters read these, so typing does not re-filter on every key.
                appliedText: { q: '', emp: '', shift: '' },
                collapsedGroups: {},          // { [accommodation]: boolean }
                // Timeline "Group by": '' (None), 'location' or 'type'. Deliberately not
                // persisted, so every load starts flat.
                laneGroupBy: '',
                canSave: false,
                isGenerating: false,          // shipment generation in progress
                stopDragSourceIndex: null,  // drag-reorder: source stop index
                stopDragOverIndex: null,    // drag-reorder: hovered stop index
                // 'detailed' shows each stop in full; 'compact' reduces it to one line
                // so a long run can be reordered without scrolling. Shared across
                // selections, so the toggle has to stay reachable on every run.
                stopViewMode: 'detailed',

                // ── Drag tooltip (5-min snap) ──
                dragTooltip: null,          // { x, y, timeLabel } — floating HH:MM tooltip during block drag

                // ── Multi-stop hover popup ──
                hoverPopup: null,           // { x, y, groups:[{seq, accommodation, pax}] } — stop-sequence pax summary

                // ── Plan management ──
                currentPlan: null,        // { name, title, status, effective_from, effective_until }
                planList: [],           // all available plans
                planLoading: false,
                saveState: '',          // "Saving…" / "Saved HH:MM" beside the plan selector

                // ── Theme ──
                isDark: localStorage.getItem('transportation-schedule-theme') === 'dark',

                // ── Employee Traceability Matrix (read-only drawer) ──
                matrixOpen: false,
                matrixLoading: false,
                matrixRows: [],             // rows from get_traceability_matrix
                matrixSyncedAt: '',         // server synced_at string
                matrixSyncedMs: 0,          // browser clock at load; server time may be another timezone
                matrixNow: Date.now(),      // ticked every 30s while the drawer is open
                matrixFilters: {
                    date: frappe.datetime.get_today(),
                    shift: '',
                    accommodation: '',
                    project: '',
                    q: '',
                    issuesOnly: false,
                },
            };
        },

        // ── Computed ───────────────────────────────────────────────────────
        computed: {
            windowDurationMs() {
                return this.windowEnd - this.windowStart;
            },

            // Navigation pad: a button is off when the grid is already at that edge.
            navAtLeft() {
                return this.windowStart.getTime() <= this.planStart.getTime();
            },
            navAtRight() {
                return this.windowEnd.getTime() >= this.planEnd.getTime();
            },
            navAtTop() {
                return this.lanesScrollTop <= 0;
            },
            navAtBottom() {
                return this.lanesScrollTop >= this.lanesScrollMax - 1;
            },
            // Centre with nothing selected goes to the Work window start and the first lane.
            navAtHome() {
                if (this.selectedItem) return false;
                const dur = this.windowEnd.getTime() - this.windowStart.getTime();
                const w = workWindow(this.planStart.getTime());
                const home = panWindow(w.start, w.start + dur,
                    this.planStart.getTime(), this.planEnd.getTime(), 0).start;
                return Math.abs(this.windowStart.getTime() - home) < 1000 && this.lanesScrollTop <= 0;
            },

            // Vehicle ids whose lane is held by an active multi-day lock today —
            // used to grey the lane and warn the dispatcher (TR-8). Only spans of
            // more than one day (lockTo > lockFrom) count as a block-out.
            lockedLaneIds() {
                const todayStr = frappe.datetime.get_today();
                const ids = new Set();
                this.swimItems.forEach(i => {
                    if (!(i.lockFrom && i.lockTo && i.lockTo > i.lockFrom)) return;
                    if (i.lockFrom <= todayStr && todayStr <= i.lockTo) ids.add(i.vehicleId);
                });
                return ids;
            },

            // Vehicle id -> earliest UPCOMING multi-day lock start date. A future
            // reservation is saved but not yet active today, so the lane shows a
            // "reserved from <date>" badge even though the block itself is still
            // hidden (TR-8). Locks active today (lockedLaneIds) take precedence.
            upcomingLockByVehicle() {
                const todayStr = frappe.datetime.get_today();
                const map = {};
                this.swimItems.forEach(i => {
                    if (!(i.lockFrom && i.lockTo && i.lockTo > i.lockFrom)) return;
                    const from = String(i.lockFrom).slice(0, 10);
                    const to = String(i.lockTo).slice(0, 10);
                    if (to < todayStr) return;      // expired
                    if (from <= todayStr) return;   // active today, not "upcoming"
                    if (!map[i.vehicleId] || from < map[i.vehicleId]) map[i.vehicleId] = from;
                });
                return map;
            },

            // The five filters, ANDed. Each one narrows what the ones
            // before it left, so a dispatcher can say "this shift, this person, ending at
            // 11:00" and get the cards that satisfy all three rather than any of them.
            filteredPoolCards() {
                return this.unassignedPoolCards.filter(c => cardMatchesFilters(c, this.activeFilters));
            },

            // The one filter object the pool and the schedule blocks both read: the
            // debounced text plus the two time selects, which stay immediate.
            activeFilters() {
                const t = this.appliedText;
                const shift = t.shift.trim();
                return {
                    q: t.q, emp: t.emp, shift,
                    // Picked from the list = exact; half-typed = contains.
                    shiftExact: !!shift && this.poolShiftOptions.includes(shift),
                    shiftStart: this.shiftStartFilter,
                    shiftEnd: this.shiftEndFilter,
                };
            },

            // Which drawn blocks match, keyed like the template :key. A block is one
            // drawn block, so a chained trip counts once however many stops it has.
            blockFilter() {
                const f = this.activeFilters;
                const active = this.anyPoolFilterActive;
                const matched = new Set();
                let total = 0;
                const byVehicle = this.mergedItemsByVehicle;
                Object.keys(byVehicle).forEach(vid => byVehicle[vid].forEach(entry => {
                    total++;
                    if (!active) return;
                    const cards = entry.type === 'merged'
                        ? entry.stops.map(s => this.bcard(s))
                        : [this.bcard(entry.item)];
                    if (blockMatchesFilters(cards, f)) matched.add(this.blockKey(entry));
                }));
                return { active, matched, total, count: active ? matched.size : total };
            },

            blockCountLabel() {
                return __('{0} of {1} blocks', [this.blockFilter.count, this.blockFilter.total]);
            },

            poolCountLabel() {
                const n = this.filteredPoolCards.length;
                return this.anyPoolFilterActive
                    ? __('{0} of {1}', [n, this.unassignedPoolCards.length])
                    : __('{0} cards', [n]);
            },

            // Every card still in the pool, ignoring the filters - what "X of Y" counts
            // against, and what the option lists are built from so they do not collapse
            // to whatever is already selected.
            unassignedPoolCards() {
                return this.planData.shipment_cards.filter(c => !this.assignedCards.has(c.id));
            },

            // AC2: every shift on any card, placed or not, so a shift that exists only
            // on scheduled blocks can be picked and filtered exactly.
            poolShiftOptions() {
                return [...new Set(
                    this.planData.shipment_cards.map(c => c.shift_name).filter(Boolean)
                )].sort();
            },

            // AC4: the distinct shift END times, same rule as the start list.
            poolShiftEndOptions() {
                const times = new Map();
                this.unassignedPoolCards.forEach(c => {
                    if (!c.shift_end) return;
                    if (!times.has(c.shift_end)) times.set(c.shift_end, this.fmtTime(c.shift_end));
                });
                return [...times.entries()]
                    .sort((a, b) => new Date(a[0]) - new Date(b[0]))
                    .map(([value, label]) => ({ value, label }));
            },

            // ── Employee Traceability Matrix ──
            canSeeMatrix() {
                return frappe.user.has_role(['Transportation Supervisor', 'Transportation Manager', 'System Manager']);
            },

            matrixFiltered() {
                const filters = Object.assign({}, this.matrixFilters, {
                    shiftExact: this.matrixShiftOptions.includes(this.matrixFilters.shift)
                });
                return this.matrixRows.filter(r => matrixMatches(r, filters));
            },

            matrixBadge() {
                return this.matrixFiltered.length + '/' + this.matrixRows.length;
            },

            matrixStaleRows() {
                return this.matrixRows.filter(r => r.status === 'Stale');
            },

            matrixDataGaps() {
                return this.matrixRows.filter(r => r.status === 'Stale' || r.status === 'Missing').length;
            },

            matrixEligible() {
                return this.matrixRows.filter(r => ['Assigned', 'Pool', 'Missing'].includes(r.status)).length;
            },

            matrixSyncedLabel() {
                if (!this.matrixSyncedMs) return __('Not synced yet');
                const mins = Math.floor(Math.max(0, this.matrixNow - this.matrixSyncedMs) / 60000);
                if (mins < 1) return __('Synced just now');
                if (mins < 60) return __('Synced {0}m ago', [mins]);
                if (mins < 1440) return __('Synced {0}h ago', [Math.floor(mins / 60)]);
                return __('Synced {0}d ago', [Math.floor(mins / 1440)]);
            },

            matrixShiftOptions() {
                return [...new Set(this.matrixRows.map(r => r.roster_shift).filter(Boolean))].sort();
            },

            matrixAccommodationOptions() {
                const camps = new Set(this.matrixRows.map(r => r.camp || MATRIX_LIVE_OUT));
                return [...camps].sort();
            },

            matrixProjectOptions() {
                return [...new Set(this.matrixRows.map(r => r.project).filter(Boolean))].sort();
            },

            anyPoolFilterActive() {
                const f = this.activeFilters;
                return !!(normalizeSearchText(f.q) || normalizeSearchText(f.emp) || f.shift
                          || f.shiftStart || f.shiftEnd);
            },

            poolShiftStartOptions() {
                // the distinct shift start times available to filter on.
                // Derived from every unassigned card, ignoring the active filters, so the
                // list stays stable instead of collapsing to the one already selected.
                const times = new Map();
                this.unassignedPoolCards.forEach(c => {
                    if (!c.shift_start) return;
                    if (!times.has(c.shift_start)) times.set(c.shift_start, this.fmtTime(c.shift_start));
                });

                return [...times.entries()]
                    .sort((a, b) => new Date(a[0]) - new Date(b[0]))
                    .map(([value, label]) => ({ value, label }));
            },

            // how much of today's demand is placed, and how much is left.
            // Counted over every card rather than the filtered pool, because this is
            // scheduling progress - it must not move because somebody typed in the
            // search box. The sidebar keeps its own filtered count next to the title.
            totalCardsPlanned() {
                return this.assignedCards.size;
            },

            totalCardsRemaining() {
                return this.planData.shipment_cards.filter(c => !this.assignedCards.has(c.id)).length;
            },

            allCardsPlanned() {
                return this.totalCardsPlanned > 0 && this.totalCardsRemaining === 0;
            },

            poolGroups() {
                const map = {};
                this.filteredPoolCards.forEach(c => {
                    if (!map[c.accommodation]) map[c.accommodation] = [];
                    map[c.accommodation].push(c);
                });
                return Object.entries(map).map(([acc, cards]) => ({ acc, cards }));
            },

            axisTicks() {
                // Adaptive tick step based on zoom level
                const durationH = this.windowDurationMs / 3600000;
                let stepMs, labelEvery;
                if (durationH <= 4) {
                    stepMs = 15 * 60 * 1000;   // 15 min ticks
                    labelEvery = 1;             // label every tick
                } else if (durationH <= 10) {
                    stepMs = 30 * 60 * 1000;   // 30 min ticks
                    labelEvery = 1;             // label every tick
                } else if (durationH <= 18) {
                    stepMs = 30 * 60 * 1000;   // 30 min ticks
                    labelEvery = 2;             // label every hour
                } else {
                    stepMs = 60 * 60 * 1000;   // 1 h ticks
                    labelEvery = 1;             // label every tick
                }

                const origin = new Date(Math.ceil(this.windowStart.getTime() / stepMs) * stepMs);
                const ticks = [];
                let t = new Date(origin);
                let idx = 0;
                while (t <= this.windowEnd) {
                    const x = this.timeToX(t);
                    if (x >= -1 && x <= this.svgWidth + 1) {
                        const isMajor = t.getMinutes() === 0;
                        const showLabel = (idx % labelEvery === 0);
                        ticks.push({
                            key: t.getTime(),
                            x,
                            isMajor,
                            label: showLabel ? this.fmtTime(t) : null
                        });
                    }
                    t = new Date(t.getTime() + stepMs);
                    idx++;
                }
                return ticks;
            },

            itemsByVehicle() {
                const map = {};
                this.planData.vehicles.forEach(v => { map[v.id] = []; });
                // Only render items live today — future-dated placements wait for
                // their start date, lapsed ones drop off (TR-8).
                this.swimItems.forEach(item => {
                    if (!this._liveToday(item)) return;
                    if (map[item.vehicleId] !== undefined) map[item.vehicleId].push(item);
                });

                // ── Google Calendar-style overlap layout ──
                // For each vehicle, compute column positions so overlapping
                // blocks display side-by-side instead of on top of each other.
                Object.keys(map).forEach(vid => {
                    const items = map[vid];
                    if (items.length <= 1) {
                        items.forEach(i => { i._col = 0; i._totalCols = 1; });
                        return;
                    }

                    // Sort by start time, then by end time descending
                    items.sort((a, b) => {
                        const d = new Date(a.start) - new Date(b.start);
                        return d !== 0 ? d : new Date(b.end) - new Date(a.end);
                    });

                    // Assign columns using a greedy interval packing algorithm
                    const columns = []; // each column is an array of items
                    items.forEach(item => {
                        const iS = new Date(item.start).getTime();
                        // Find first column where item doesn't overlap
                        let placed = false;
                        for (let c = 0; c < columns.length; c++) {
                            const lastInCol = columns[c][columns[c].length - 1];
                            if (new Date(lastInCol.end).getTime() <= iS) {
                                columns[c].push(item);
                                item._col = c;
                                placed = true;
                                break;
                            }
                        }
                        if (!placed) {
                            item._col = columns.length;
                            columns.push([item]);
                        }
                    });

                    // For each overlap cluster, set _totalCols to the max columns
                    // needed within that cluster (not the global max)
                    // Use a sweep to find connected overlap groups
                    const groups = [];
                    let group = [items[0]];
                    let groupEnd = new Date(items[0].end).getTime();

                    for (let i = 1; i < items.length; i++) {
                        const iS = new Date(items[i].start).getTime();
                        if (iS < groupEnd) {
                            // Overlaps with current group
                            group.push(items[i]);
                            groupEnd = Math.max(groupEnd, new Date(items[i].end).getTime());
                        } else {
                            groups.push(group);
                            group = [items[i]];
                            groupEnd = new Date(items[i].end).getTime();
                        }
                    }
                    groups.push(group);

                    // Set _totalCols per group
                    groups.forEach(g => {
                        const maxCol = Math.max(...g.map(i => i._col)) + 1;
                        g.forEach(i => { i._totalCols = maxCol; });
                    });
                });

                return map;
            },

            // Lane rows for the timeline: the vehicles in order, or - with a Group by
            // chosen - each group's header followed by its lanes. laneIndex counts
            // lanes only, so the alternate striping ignores the headers.
            laneRows() {
                const tripsByVehicle = {};
                const merged = this.mergedItemsByVehicle;
                Object.keys(merged).forEach(vid => { tripsByVehicle[vid] = merged[vid].length; });
                let laneIndex = 0;
                return groupLaneRows(this.planData.vehicles, this.laneGroupBy, tripsByVehicle)
                    .map(row => (row.type === 'lane' ? { ...row, laneIndex: laneIndex++ } : row));
            },

            // Merged view: trip-chained items render as a single visual block
            mergedItemsByVehicle() {
                const raw = this.itemsByVehicle;
                const merged = {};

                Object.keys(raw).forEach(vid => {
                    const items = raw[vid];
                    const entries = [];
                    const tripGroups = {};

                    items.forEach(item => {
                        if (item.tripId) {
                            if (!tripGroups[item.tripId]) tripGroups[item.tripId] = [];
                            tripGroups[item.tripId].push(item);
                        } else {
                            entries.push({
                                type: 'single', item,
                                // Time span for layout calculation
                                _layoutStart: new Date(item.start).getTime(),
                                _layoutEnd: new Date(item.end).getTime(),
                            });
                        }
                    });

                    // Build merged blocks for each trip group
                    Object.keys(tripGroups).forEach(tripId => {
                        const stops = this._inRunOrder(tripGroups[tripId]);
                        const firstItem = stops[0];
                        const totalHC = stops.reduce((sum, s) => sum + (s.headcount || 0), 0);
                        // The run's extent, over ALL its stops rather than the first and
                        // last by stop number. After the day-rebase a stop can sit a few
                        // minutes before stop one - its leg was re-timed after it was
                        // dropped, and the rebase keeps it where it is rather than
                        // flinging it a day forward - so reading the two ends off the
                        // numbering gave the block a negative width and drew it as the
                        // 8px minimum.
                        const spanStart = new Date(Math.min(
                            ...stops.map(s => new Date(s.start).getTime())));
                        const spanEnd = new Date(Math.max(
                            ...stops.map(s => new Date(s.end).getTime())));

                        // The run's own two ends, not its first and last CARD. The bus
                        // leaves the camp before any block starts and gets back after the
                        // last one finishes, and no card is filed against either leg - so
                        // the block used to begin at the first site, an hour after the bus
                        // actually left, while the drawer header read the departure the
                        // dispatcher stated. Both now read the same run (AC2, AC4).
                        //
                        // These two stamps are only comparable with the blocks because the
                        // plan load rebases them onto this run's own day, exactly as it
                        // does the stops: their DATE half is a lock lifespan, not the day
                        // the bus runs. And they are clamped, so a stored leg timing can
                        // widen the block but never shrink it below the stops it holds.
                        const held = this._legEdges(tripId, spanStart.getTime(), spanEnd.getTime());
                        const runStart = new Date(Math.min(
                            held.departure ?? Infinity, spanStart.getTime()));
                        const runEnd = new Date(Math.max(
                            held.arrival ?? -Infinity, spanEnd.getTime()));

                        const stopLabels = stops.map(s => {
                            const card = this.planData.shipment_cards.find(c => c.id === s.cardId);
                            return card ? card.site_location : (s._stopLocation || s._site || s.cardId);
                        });

                        entries.push({
                            type: 'merged',
                            tripId,
                            tripName: stops.find(s => s.tripName)?.tripName || null,
                            direction: this.runDirection(stops),
                            start: runStart,
                            end: runEnd,
                            // The most aboard at once, which is what the bus is held
                            // to - the same walk the lane colour and the save use.
                            // The sum of every stop's riders is kept apart, for the
                            // tooltip only.
                            headcount: this.tripOccupancy({
                                direction: this.runDirection(stops),
                                headcount: totalHC,
                                stops,
                            }),
                            riders: totalHC,
                            stopLabels,
                            stops,
                            conflict: stops.some(s => s.conflict),
                            overcapacity: stops.some(s => s.overcapacity),
                            primaryItem: firstItem,
                            // Time span for layout calculation
                            _layoutStart: new Date(runStart).getTime(),
                            _layoutEnd: new Date(runEnd).getTime(),
                        });
                    });

                    // ── Recalculate overlap columns on merged entries ──
                    if (entries.length <= 1) {
                        entries.forEach(e => { e._col = 0; e._totalCols = 1; });
                    } else {
                        // Sort by start time, then by end time descending
                        entries.sort((a, b) => {
                            const d = a._layoutStart - b._layoutStart;
                            return d !== 0 ? d : b._layoutEnd - a._layoutEnd;
                        });

                        // Greedy column packing
                        const columns = [];
                        entries.forEach(entry => {
                            let placed = false;
                            for (let c = 0; c < columns.length; c++) {
                                const last = columns[c][columns[c].length - 1];
                                if (last._layoutEnd <= entry._layoutStart) {
                                    columns[c].push(entry);
                                    entry._col = c;
                                    placed = true;
                                    break;
                                }
                            }
                            if (!placed) {
                                entry._col = columns.length;
                                columns.push([entry]);
                            }
                        });

                        // Sweep to find connected overlap groups
                        const groups = [];
                        let group = [entries[0]];
                        let groupEnd = entries[0]._layoutEnd;

                        for (let i = 1; i < entries.length; i++) {
                            if (entries[i]._layoutStart < groupEnd) {
                                group.push(entries[i]);
                                groupEnd = Math.max(groupEnd, entries[i]._layoutEnd);
                            } else {
                                groups.push(group);
                                group = [entries[i]];
                                groupEnd = entries[i]._layoutEnd;
                            }
                        }
                        groups.push(group);

                        // Set _totalCols per overlap group
                        groups.forEach(g => {
                            const maxCol = Math.max(...g.map(e => e._col)) + 1;
                            g.forEach(e => { e._totalCols = maxCol; });
                        });
                    }

                    merged[vid] = entries;
                });

                return merged;
            },

            selectedCard() {
                if (!this.selectedItem) return null;
                const found = this.planData.shipment_cards.find(c => c.id === this.selectedItem.cardId);
                if (found) return found;
                // Fallback: build a synthetic card from saved metadata on the swim item
                // This allows the detail panel to open for loaded plans even when
                // the underlying employee/shift data has changed since the plan was saved.
                const item = this.selectedItem;
                if (item._site || item._shift || item._accommodation || item._stopLocation) {
                    // Fuzzy-match: find a current card with same accommodation + stop + direction + shift
                    const fuzzy = this.planData.shipment_cards.find(c =>
                        c.accommodation === item._accommodation &&
                        c.stop_location === item._stopLocation &&
                        c.direction === (item.direction || 'OUTBOUND') &&
                        (!item._shift || c.shift_name === item._shift)
                    );
                    return {
                        id: item.cardId,
                        site: item._site || '',
                        site_location: item._stopLocation || item._site || 'Unknown Site',
                        shift_name: fuzzy ? fuzzy.shift_name : (item._shift || '\u2014'),
                        accommodation: item._accommodation || '\u2014',
                        stop_location: item._stopLocation || '\u2014',
                        headcount: fuzzy ? fuzzy.headcount : (item.headcount || 0),
                        employees: fuzzy ? fuzzy.employees : [],
                        direction: item.direction || 'OUTBOUND',
                        shift_start: fuzzy ? fuzzy.shift_start : null,
                        shift_end: fuzzy ? fuzzy.shift_end : null,
                        type: fuzzy ? fuzzy.type : 'LOADED',
                    };
                }
                return null;
            },

            // All stops in the selected trip chain (empty if not a trip)
            // The run's own two ends. The bus leaves the camp before any block starts and
            // gets back after the last one finishes, so reading the blocks reported a
            // journey shorter than the one being driven at both ends.
            selectedTripLegs() {
                const tripId = this.selectedItem && this.selectedItem.tripId;
                return (tripId && (this.legTimings || {})[tripId]) || {};
            },

            // The ticked stops that belong to the run the drawer is SHOWING.
            // Scoping it here rather than reading selectedStopIds directly is what stops
            // a tick left behind on another trip being swept up by a removal made on
            // this one - and it keeps the button's count and its action in step by
            // construction.
            checkedStopIds() {
                return this.selectedTripStops
                    .filter(s => this.selectedStopIds.has(s.item.id))
                    .map(s => s.item.id);
            },

            selectedTripStops() {
                if (!this.selectedItem || !this.selectedItem.tripId) return [];
                const tripId = this.selectedItem.tripId;
                const self = this;
                // In the order the bus drives it - one definition, shared with the Trip
                // Builder and the seat walk so the drawer cannot list a run in an order
                // the rest of the board disagrees with.
                return this._inRunOrder(this.swimItems.filter(i => i.tripId === tripId))
                    .map((item, idx) => {
                        let card = self.planData.shipment_cards.find(c => c.id === item.cardId);
                        if (!card && (item._site || item._shift || item._accommodation || item._stopLocation)) {
                            // Fuzzy-match for trip stops too
                            const fuzzy = self.planData.shipment_cards.find(c =>
                                c.accommodation === item._accommodation &&
                                c.stop_location === item._stopLocation &&
                                c.direction === (item.direction || 'OUTBOUND') &&
                                (!item._shift || c.shift_name === item._shift)
                            );
                            card = {
                                id: item.cardId,
                                site_location: item._stopLocation || item._site || 'Unknown Site',
                                shift_name: fuzzy ? fuzzy.shift_name : (item._shift || '\u2014'),
                                accommodation: item._accommodation || '\u2014',
                                stop_location: item._stopLocation || '\u2014',
                                headcount: fuzzy ? fuzzy.headcount : (item.headcount || 0),
                                employees: fuzzy ? fuzzy.employees : [],
                            };
                        }
                        return { item, card: card || {}, stopNum: idx + 1 };
                    });
            },
            selectedTripStopsByCamp() {
                // Group the trip's stops by their pickup accommodation camp, in the
                // order each camp first appears. The detail panel renders one camp
                // banner followed by only the stops that belong to it, so a chained
                // trip spanning several camps reads camp-by-camp. stopNum is carried
                // through unchanged so drag-reorder still keys off the global index.
                const groups = [];
                const index = {};
                for (const stop of this.selectedTripStops) {
                    const acc = (stop.card && stop.card.accommodation)
                        ? stop.card.accommodation : '—';
                    if (!(acc in index)) {
                        index[acc] = groups.length;
                        groups.push({ accommodation: acc, stops: [] });
                    }
                    groups[index[acc]].stops.push(stop);
                }
                return groups;
            },
        },

        // The three text boxes apply 300 ms after typing stops; emptying one applies at once.
        // Registered here rather than in a `watch:` option so another `watch:` key added
        // to this object cannot silently replace it.
        created() {
            ['searchQuery', 'employeeQuery', 'shiftFilter'].forEach(key =>
                this.$watch(key, v => this.queueAppliedText(!v)));
        },

        // ── Methods ────────────────────────────────────────────────────────
        // Regrouping only reorders lanes, so only the lanes' vertical scroll can move.
        // windowStart/windowEnd (zoom and horizontal position) and selectedItem are
        // never touched here. The watcher runs before the re-render, so the anchor is
        // measured against the old layout.
        watch: {
            laneGroupBy() {
                const area = this.$refs.lanesArea;
                if (!area) return;
                const areaTop = () => area.getBoundingClientRect().top;
                const laneEl = (id) => Array.from(area.querySelectorAll('.rp-lane-row'))
                    .find(el => el.getAttribute('data-vehicle-id') === String(id));
                const selectedId = this.selectedItem ? this.selectedItem.vehicleId : null;
                let anchorId = selectedId;
                let anchorEl = selectedId ? laneEl(selectedId) : null;
                if (!anchorEl) {
                    anchorEl = Array.from(area.querySelectorAll('.rp-lane-row'))
                        .find(el => el.getBoundingClientRect().top - areaTop() >= 0) || null;
                    anchorId = anchorEl ? anchorEl.getAttribute('data-vehicle-id') : null;
                }
                if (!anchorEl) return;
                const offset = anchorEl.getBoundingClientRect().top - areaTop();
                this.$nextTick(() => {
                    const el = laneEl(anchorId);
                    if (!el) return;
                    const maxTop = () => Math.max(0, area.scrollHeight - area.clientHeight);
                    const clamp = (n) => Math.min(Math.max(0, n), maxTop());
                    const shift = (el.getBoundingClientRect().top - areaTop()) - offset;
                    area.scrollTop = clamp(area.scrollTop + shift);
                    if (selectedId) {
                        const rect = el.getBoundingClientRect();
                        const box = area.getBoundingClientRect();
                        if (rect.top < box.top) area.scrollTop = clamp(area.scrollTop - (box.top - rect.top));
                        else if (rect.bottom > box.bottom) area.scrollTop = clamp(area.scrollTop + (rect.bottom - box.bottom));
                    }
                });
            },
        },

        methods: {
            queueAppliedText(immediate) {
                clearTimeout(this._filterTimer);
                const apply = () => {
                    this.appliedText = {
                        q: this.searchQuery, emp: this.employeeQuery, shift: this.shiftFilter,
                    };
                };
                if (immediate) apply();
                else this._filterTimer = setTimeout(apply, 300);
            },

            blockKey(entry) {
                return entry.type === 'merged' ? 'trip_' + entry.tripId : entry.item.id;
            },

            // True when a filter is on and this drawn block is not one it matched.
            blockDim(entry) {
                return this.blockFilter.active && !this.blockFilter.matched.has(this.blockKey(entry));
            },

            // The chips show three riders, so with an employee query set the
            // riders it matched go first - otherwise a card found by name shows three
            // other people. The "+N more" count still reads card.employees.length.
            chipEmployees(card) {
                const riders = card.employees || [];
                const emp = normalizeSearchText(this.appliedText.emp);
                if (!emp) return riders;
                const hit = e => normalizeSearchText(e && e.name).includes(emp);
                return [...riders.filter(hit), ...riders.filter(e => !hit(e))];
            },


            // ─ Time helpers ────────────────────────────────────────────────

            timeToX(t) {
                return Math.round((new Date(t) - this.windowStart) / this.windowDurationMs * this.svgWidth);
            },

            xToTime(x) {
                return new Date(this.windowStart.getTime() + (x / this.svgWidth) * this.windowDurationMs);
            },

            fmtTime(t) {
                return new Date(t).toLocaleTimeString('en-GB', {
                    hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Kuwait'
                });
            },

            /** Round a Date to the nearest 5-minute boundary. */
            snapTo5Min(d) {
                const ms = new Date(d).getTime();
                const FIVE_MIN = 5 * 60 * 1000;
                return new Date(Math.round(ms / FIVE_MIN) * FIVE_MIN);
            },

            fmtISO(iso) {
                if (!iso) return '—';
                return this.fmtTime(new Date(iso));
            },

            fmtDate(d) {
                return frappe.datetime.str_to_user(d);
            },

            durMin(item) {
                return Math.round((new Date(item.end) - new Date(item.start)) / 60000);
            },

            /** Safe accessor: extract display name from employee (object or legacy string). */
            empName(e) {
                return (typeof e === 'object' && e !== null) ? (e.name || '—') : (e || '—');
            },

            /** Safe accessor: extract mobile from employee object. */
            empMobile(e) {
                return (typeof e === 'object' && e !== null) ? (e.mobile || '') : '';
            },

            /** True when the employee is a Rambo reliever filling in for the shift. */
            empIsReliever(e) {
                return (typeof e === 'object' && e !== null) ? !!e.is_reliever : false;
            },

            /**
             * AC2's tooltip: who this rider is standing in for, and for how long.
             * "Relieving Kamala Tamang | 2026-09-10 → 2026-09-18", or the
             * absence reason when there is no leave application behind it — which is the
             * common case, since relief here is usually against a Day Off.
             * Empty for a rider who is not covering anybody, so the title attribute is
             * simply absent rather than showing a bare label.
             */
            empRelieverTitle(e) {
                if (!this.empIsReliever(e) || !e) return '';
                // The server stamps "Not available" when the covered person cannot be
                // resolved; the fallback only guards an older payload.
                const who = __('Relieving {0}', [e.relieving_employee_name || __('Not available')]);
                const parts = [who];
                if (e.absence_reason) parts.push(__(e.absence_reason));
                const dates = this.empReliefDates(e);
                if (dates) parts.push(dates);
                return parts.join(' | ');
            },

            /**
             * The dates a relief covers: "from → to", or one date when both are the
             * same day (the usual case — relief is almost always a single day).
             * Empty when the server sent no dates.
             */
            empReliefDates(e) {
                if (!e || !e.leave_from || !e.leave_to) return '';
                return e.leave_from === e.leave_to ? `${e.leave_from}` : `${e.leave_from} → ${e.leave_to}`;
            },

            /**
             * The line printed on a reliever's seat: who they stand in for, and the
             * dates. "for Kamala Tamang · 2026-09-10 → 2026-09-18". Public name (no
             * leading underscore) because the chip templates call it.
             */
            empCoveringLine(e) {
                if (!this.empIsReliever(e)) return '';
                const line = __('for {0}', [e.relieving_employee_name || __('Not available')]);
                const dates = this.empReliefDates(e);
                return dates ? `${line} · ${dates}` : line;
            },

            /** Count of relievers in an employee list (regulars = length − this). */
            relieverCount(emps) {
                if (!Array.isArray(emps)) return 0;
                return emps.filter(e => this.empIsReliever(e)).length;
            },

            /** Handle click on employee phone icon — tel: on mobile, clipboard on desktop. */
            handleEmployeeCall(e) {
                const name = this.empName(e);
                const mobile = this.empMobile(e);
                if (!mobile) {
                    frappe.show_alert({ message: __('No mobile number on file for ' + name), indicator: 'orange' }, 3);
                    return;
                }
                const isMobile = /Android|iPhone|iPad|iPod|webOS|BlackBerry/i.test(navigator.userAgent);
                if (isMobile) {
                    window.location.href = 'tel:' + mobile;
                } else {
                    navigator.clipboard.writeText(mobile).then(() => {
                        frappe.show_alert({ message: __('Number Copied: ') + mobile, indicator: 'green' }, 3);
                    }).catch(() => {
                        frappe.show_alert({ message: mobile, indicator: 'blue' }, 5);
                    });
                }
            },

            // ─ Zoom / Pan ──────────────────────────────────────────────────

            zoomIn() {
                const c = (this.windowStart.getTime() + this.windowEnd.getTime()) / 2;
                const h = this.windowDurationMs * 0.25;
                this.windowStart = new Date(c - h);
                this.windowEnd = new Date(c + h);
            },

            zoomOut() {
                const c = (this.windowStart.getTime() + this.windowEnd.getTime()) / 2;
                const maxH = (this.planEnd - this.planStart) / 2;
                const h = Math.min(maxH, this.windowDurationMs * 0.75);
                this.windowStart = new Date(Math.max(this.planStart.getTime(), c - h));
                this.windowEnd = new Date(Math.min(this.planEnd.getTime(), c + h));
            },

            fitAll() {
                this.windowStart = new Date(this.planStart);
                this.windowEnd = new Date(this.planEnd);
            },

            show24h() {
                // Full 24h day, 00:00 to 24:00 Kuwait. planStart is 21:00 Kuwait the evening
                // before, so the day starts at planStart + 3h. Rounding planStart down to UTC
                // midnight landed on the previous day whenever planStart fell before 00:00 UTC.
                const dayStart = this.planStart.getTime() + (3 * NAV_HOUR_MS);
                this.windowStart = new Date(dayStart);
                this.windowEnd = new Date(dayStart + (24 * NAV_HOUR_MS));
            },

            showWorkHours() {
                // Snap to 05:00–19:00 Kuwait time (working hours window)
                const w = workWindow(this.planStart.getTime());
                this.windowStart = new Date(w.start);
                this.windowEnd = new Date(w.end);
            },

            // ── Grid navigation pad ── (named without "_": the template calls them)

            navReducedMotion() {
                return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
            },

            navTweenCancel() {
                if (this._navRaf) cancelAnimationFrame(this._navRaf);
                this._navRaf = null;
            },

            // Ease-out over 200 ms, one tween at a time. Applied at once when the OS asks for
            // reduced motion. Native smooth scrolling is not used: it has no duration cap.
            navTween(from, to, apply) {
                this.navTweenCancel();
                if (this.navReducedMotion()) { apply(to); return; }
                const t0 = performance.now();
                const step = (now) => {
                    const p = Math.min(1, (now - t0) / 200);
                    apply(p < 1 ? from + (to - from) * (1 - Math.pow(1 - p, 3)) : to);
                    this._navRaf = p < 1 ? requestAnimationFrame(step) : null;
                };
                this._navRaf = requestAnimationFrame(step);
            },

            navSetWindow(startMs, durMs) {
                this.windowStart = new Date(startMs);
                this.windowEnd = new Date(startMs + durMs);
            },

            // Top of an element inside #rp-lanes-area, in the area's own scroll coordinates.
            navOffsetTop(area, el) {
                return el.getBoundingClientRect().top - area.getBoundingClientRect().top + area.scrollTop;
            },

            navTops(area, selector) {
                return Array.from(area.querySelectorAll(selector))
                    .map(el => this.navOffsetTop(area, el)).sort((a, b) => a - b);
            },

            updateLanesScroll() {
                const area = this.$refs.lanesArea;
                if (!area) return;
                this.lanesScrollTop = area.scrollTop;
                this.lanesScrollMax = Math.max(0, area.scrollHeight - area.clientHeight);
            },

            // Pad visible on hover or movement, faded to 25% after 2 s (still clickable).
            navWake() {
                this.navIdle = false;
                clearTimeout(this._navIdleTimer);
                this._navIdleTimer = setTimeout(() => { this.navIdle = true; }, 2000);
            },

            navPan(dir) {
                const s = this.windowStart.getTime();
                const e = this.windowEnd.getTime();
                const r = panWindow(s, e, this.planStart.getTime(), this.planEnd.getTime(), dir * 0.5);
                if (r.start === s) return;
                this.navTween(s, r.start, v => this.navSetWindow(v, e - s));
            },

            // pointerdown pans once; held past 350 ms it keeps panning at about one visible
            // range per second until release, pointer leaving, or the edge.
            navPanHoldStart(dir) {
                this.navPanHoldStop();
                this.navPan(dir);
                this._navHoldTimer = setTimeout(() => {
                    this._navHoldTimer = null;
                    this.navTweenCancel();
                    let last = performance.now();
                    const step = (now) => {
                        const s = this.windowStart.getTime();
                        const e = this.windowEnd.getTime();
                        const dt = now - last;
                        last = now;
                        const r = panWindow(s, e, this.planStart.getTime(),
                            this.planEnd.getTime(), dir * dt / 1000);
                        if (dt > 0 && r.start === s) { this._navHoldRaf = null; return; }
                        this.navSetWindow(r.start, e - s);
                        this._navHoldRaf = requestAnimationFrame(step);
                    };
                    this._navHoldRaf = requestAnimationFrame(step);
                }, 350);
            },

            navPanHoldStop() {
                clearTimeout(this._navHoldTimer);
                this._navHoldTimer = null;
                if (this._navHoldRaf) cancelAnimationFrame(this._navHoldRaf);
                this._navHoldRaf = null;
            },

            // One screen of lanes, snapped to a lane boundary. Shift jumps to the previous or
            // next group header; with no .rp-lane-group-header rows it acts like plain.
            navVertical(dir, e) {
                const area = this.$refs.lanesArea;
                if (!area) return;
                const top = area.scrollTop;
                const max = Math.max(0, area.scrollHeight - area.clientHeight);
                const headers = (e && e.shiftKey) ? this.navTops(area, '.rp-lane-group-header') : [];
                let target;
                if (headers.length) {
                    target = dir > 0
                        ? headers.find(t => t > top + 1)
                        : headers.slice().reverse().find(t => t < top - 1);
                    if (target === undefined) target = top;
                } else {
                    target = snapScrollTop(this.navTops(area, '.rp-lane-row, .rp-lane-group-header'),
                        top, area.clientHeight, dir);
                }
                target = Math.min(max, Math.max(0, target));
                if (target === top) return;
                this.navTween(top, target, v => { area.scrollTop = v; });
            },

            // The selected block's extent and lane. A merged trip is found by vehicle + trip
            // (the selection is one of its stops), anything else by item id.
            navSelectedBlock() {
                const sel = this.selectedItem;
                if (!sel) return null;
                const entries = this.mergedItemsByVehicle[sel.vehicleId] || [];
                const entry = entries.find(en => en.type === 'merged'
                    ? (sel.tripId && en.tripId === sel.tripId)
                    : (en.item && en.item.id === sel.id));
                if (!entry) return null;
                const span = entry.type === 'merged' ? entry : entry.item;
                return {
                    vehicleId: sel.vehicleId,
                    start: new Date(span.start).getTime(),
                    end: new Date(span.end).getTime(),
                };
            },

            // Selected block to the middle of the view on both axes; with none, the Work
            // window start (current zoom kept) and the first lane.
            navCenter() {
                const area = this.$refs.lanesArea;
                const planMin = this.planStart.getTime();
                const planMax = this.planEnd.getTime();
                const s = this.windowStart.getTime();
                const dur = this.windowEnd.getTime() - s;
                const block = this.navSelectedBlock();
                const top0 = area ? area.scrollTop : 0;
                let startTarget;
                let topTarget = 0;
                if (block) {
                    const mid = (block.start + block.end) / 2;
                    startTarget = panWindow(mid - dur / 2, mid + dur / 2, planMin, planMax, 0).start;
                    const row = area ? Array.from(area.querySelectorAll('.rp-lane-row'))
                        .find(r => r.dataset.vehicleId === String(block.vehicleId)) : null;
                    topTarget = row
                        ? this.navOffsetTop(area, row) + row.offsetHeight / 2 - area.clientHeight / 2
                        : top0;
                } else {
                    const w = workWindow(planMin);
                    startTarget = panWindow(w.start, w.start + dur, planMin, planMax, 0).start;
                }
                if (area) {
                    topTarget = Math.min(Math.max(0, area.scrollHeight - area.clientHeight),
                        Math.max(0, topTarget));
                }
                this.navTween(0, 1, p => {
                    this.navSetWindow(s + (startTarget - s) * p, dur);
                    if (area) area.scrollTop = top0 + (topTarget - top0) * p;
                });
            },

            onSvgWheel(e) {
                e.preventDefault();
                if (e.ctrlKey || e.metaKey) {
                    // ── Zoom to cursor position ──
                    const rect = e.currentTarget.getBoundingClientRect();
                    const x = Math.max(0, Math.min(this.svgWidth, e.clientX - rect.left));
                    const pivot = this.xToTime(x);
                    const factor = e.deltaY > 0 ? 1.4 : 0.714;
                    const minDur = 30 * 60 * 1000;
                    const maxDur = this.planEnd - this.planStart;
                    const newDur = Math.min(maxDur, Math.max(minDur, this.windowDurationMs * factor));
                    const ratio = x / this.svgWidth;
                    const newS = pivot.getTime() - ratio * newDur;
                    this.windowStart = new Date(Math.max(this.planStart.getTime(), newS));
                    this.windowEnd = new Date(Math.min(this.planEnd.getTime(), this.windowStart.getTime() + newDur));
                } else {
                    // ── Pan ──
                    const delta = (e.deltaX || e.deltaY) / this.svgWidth * this.windowDurationMs;
                    const newS = this.windowStart.getTime() + delta;
                    const newE = this.windowEnd.getTime() + delta;
                    if (newS >= this.planStart.getTime() && newE <= this.planEnd.getTime()) {
                        this.windowStart = new Date(newS);
                        this.windowEnd = new Date(newE);
                    }
                }
            },

            // ─ Pool ────────────────────────────────────────────────────────

            toggleGroup(acc) {
                this.collapsedGroups[acc] = !this.collapsedGroups[acc];
            },

            // ─ Touch/Mobile detection ────────────────────────────────────
            isMobile() {
                return 'ontouchstart' in window || navigator.maxTouchPoints > 0;
            },

            // ─ Card drag (pool → lane) — desktop ─────────────────────────

            onCardDragStart(e, card) {
                this.draggingCard = card;
                e.dataTransfer.effectAllowed = 'move';
                e.dataTransfer.setData('text/plain', card.id);
            },

            onCardDragEnd() {
                setTimeout(() => { this.draggingCard = null; }, 150);
            },

            // ─ Card tap (pool → lane) — mobile ───────────────────────────

            onCardTap(card) {
                if (!this.isMobile()) return;
                if (this.selectedPoolCard && this.selectedPoolCard.id === card.id) {
                    this.selectedPoolCard = null; // deselect
                } else {
                    this.selectedPoolCard = card;
                    frappe.show_alert({
                        message: `Selected: ${card.site_location} — tap a vehicle lane to assign`,
                        indicator: 'orange'
                    }, 3);
                }
            },

            onLaneTap(e, vehicle) {
                if (!this.selectedPoolCard) return;
                const card = this.selectedPoolCard;
                // Don't clear selection yet — handleDrop may abort (seat check, etc.)
                // Selection is cleared inside handleDrop on successful placement
                this.handleDrop(card, vehicle);
            },

            // ─ Lane drop — desktop ───────────────────────────────────────

            onLaneDragOver(e) {
                e.preventDefault();
                e.dataTransfer.dropEffect = 'move';
            },

            onLaneDrop(e, vehicle) {
                e.preventDefault();
                const card = this.draggingCard;
                this.draggingCard = null;
                if (!card) return;
                this.handleDrop(card, vehicle);
            },

            // Return the swim item whose multi-day lock holds this vehicle today,
            // ignoring blocks that belong to `excludeCardId`. Only a lock spanning
            // more than one day (lockTo > lockFrom) blocks out the vehicle; a
            // single-day run does not (TR-8).
            vehicleLockToday(vehicleId, excludeCardId) {
                const todayStr = frappe.datetime.get_today();
                return this.swimItems.find(i => {
                    if (i.vehicleId !== vehicleId) return false;
                    if (excludeCardId && i.cardId === excludeCardId) return false;
                    if (!(i.lockFrom && i.lockTo && i.lockTo > i.lockFrom)) return false;
                    return i.lockFrom <= todayStr && todayStr <= i.lockTo;
                }) || null;
            },

            // The [from, to] calendar span a swim item reserves. Items without an
            // explicit lock window are ordinary single-day runs (today..today).
            _lockDateRange(item) {
                const today = frappe.datetime.get_today();
                const from = item.lockFrom ? String(item.lockFrom).slice(0, 10) : today;
                const to = item.lockTo ? String(item.lockTo).slice(0, 10) : from;
                return [from, to];
            },

            // Mirror of the backend block-out check (route_plan.py): a candidate
            // placement spanning [newFrom, newTo] on a vehicle conflicts when it
            // overlaps an existing run's date range and at least one side is a
            // multi-day lock. Expired locks and the card's own rows are ignored.
            // Returns the conflicting swim item, or null. Lets the modal warn
            // before a future-dated overlap would otherwise only fail at save.
            _overlappingLock(vehicleId, newFrom, newTo, excludeCardId) {
                const today = frappe.datetime.get_today();
                const newMulti = newTo > newFrom;
                return this.swimItems.find(i => {
                    if (i.vehicleId !== vehicleId) return false;
                    if (excludeCardId && i.cardId === excludeCardId) return false;
                    const [ef, et] = this._lockDateRange(i);
                    if (et < today) return false;                 // existing lock expired
                    if (!newMulti && !(et > ef)) return false;    // both single-day: normal multi-trip
                    return newFrom <= et && ef <= newTo;          // inclusive date-range overlap
                }) || null;
            },

            handleDrop(card, vehicle) {
                // ── Multi-day vehicle lock (TR-8): reject a drop onto a lane whose
                // vehicle is already held by another shipment's multi-day lock. ──
                const lock = this.vehicleLockToday(vehicle.id, card.id);
                if (lock) {
                    frappe.throw(`Vehicle Locked: ${this.vehicleString(vehicle)} is reserved for a multi-day run until ${lock.lockTo}. It cannot take another overlapping shipment.`);
                    return;
                }

                // ── AC 2.1: a card too big for the seats it can have is a split, not a
                // refusal - but WHICH seats depends on how this drop resolves, so the
                // offer is made at each of the three endings below rather than here
                //:
                //
                //   * a run of its own          -> the whole bus
                //   * one nearby run            -> what is free on that run, offered
                //                                  before the confirm
                //   * several nearby runs       -> after the picker, for the run chosen
                //
                // Sizing it here meant sizing it on the bus for every drop, so a card
                // joining a run that was already half full was split too big, came back
                // still over, and was then refused.

                // No seat check here. Which run this card joins has not been decided
                // yet - the picker below offers every nearby run and a new independent
                // trip - and a card only ever rides on one of them. Judging the drop
                // against the pooled load of every run near the card's own shift window
                // refused it before the operator could choose, naming sequential runs
                // that were never going to carry it, and pre-empted the Trip Builder
                // modal that a merge has to go through.
                //
                // The seat rule is applied where the run is actually chosen: on the
                // chain in _chainToTrip, on a new trip in _doPlace, and leg by leg in
                // the Trip Builder for a merge. A card bigger than the whole bus is
                // already handled above, by the split.

                // ── Trip chaining: detect nearby blocks from same accommodation (any direction) ──
                // Mixed-direction trips are valid: OUT drops + RET pickups on the same trip
                const isOutbound = card.direction === 'OUTBOUND';
                const cardWindowStart = new Date(isOutbound ? card.outbound_window_start : card.return_window_start).getTime();
                const cardWindowEnd   = new Date(isOutbound ? card.outbound_window_end   : card.return_window_end).getTime();
                const PROXIMITY_MS = 2 * 60 * 60 * 1000; // 2 hours

                // ── Driver handover overlap ──
                // Dropping a run onto hours already covered by a submitted Vehicle
                // Handover Log is legitimate — the operational driver simply takes it on
                // — so the dispatcher is warned and the drop proceeds. Deliberately not a
                // frappe.throw: the AC requires a warning that does not block.
                const handover = this.overlapsHandover(vehicle.id, cardWindowStart, cardWindowEnd);
                if (handover) {
                    frappe.show_alert({
                        message: __('{0} is under a handover to {1} ({2}–{3}) during this window. The run was still placed.', [
                            this.vehicleString(vehicle),
                            handover.driver_name,
                            this.fmtTime(handover.start),
                            this.fmtTime(handover.end)
                        ]),
                        indicator: 'orange'
                    }, 8);
                }

                // Multi-camp trips are valid: a single vehicle may pick up from
                // several accommodations on one run (e.g. Mahboula then Mangaf),
                // so proximity — not a shared accommodation — decides chaining.
                const nearbyBlocks = this.swimItems.filter(i => {
                    if (i.vehicleId !== vehicle.id) return false;
                    const existingCard = this.planData.shipment_cards.find(c => c.id === i.cardId);
                    if (!existingCard) return false;
                    const blockEnd = new Date(i.end).getTime();
                    const blockStart = new Date(i.start).getTime();
                    return blockEnd > (cardWindowStart - PROXIMITY_MS) && blockStart < (cardWindowEnd + PROXIMITY_MS);
                });

                if (nearbyBlocks.length > 0) {
                    // Group by tripId (items without tripId are each their own "trip")
                    const tripMap = {};
                    let soloIdx = 0;
                    nearbyBlocks.forEach(item => {
                        const key = item.tripId || `_solo_${soloIdx++}`;
                        if (!tripMap[key]) tripMap[key] = [];
                        tripMap[key].push(item);
                    });

                    // A trip is joined WHOLE. Proximity decides which run is near enough
                    // to join; it must not decide how much of that run takes part. A trip
                    // whose stops are spread over more than the proximity window arrived
                    // here half-present, so the modal drew half an itinerary, the seat
                    // walk counted half the riders, and the merge marked half the stops
                    // Mixed — leaving the rest of the run behind on its old heading.
                    Object.keys(tripMap).forEach(key => {
                        if (key.startsWith('_solo_')) return;
                        tripMap[key] = this.swimItems.filter(
                            i => i.vehicleId === vehicle.id && i.tripId === key
                        );
                    });
                    const tripKeys = Object.keys(tripMap);

                    if (tripKeys.length === 1) {
                        // ── Single trip: simple confirm ──
                        // The WHOLE trip, not just the stops proximity picked out: the
                        // merge takes all of them, so the operator has to be shown all of
                        // them before saying yes.
                        const existingStops = tripMap[tripKeys[0]].map(i => {
                            const c = this.planData.shipment_cards.find(sc => sc.id === i.cardId);
                            const siteName = c ? c.site_location : i.cardId;
                            const campName = (c && c.accommodation) ? c.accommodation : '';
                            const own = this.cardOwnDirection(i);
                            const dirBadge = own === 'RETURN' ? '← RET' : '→ OUT';
                            return `${campName ? '<strong>' + campName + '</strong> — ' : ''}${siteName} <span style="font-size:11px;color:#888">(${dirBadge})</span>`;
                        });
                        const newDirBadge =
                            (card.own_direction || card.direction) === 'RETURN' ? '← RET' : '→ OUT';
                        const newCamp = card.accommodation ? `<strong>${card.accommodation}</strong> — ` : '';
                        // Merge or stand alone is the first question, because the answer
                        // decides which seats the card can have - the ones left on that
                        // run, or the whole bus. Only then is a split worth sizing, and
                        // only then is it sized correctly. Asking first meant a card
                        // split to a run's free seats and then placed on a run of its own
                        // anyway, carrying fewer people than the bus could take.
                        const joining = tripMap[tripKeys[0]];
                        frappe.confirm(
                            `<strong>${this.vehicleString(vehicle)}</strong> already has an active trip:<br><br>` +
                            existingStops.map((s, i) => `&nbsp;&nbsp;${i + 1}. ${s}`).join('<br>') +
                            `<br><br>Add ${newCamp}<strong>${card.site_location}</strong> <span style="font-size:11px;color:#888">(${newDirBadge})</span> as the next stop on this trip?`,
                            () => {
                                // Yes, merge: sized to the seats free on THAT run.
                                const chain = (dropped) =>
                                    this._chainToTrip(dropped, joining, vehicle.id);
                                if (!this._splitIfOver(card, vehicle, joining, chain)) {
                                    chain(card);
                                }
                            },
                            () => {
                                // No, a run of its own: the whole bus.
                                const place = (dropped) =>
                                    this._doPlaceWithDialog(dropped, vehicle.id);
                                if (!this._splitIfOver(card, vehicle, null, place)) {
                                    place(card);
                                }
                            }
                        );
                    } else {
                        // ── Multiple trips: let user pick which trip to join ──
                        const self = this;

                        // Nearest run first: swimItems order is row order, so a distant
                        // run could be the default. Runs overlapping the card sort first.
                        const gapToCard = (items) => {
                            const s = Math.min(...items.map(i => new Date(i.start).getTime()));
                            const e = Math.max(...items.map(i => new Date(i.end).getTime()));
                            if (e < cardWindowStart) return cardWindowStart - e;
                            if (s > cardWindowEnd) return s - cardWindowEnd;
                            return 0;
                        };
                        tripKeys.sort((a, b) => gapToCard(tripMap[a]) - gapToCard(tripMap[b]));

                        const tripOptions = tripKeys.map((key, idx) => {
                            const items = tripMap[key];
                            const sites = items.map(i => {
                                const c = self.planData.shipment_cards.find(sc => sc.id === i.cardId);
                                const siteName = c ? c.site_location : i.cardId;
                                const campName = (c && c.accommodation) ? c.accommodation + ' — ' : '';
                                const dir = i.direction === 'RETURN' ? '←' : '→';
                                return `${dir} ${campName}${siteName}`;
                            });
                            const timeRange = self.fmtTime(items[0].start) + '–' + self.fmtTime(items[items.length - 1].end);
                            const tName = items.find(i => i.tripName)?.tripName;
                            const tripLabel = tName || `Trip ${idx + 1}`;
                            return {
                                key,
                                label: `${tripLabel}: ${sites.join(' → ')} (${timeRange})`,
                                items
                            };
                        });

                        const d = new frappe.ui.Dialog({
                            title: `Add ${card.site_location} to which trip?`,
                            fields: [
                                {
                                    fieldtype: 'HTML',
                                    options: `<p style="margin:0 0 12px;color:#555;font-size:13px">
                                        <strong>${this.vehicleString(vehicle)}</strong> has <strong>${tripKeys.length} active trips</strong>.
                                        Choose which trip to add <strong>${card.accommodation ? card.accommodation + ' — ' : ''}${card.site_location}</strong> to:</p>`
                                },
                                {
                                    fieldtype: 'Select', fieldname: 'trip_choice',
                                    label: 'Select Trip', reqd: 1,
                                    options: tripOptions.map(t => t.label).join('\n') + '\nCreate New Independent Trip',
                                    default: tripOptions[0].label
                                },
                                { fieldtype: 'Column Break' },
                                {
                                    fieldtype: 'Int', fieldname: 'transit_min',
                                    label: 'Transit Time (minutes)', default: DEFAULT_TRANSIT_MIN, reqd: 1,
                                    description: 'Used when the stop joins a run going the same way. '
                                        + 'Joining a run going the other way is a merge, and the Merge '
                                        + 'Trip window collects the per-leg times itself.'
                                }
                            ],
                            primary_action_label: 'Add Stop',
                            primary_action(vals) {
                                d.hide();
                                const choice = vals.trip_choice;

                                // The split waits for the pick: only now is it known
                                // which run's free seats the card has to fit, and a run
                                // of its own has the whole bus.
                                if (choice === 'Create New Independent Trip') {
                                    const place = (dropped) => self._doPlaceWithDialog(dropped, vehicle.id);
                                    if (!self._splitIfOver(card, vehicle, null, place)) place(card);
                                    return;
                                }

                                // Find selected trip
                                const selected = tripOptions.find(t => t.label === choice);
                                if (!selected) return;
                                const chain = (dropped) => self._chainToTrip(
                                    dropped, selected.items, vehicle.id, vals.transit_min);
                                if (!self._splitIfOver(card, vehicle, selected.items, chain)) {
                                    chain(card);
                                }
                            }
                        });
                        d.show();
                    }
                    return;
                }

                // Nothing near it: a run of its own, so the seats it can have are the
                // whole bus - which is what the split has always been sized on and stays
                // correct here.
                const place = (dropped) => this.placeCard(dropped, vehicle.id);
                if (!this._splitIfOver(card, vehicle, null, place)) place(card);
            },

            // Fresh placement dialog — bypasses "already placed" direction check
            _doPlaceWithDialog(card, vehicleId) {
                const self = this;

                // Build context about existing trips on this vehicle. Every run on the
                // lane, whichever way it travels: filtering to OUTBOUND hid the return
                // runs the new trip has to fit around, which is exactly what the list is
                // there to show.
                const existingOnVehicle = this.swimItems.filter(i => i.vehicleId === vehicleId);
                let existingHtml = '';
                if (existingOnVehicle.length > 0) {
                    // Group by tripId
                    const trips = {};
                    let soloIdx = 0;
                    existingOnVehicle.forEach(item => {
                        const key = item.tripId || `_solo_${soloIdx++}`;
                        if (!trips[key]) trips[key] = [];
                        trips[key].push(item);
                    });

                    const tripSummaries = Object.values(trips).map(unordered => {
                        // In the order the bus drives it. Table order is the order the
                        // cards were dropped, so reading the first and last row for the
                        // run's two ends printed a window that was not the run's.
                        const stops = [...unordered].sort(
                            (a, b) => new Date(a.start) - new Date(b.start)
                        );
                        // True endpoints, not a bare list of sites: an outbound run leaves
                        // a camp and a return run ends at one, so the same card reads in
                        // opposite directions depending which way it travels.
                        //
                        // A camp is the FRONT or the BACK of a run, though - never a stop
                        // between every pair of sites. Reading each card as its own
                        // camp → site pair and stitching those together printed the camp
                        // once per card: "Mahboula 13 → Xcite → Mahboula 13 → Aramex →
                        // Mahboula 13 → Stockyard" for a bus that loads at Mahboula 13
                        // once and then makes three drops. The bus loads
                        // at the camps its outward riders board from, calls at the sites
                        // in the order it drives them, and delivers its return riders to
                        // the camps they are going home to.
                        const boardsAt = [];
                        const sites = [];
                        const deliversTo = [];
                        const add = (list, place) => {
                            if (place && !list.includes(place)) list.push(place);
                        };
                        stops.forEach(s => {
                            const c = self.bcard(s);
                            const site = c.site_location || s.cardId;
                            // Consecutive repeats only: a run that genuinely calls at a
                            // place twice is two visits and says so.
                            if (sites[sites.length - 1] !== site) sites.push(site);
                            add(self.cardOwnDirection(s) === 'RETURN' ? deliversTo : boardsAt,
                                c.accommodation);
                        });
                        const runDir = self.runDirection(stops);
                        // A run that both drops off and picks up always comes home, so it
                        // closes the loop even when no stop could be read as a delivery -
                        // which is the case for a merged run whose cards have left the
                        // pool, since MIXED is stamped on the stop and the card is what
                        // remembers which way its own riders travel.
                        if (runDir === 'MIXED' && !deliversTo.length) {
                            boardsAt.forEach(camp => add(deliversTo, camp));
                        }
                        const route = [...boardsAt, ...sites, ...deliversTo];
                        const time = self.fmtTime(stops[0].start) + '–' + self.fmtTime(stops[stops.length - 1].end);
                        const dir = self.dirName(runDir);
                        return `<span style="display:block;padding:2px 0;font-size:12px;color:#666">• ${route.join(' → ')} (${time}) · ${dir}</span>`;
                    });

                    existingHtml = `<div style="background:#f5f5f5;border-radius:6px;padding:8px 10px;margin:0 0 12px">
                        <div style="font-size:11px;font-weight:600;color:#999;text-transform:uppercase;margin-bottom:4px">
                            Existing trips on this vehicle
                        </div>
                        ${tripSummaries.join('')}
                    </div>`;
                }

                const vehicleLabel = this.planData.vehicles.find(v => v.id === vehicleId)?.label || vehicleId;
                const isOutbound = card.direction === 'OUTBOUND';
                const dirLabel = isOutbound ? 'Outbound (→ To Site)' : 'Return (← From Site)';

                const d = new frappe.ui.Dialog({
                    title: `New Independent Trip — ${card.site_location}`,
                    fields: [
                        {
                            fieldtype: 'HTML',
                            options: `<p style="margin:0 0 8px;color:#555;font-size:13px">
                                Create a <strong>new separate trip</strong> on <strong>${vehicleLabel}</strong>
                                for <strong>${card.site_location}</strong>.</p>
                                <p style="margin:0 0 12px;color:#555;font-size:12px">
                                <strong>${card.shift_name}</strong><br>
                                ${card.headcount} employee(s) · Shift ${self.fmtISO(card.shift_start)} – ${self.fmtISO(card.shift_end)}<br>
                                Accommodation: ${card.accommodation || '—'}<br>
                                Direction: <strong>${dirLabel}</strong></p>
                                ${existingHtml}`
                        },
                        {
                            fieldtype: 'Data', fieldname: 'trip_name',
                            label: 'Trip Name', reqd: 1,
                            description: 'Auto-generated sequential trip name.',
                            default: self.generateTripName(vehicleId),
                            read_only: 1
                        },
                        { fieldtype: 'Section Break' },
                        {
                            fieldtype: 'Int', fieldname: 'duration_min',
                            label: 'Transit Time (minutes)', default: DEFAULT_TRANSIT_MIN,
                            reqd: 1,
                            description: 'Driving time for this run'
                        },
                        { fieldtype: 'Column Break' },
                        {
                            // Creating a new trip HERE is still creating a new trip, so it
                            // opens on the same baseline as the Assign modal (AC1) rather
                            // than on 60 minutes and no buffer at all.
                            fieldtype: 'Int', fieldname: 'buffer_min',
                            label: 'Buffer Time (minutes)', default: DEFAULT_BUFFER_MIN,
                            description: 'Loading time before the bus pulls away'
                        },
                        { fieldtype: 'Section Break', label: 'Multi-Day Vehicle Lock' },
                        {
                            fieldtype: 'Datetime', fieldname: 'start_datetime',
                            label: 'Start Date Time',
                            description: 'First day this run holds the vehicle. Defaults to the card\'s From Date (or today).',
                            default: self._defaultLockStart(card)
                        },
                        { fieldtype: 'Column Break' },
                        {
                            fieldtype: 'Datetime', fieldname: 'end_datetime',
                            label: 'End Date Time',
                            description: 'Last day this run holds the vehicle. Leave blank for a continuous (open-ended) run.',
                            default: self._defaultLockEnd(card)
                        }
                    ],
                    primary_action_label: 'Create Trip',
                    primary_action(vals) {
                        const startDt = vals.start_datetime || '';
                        const endDt = vals.end_datetime || '';
                        if (startDt && startDt.slice(0, 10) < frappe.datetime.get_today()) {
                            frappe.throw('Start Date Time cannot be in the past.');
                            return;
                        }
                        if (startDt && endDt && startDt > endDt) {
                            frappe.throw('Start Date Time must be on or before End Date Time.');
                            return;
                        }
                        const newFrom = startDt ? startDt.slice(0, 10) : frappe.datetime.get_today();
                        const newTo = endDt ? endDt.slice(0, 10) : newFrom;
                        const clash = self._overlappingLock(vehicleId, newFrom, newTo, card.id);
                        if (clash) {
                            const [cf, ct] = self._lockDateRange(clash);
                            frappe.throw(`Vehicle Reserved: ${self.vehicleLabelForItem({ vehicleId })} is already locked from ${cf} to ${ct} for an overlapping run. Choose different dates or another vehicle.`);
                            return;
                        }
                        d.hide();
                        const durMs = (vals.duration_min || DEFAULT_TRANSIT_MIN) * 60000;
                        const bufMs = (vals.buffer_min || 0) * 60000;
                        self._doPlace(card, vehicleId, durMs, isOutbound, !isOutbound, bufMs,
                            vals.trip_name || '', startDt, endDt);
                    }
                });
                d.show();
            },

            // ── Over-capacity split modal ──
            // A shift larger than the bus is not a mistake to refuse - it is two runs.
            // The bus is filled to its usable seats and the rest becomes a fresh card in
            // the pool, which can itself be split again onto a smaller vehicle.
            // Fill what is free and move the rest to a new card in the pool (AC 2.1).
            //
            // `opts.joining` is the run the card is going onto, when one has been chosen:
            // the split is then sized to the seats left ON THAT RUN and the table says so,
            // because the number the dispatcher has to agree to is the one that decides
            // how many people get left behind. A card starting a run of its own has the
            // whole bus, which is the figure this used to use for every drop regardless
            //.
            //
            // `opts.onSplit` is what to do once the roster has actually moved. The caller
            // owns that, because a split reached through the trip picker must carry on to
            // the run the operator already picked rather than start the drop again.
            _openSplitModal(card, vehicle, opts) {
                const self = this;
                opts = opts || {};
                const joining = opts.joining || null;
                const seats = this.passengerSeats(vehicle);
                // The gate already worked this out and its answer is what the split
                // keeps, so it is passed rather than computed twice.
                const free = opts.free != null
                    ? opts.free
                    : this._seatsAvailableFor(card, vehicle.id, joining);
                const overflow = card.headcount - free;
                const esc = (v) => frappe.utils.escape_html(String(v == null ? '' : v));
                const runName = joining
                    ? (joining.find(i => i.tripName) || {}).tripName || __('this trip')
                    : null;

                // Nothing can be filled, so nothing can be split: keep must leave at
                // least one rider on the card being placed. Say why instead of opening a
                // dialog whose only honest answer is "cancel".
                if (free < 1) {
                    this.flashShell();
                    frappe.msgprint({
                        title: __('No Seats Free'),
                        indicator: 'red',
                        message: __('{0} has no seats free on {1}, so none of these {2} staff can be added. Free a seat on that run, or place this card on a run of its own.',
                            [esc(self.vehicleString(vehicle)), esc(runName), esc(card.headcount)])
                    });
                    return;
                }

                // Only the figure that actually applies to this card. "Seats already
                // taken" would be a lie for a return card joining an outbound run: it
                // boards what the outward load has left, so none of those seats are
                // taken at the moment these riders get on.
                const onRun = joining
                    ? `<tr><td>${__('Seats this card can have on {0}', [esc(runName)])}</td>
                           <td class="font-weight-bold text-right">${free}</td></tr>`
                    : '';
                const lead = joining
                    ? __('{0} takes {1} passengers, and {2} of this card\'s {3} staff can ride on {4}.',
                         [esc(self.vehicleString(vehicle)), seats, free, esc(card.headcount), esc(runName)])
                    : __('{0} carries {1} passengers, and this card has {2} staff.',
                         [esc(self.vehicleString(vehicle)), seats, esc(card.headcount)]);

                const d = new frappe.ui.Dialog({
                    title: __('Too many staff for this vehicle'),
                    fields: [{
                        fieldtype: 'HTML', fieldname: 'summary',
                        options: `
                            <p class="small">${lead}</p>
                            <table class="table table-sm table-bordered small mb-3">
                                <tr><td>${__('Total shift headcount')}</td>
                                    <td class="font-weight-bold text-right">${esc(card.headcount)}</td></tr>
                                <tr><td>${__('Usable vehicle capacity')}</td>
                                    <td class="font-weight-bold text-right">${seats}</td></tr>
                                ${onRun}
                                <tr><td>${__('Staying on this card')}</td>
                                    <td class="font-weight-bold text-right">${free}</td></tr>
                                <tr class="text-warning"><td>${__('Moving to a new card')}</td>
                                    <td class="font-weight-bold text-right">${overflow}</td></tr>
                            </table>
                            <p class="small text-muted">${__('The {0} who do not fit move to a new card in the unassigned column. Nobody is listed twice.', [overflow])}</p>`
                    }],
                    primary_action_label: __('Confirm & Split Remaining'),
                    primary_action() {
                        frappe.call({
                            method: 'one_fm.one_fm.doctype.transportation_shipment.transportation_shipment.split_shipment_for_capacity',
                            args: { shipment: self._shipmentOf(card), keep: free },
                            freeze: true,
                            callback(r) {
                                if (!r.message) return;
                                d.hide();
                                // The card's roster changed on the server, so the pool is
                                // re-read rather than patched, and the caller carries on
                                // against the card that comes back.
                                self.refreshCards((cards) => {
                                    const placed = cards.find((c) => c.id === card.id);
                                    if (placed) {
                                        if (opts.onSplit) opts.onSplit(placed);
                                        else self.handleDrop(placed, vehicle);
                                    }
                                    frappe.show_alert({
                                        message: __('{0} staff moved to a new card in the pool.',
                                            [r.message.overflow_headcount]),
                                        indicator: 'blue'
                                    }, 6);
                                });
                            }
                        });
                    },
                    secondary_action_label: __('Cancel Assignment'),
                    secondary_action() {
                        // AC 2.6: nothing is split and nothing is placed - the card stays
                        // in the pool with all of its staff.
                        d.hide();
                        self.selectedPoolCard = null;
                    }
                });
                d.show();
            },

            // The Transportation Shipment behind a card id, which the server keys on.
            _shipmentOf(card) {
                return card.shipment || String(card.id || '').replace(/^TSHIP-/, '');
            },

            // ── Merge Trip modal ──
            _isMergeDrop(newCard, existingItems) {
                // Any card joining a run that already has stops. Two outbound cards is a
                // merge too: the run gets a new stop, every leg after it is re-timed and
                // the bus may go over its seats - the same three decisions a
                // cross-direction merge asks for, and the same place to make them. It
                // used to open only when the directions differed, so a same-direction
                // chain was timed on a default 30 minutes nobody typed and its per-leg
                // buffer and transit were never recorded on the run.
                //
                // What direction the run ends up with is the server's answer, not this
                // one: `run_direction` writes Mixed only when the cards disagree.
                return existingItems.length > 0;
            },

            // The transit minutes a preview stop hands to the block that rides it (AC3).
            // A stop with somewhere onward is a drive and never keeps 0; the last stop of
            // a run has nowhere to go and keeps exactly what it has.
            _legTransit(stop) {
                const minutes = parseInt((stop || {}).transit_minutes, 10) || 0;
                const drives = !!(stop || {}).next_stop_location;
                return (drives && minutes < MIN_LEG_TRANSIT_MIN) ? MIN_LEG_TRANSIT_MIN : minutes;
            },

            _mergeShipmentIds(newCard, existingItems) {
                // In the order the operator has the run, which is the order the drawer
                // lists it in and the order the server now honours rather than
                // re-deriving from the cards' shift times. A card dragged to
                // the middle of the run reaches the Trip Builder in the middle of it.
                const ids = this._inRunOrder(existingItems).map(i => i.cardId).filter(Boolean);
                // No new card when the modal is opened to edit a run already on the lane
                // (AC6): the run is re-timed, not merged with anything.
                if (newCard) ids.push(newCard.id);
                // The backend resolves a card id to its shipment; de-duplicated so a card
                // already on the lane in both directions is offered once.
                return Array.from(new Set(ids));
            },

            // `seedTimings` carries the minutes an assignment modal already collected, so
            // the Trip Builder opens on the numbers the dispatcher just read rather than
            // on defaults. Keyed by card id, like `timings` below.
            _openMergeTripModal(newCard, existingItems, vehicleId, seedTimings) {
                const self = this;
                const vehicle = this.planData.vehicles.find(v => v.id === vehicleId) || {};
                const shipments = this._mergeShipmentIds(newCard, existingItems);
                // The group a solo run keeps when Confirm applies the preview without a
                // merge: whatever it already has, or a fresh one for a card just placed.
                const soloTripId = (existingItems.find((i) => i.tripId) || {}).tripId
                    || `TRIP_${vehicleId}_${Math.random().toString(36).slice(2, 8)}`;

                // Merging onto an already-merged run must reopen on the minutes the
                // operator entered last time, not on defaults - otherwise every extra
                // card silently re-times the legs before it (feedback on WI-002074).
                // Keyed by card id: the shipment name is only known once the preview
                // comes back, and the server accepts either key.
                const timings = {};
                existingItems.forEach((item) => {
                    if (item.transitMinutes || item.bufferMinutes) {
                        timings[item.cardId] = {
                            transit_minutes: item.transitMinutes || 0,
                            buffer_minutes: item.bufferMinutes || 0,
                        };
                        return;
                    }
                    // A leg that was never given minutes still has a length on the lane —
                    // an Int column cannot say "unset", so 0/0 and "an hour long" look the
                    // same in the row. Sending the drawn length keeps the modal showing
                    // the run where it actually sits: without it a block spanning 07:00 to
                    // 08:00 collapsed to nothing and the whole itinerary jumped an hour
                    // later. The same rule _retimeTrip already applies when it redraws.
                    const span = Math.round(
                        (new Date(item.end).getTime() - new Date(item.start).getTime()) / 60000
                    );
                    if (span > 0) {
                        timings[item.cardId] = { transit_minutes: span, buffer_minutes: 0 };
                    }
                });
                // What the assignment modal collected wins over anything derived from the
                // lane: the dispatcher typed it seconds ago and expects the first leg to
                // open on it (AC1/AC3).
                Object.assign(timings, seedTimings || {});
                // Where the run already leaves from, in the site's own clock. Passed so the
                // modal opens on the time the lane shows rather than one re-derived from
                // the shift - and so an untouched run is shifted by exactly nothing.
                const clockOf = (value) => new Date(value).toLocaleTimeString('en-GB', {
                    hour: '2-digit', minute: '2-digit', second: '2-digit',
                    hour12: false, timeZone: 'Asia/Kuwait'
                });
                // The camp legs of this run, which have no block to carry their minutes.
                const tripId = existingItems.find((i) => i.tripId)?.tripId;
                Object.entries(((this.legTimings || {})[tripId] || {}).camps || {})
                    .forEach(([place, minutes]) => { timings[`camp:${place}`] = minutes; });

                // The run's stored departure - the moment the bus leaves the camp, which
                // is earlier than any block because the camp has no block. Falls back to
                // the first block for a run saved before it was recorded.
                const held = (this.legTimings || {})[tripId] || {};
                // Where the run actually sits. For a card just placed that is the block
                // _doPlace drew from the shift, so the modal opens on the same minute the
                // lane shows and Confirm moves nothing - the two can no longer disagree.
                const runStartMs = held.departure
                    ? new Date(held.departure).getTime()
                    : (existingItems.length
                        ? Math.min(...existingItems.map((i) => new Date(i.start).getTime()))
                        : null);
                const runStart = runStartMs === null ? null : clockOf(runStartMs);

                let previewStops = [];
                // The run's own departure and the one it would have backed into. The blocks
                // are moved by the difference between them, so a departure the dispatcher
                // never touched moves nothing.
                let departureShiftMs = 0;

                const d = new frappe.ui.Dialog({
                    title: __('Trip Builder'),
                    size: 'large',
                    fields: [
                        {
                            fieldtype: 'Time', fieldname: 'departure',
                            label: __('Initial Departure Time'),
                            description: __('When the vehicle leaves for its first stop. Every arrival below is calculated forward from here.')
                        },
                        { fieldtype: 'HTML', fieldname: 'preview' }
                    ],
                    primary_action_label: __('Confirm & Apply'),
                    primary_action() {
                        // A run of ONE card has nothing to merge with: the endpoint needs
                        // two cards to mint a trip_group, and asking it for one throws
                        // "Nothing to Merge". The card
                        // keeps its own direction and the run is its own group, so the
                        // preview is applied directly. Anything with a second card still
                        // goes through the merge, which is what records
                        // pre_merge_trip_direction.
                        if (shipments.length < 2) {
                            d.hide();
                            self._applyMerge(newCard, existingItems, vehicleId, {
                                trip_group: soloTripId,
                                trip_direction: { OUTBOUND: 'Outward', RETURN: 'Return' }[
                                    (newCard || existingItems[0] || {}).direction
                                ] || 'Outward',
                                // Nothing was merged, so a rejected save has nothing to
                                // put back.
                                merged_shipments: [],
                            }, previewStops, departureShiftMs, runStartMs);
                            return;
                        }
                        frappe.call({
                            method: 'one_fm.one_fm.doctype.transportation_shipment.transportation_shipment.merge_trip_shipments',
                            args: { shipments: shipments },
                            freeze: true,
                            callback(r) {
                                if (!r.message) return;
                                d.hide();
                                r.message.merged_shipments =
                                    (r.message.itinerary || []).map((s) => s.shipment);
                                self._applyMerge(newCard, existingItems, vehicleId, r.message,
                                    previewStops, departureShiftMs, runStartMs);
                            }
                        });
                    }
                });

                const render = () => {
                    frappe.call({
                        method: 'one_fm.one_fm.doctype.transportation_shipment.transportation_shipment.get_merge_preview',
                        args: {
                            shipments: shipments, vehicle: vehicleId, timings: timings,
                            departure: d.get_value('departure') || null,
                            current_departure: runStart
                        },
                        callback(r) {
                            const p = r.message;
                            if (!p) return;
                            previewStops = p.stops || [];
                            departureShiftMs =
                                (p.departure_seconds - p.default_departure_seconds) * 1000;
                            // Seed the field on the first render with the moment the run would
                            // have left anyway, so an untouched trip is timed exactly as before.
                            if (!d.get_value('departure')) {
                                // departure_input, not departure: a Time control refuses
                                // anything without seconds ("must be in format HH:mm:ss").
                                d.set_value('departure', p.departure_input);
                            }
                            d.fields_dict.preview.$wrapper.html(self._mergeModalHtml(p, vehicle));
                            // Confirm is disabled by the server's verdict, so the button and
                            // the banner can never disagree about whether the trip fits.
                            d.get_primary_btn().prop('disabled', !p.can_merge);

                            d.fields_dict.preview.$wrapper.find('.rp-leg-min').off('change').on('change', function () {
                                const ship = this.dataset.shipment;
                                // BOTH of the leg's minute fields, not just the edited one
                                // (AC4). A key left out of `timings` is refilled by the
                                // server's own default — DEFAULT_TRANSIT_MINUTES for the
                                // drive, 0 for the buffer — so typing a buffer on a leg
                                // that had no entry yet sent its transit back as 0, and
                                // the operator watched the number they had just read
                                // reset itself. Reading the row keeps the pair together.
                                timings[ship] = timings[ship] || {};
                                (this.closest('tr') || this).querySelectorAll('.rp-leg-min')
                                    .forEach((input) => {
                                        timings[ship][input.dataset.key] =
                                            parseInt(input.value, 10) || 0;
                                    });
                                render();   // re-times every stop after this one
                            });
                        }
                    });
                };

                render();
                d.show();
                // AC1: Frappe's 'large' tops out well short of a wide screen, and this
                // table has eleven columns. Applied after show() so the class survives
                // the dialog's own sizing.
                d.$wrapper.find('.modal-dialog').addClass('rp-trip-builder-dialog');
                // Re-walk the whole itinerary whenever the departure moves.
                d.fields_dict.departure.$input.on('change', () => render());
            },

            _mergeModalHtml(p, vehicle) {
                const self = this;
                const esc = (v) => frappe.utils.escape_html(String(v == null ? '' : v));

                // Every column fits by width, not by label, so a narrow one shows
                // "Target…" and the reader is left guessing. The header carries its own
                // full text as a tooltip for exactly the same reason the location cells
                // do (AC2) - the ellipsis is the layout working, not a reason to hide
                // what the column is.
                //
                // Built from one list rather than eleven hand-written cells so the title
                // and the label are the same string: written twice they drift the first
                // time somebody renames a column.
                const headers = [
                    ['Stop', 'rp-leg-num-col'],
                    ['Accommodation / Stop', ''],
                    ['Action', 'rp-leg-act-col'],
                    ['QOA', 'rp-leg-time-col'],
                    ['Departure', 'rp-leg-time-col'],
                    ['Buffer (min)', 'rp-leg-mins-col'],
                    ['Transit (min)', 'rp-leg-mins-col'],
                    ['Shift Location', ''],
                    ['Next Stop', ''],
                    ['Target Arrival', 'rp-leg-time-col'],
                    ['On Board', 'rp-leg-time-col'],
                ].map(([label, cls]) => {
                    const text = esc(__(label));
                    return `<th${cls ? ` class="${cls}"` : ''} title="${text}">${text}</th>`;
                }).join('');

                const banner = p.exceeded
                    ? `<div style="background:#fee2e2;border:1px solid #fecaca;color:#b91c1c;border-radius:6px;padding:10px 12px;margin-bottom:12px;font-weight:600">
                           ${esc(p.message)} — reduce the load or choose another vehicle.
                       </div>`
                    : '';

                // One container per visit, naming everything the driver does there.
                //
                // A stop where riders both leave and join is ONE place the bus calls at
                // but TWO things it does, and the itinerary has to say both. It used to
                // print a single action read off `action_type` against a single number
                // read off `boarding_count or drop_off_count` - so a stop putting 3 down
                // and collecting 2 announced "DROPPING OFF EMPLOYEES · 2": the label from
                // one movement and the count from the other, and the third rider missing
                // altogether. The legs table below always had both.
                //
                // Drop-off is listed first because that is the order the bus does it and
                // the order walk_occupancy measures it in - the seats a load vacates are
                // what the next load boards into - so the running total below reads
                // straight down from these two numbers.
                const stops = p.stops.map((s) => {
                    const moves = [];
                    if (s.drop_off_count) {
                        moves.push([__('DROPPING OFF EMPLOYEES'), s.drop_off_count, '#e65100']);
                    }
                    if (s.boarding_count) {
                        moves.push([__('EMPLOYEES BOARDING'), s.boarding_count, '#2e7d32']);
                    }
                    const badges = moves.length
                        ? moves.map(([label, n, tone]) =>
                            `<span style="font-size:11px;font-weight:700;color:${tone}">${label} &middot; ${esc(n)}</span>`
                          ).join('<span style="color:#d1d5db;margin:0 8px">&middot;</span>')
                        : `<span style="font-size:11px;font-weight:700;color:#6b7280">${__('NOBODY BOARDS OR LEAVES')}</span>`;
                    const over = s.exceeded ? 'border-color:#ef4444;background:#fef2f2' : '';
                    return `<div style="border:1px solid #e5e7eb;border-radius:8px;padding:10px 12px;margin-bottom:8px;${over}">
                        <div style="display:flex;justify-content:space-between;align-items:center">
                            <div style="font-weight:700">Seq ${s.stop_index}: ${esc(s.stop_location || '—')}</div>
                            <div style="text-align:right">${badges}</div>
                        </div>
                        <div style="font-size:12px;color:#6b7280;margin-top:4px">
                            On board after this stop: <b>${esc(s.occupancy)}</b> / ${esc(p.max_passenger_capacity || '—')}
                        </div>
                    </div>`;
                }).join('');

                // AC2: a stop serving several shifts sends them comma-joined, and printing
                // every one is what pushed this table wider than the screen. The first
                // plus a count reads the same at a glance, and the whole list is on the
                // cell's title so nothing is actually lost.
                const placeCell = (value) => {
                    const all = String(value || '').split(',')
                        .map((v) => v.trim()).filter(Boolean);
                    if (!all.length) return '<td class="small rp-leg-place">—</td>';
                    const full = esc(all.join(', '));
                    if (all.length === 1) {
                        return `<td class="small rp-leg-place" title="${full}">${esc(all[0])}</td>`;
                    }
                    return `<td class="small rp-leg-place" title="${full}">${esc(all[0])}`
                         + `<span class="rp-leg-more">+${all.length - 1} ${__('more')}</span></td>`;
                };

                const legs = p.stops.map((s) => {
                    // A leg that crosses midnight arrives on the next day, and saying so is
                    // the difference between a readable itinerary and one where the bus
                    // appears to arrive before it left (AC 1.6).
                    const rollover = s.arrives_day_offset
                        ? ` <span class="indicator-pill orange">${__('+{0} Day', [s.arrives_day_offset])}</span>`
                        : '';
                    // The last stop is where the run ends, so it has no onward drive and
                    // nothing to time.
                    const last = !s.next_stop_location;
                    const minutes = (key, value) => last
                        ? '<td class="rp-leg-mins-col small text-muted">—</td>'
                        : `<td class="rp-leg-mins-col"><input class="rp-leg-min form-control input-sm"
                            type="number" min="0" data-shipment="${esc(s.shipment)}"
                            data-key="${key}" value="${esc(value)}"></td>`;
                    const movement = [
                        s.drop_off_count ? `−${esc(s.drop_off_count)}` : '',
                        s.boarding_count ? `+${esc(s.boarding_count)}` : ''
                    ].filter(Boolean).join(' ');
                    return `
                    <tr class="${s.exceeded ? 'text-danger font-weight-bold' : ''}">
                        <td class="small rp-leg-num-col">${esc(s.stop_index)}</td>
                        ${placeCell(s.place)}
                        <td class="small rp-leg-act-col" title="${esc(s.action_type)}">${esc(s.action_type)}</td>
                        <td class="small rp-leg-time-col">${s.qoa_time ? esc(s.qoa_time) : '—'}</td>
                        <td class="small rp-leg-time-col">${esc(s.departs)}</td>
                        ${minutes('buffer_minutes', s.buffer_minutes)}
                        ${minutes('transit_minutes', s.transit_minutes)}
                        ${placeCell(s.shift_location)}
                        ${placeCell(s.next_stop_location)}
                        <td class="small font-weight-bold rp-leg-time-col">${last ? '—' : esc(s.arrives) + rollover}</td>
                        <td class="small rp-leg-time-col">${movement || '—'} <b>${esc(s.occupancy)}</b></td>
                    </tr>`;
                }).join('');

                // AC 1.5: a mixed run has to finish by taking its return riders home.
                const routeBanner = p.route_message
                    ? `<div class="alert alert-warning p-3 mb-3 small">${esc(p.route_message)}</div>`
                    : '';

                // AC 3.6: a pickup the bus has to drive to cannot be left untimed.
                const handoverBanner = p.handover_message
                    ? `<div class="alert alert-warning p-3 mb-3 small">${esc(p.handover_message)}</div>`
                    : '';

                // AC 3.1: whether the two shifts actually hand over. Shown, not enforced —
                // a bus that waits between the drop and the pickup is a decision, not an
                // error, and the buffer minutes are where that wait is recorded.
                const al = p.shift_alignment || {};
                const alignmentNote = !al.applies ? '' : `
                    <div class="small ${al.aligned ? 'text-muted' : 'text-warning'} mb-3">
                        ${__('Shift handover')}: ${esc(al.outbound_shift_start)}
                        ${__('out')} &middot; ${esc(al.return_shift_end)} ${__('back')}
                        ${al.aligned
                            ? `&middot; ${__('shifts line up')}`
                            : `&middot; ${esc(al.message)}`}
                    </div>`;

                return `
                    <div style="display:flex;gap:8px;align-items:center;margin-bottom:10px">
                        <span style="background:#819171;color:#fff;font-weight:700;font-size:12px;padding:3px 10px;border-radius:6px">${esc({ Outward: 'OUTBOUND', Return: 'RETURN', Mixed: 'MIXED' }[p.trip_direction] || 'MIXED')}</span>
                        <span style="font-size:12px;color:#6b7280">${p.trip_direction === 'Mixed'
                            ? __('Direction is set by the merge and cannot be changed here.')
                            : __('Every stop below travels the same way, so the run keeps its direction.')}</span>
                        <span style="margin-left:auto;font-size:12px">Max Passenger Capacity: <b>${esc(p.max_passenger_capacity || '—')}</b></span>
                    </div>
                    ${banner}
                    <div style="font-size:11px;font-weight:700;color:#9ca3af;text-transform:uppercase;margin-bottom:6px">Itinerary</div>
                    ${stops}
                    ${routeBanner}
                    ${handoverBanner}
                    ${alignmentNote}
                    <div class="text-muted small font-weight-bold text-uppercase mb-2 mt-3">
                        ${__('Legs — arrival is calculated forward from the departure above')}
                    </div>
                    <!-- AC1/AC4: scrolls DOWN, never across. table-responsive's
                         overflow-x:auto is exactly the sideways scrollbar the criteria
                         ask to eliminate, so the frame only scrolls vertically and the
                         header stays put while it does. -->
                    <div class="rp-leg-table-frame">
                    <table class="table table-sm table-bordered small mb-0 rp-leg-table">
                        <thead><tr>${headers}</tr></thead>
                        <tbody>${legs}</tbody>
                    </table>
                    </div>`;
            },

            _applyMerge(newCard, existingItems, vehicleId, merged, previewStops, departureShiftMs,
                        runStartMs) {
                const self = this;
                const tripId = merged.trip_group;
                // The server decides: Mixed only when the cards travel different ways, so
                // chaining two outbound stops leaves the run outbound. Mapped explicitly
                // rather than "RETURN or else OUTBOUND", which is how MIXED has been
                // swallowed before.
                const direction = { Mixed: 'MIXED', Return: 'RETURN', Outward: 'OUTBOUND' }[
                    merged.trip_direction
                ] || 'MIXED';

                // Every stop of the merged run answers to one group and one direction.
                existingItems.forEach((item) => { item.tripId = tripId; item.direction = direction; });

                // A run of ONE card never went through merge_trip_shipments, so `merged` is
                // the shape the solo branch builds by hand - trip group, direction, and an
                // empty merged_shipments. It carries no itinerary, and dereferencing one
                // threw a TypeError right here: after d.hide() had already run, inside the
                // dialog's own handler. The modal closed, the rest of this method never
                // executed, and the block sat unmoved on its old minutes while the preview
                // had just shown the operator the new ones. Nothing reported a failure
                // because nothing was left to report it.
                //
                // `order` only positions a card being MERGED in, which a solo run has none
                // of, so an empty list is the honest value rather than a guard bolted on.
                const order = (merged.itinerary || []).map((s) => s.shipment);
                const lastEnd = new Date(Math.max(...existingItems.map((i) => new Date(i.end).getTime())));
                const uid = Math.random().toString(36).slice(2, 10);
                // One framing everywhere: a row's minutes are the drive AWAY from it, which
                // is how the sample sheet reads and how the modal is typed. Storing the
                // inbound drive instead meant the number an operator typed against DHL
                // Ardiya came back on the Kuwait Airways block, so the modal and the
                // shipment details never agreed. _retimeTrip lays each block out from the
                // stop before it, which is where the drive to it is now recorded.
                const legs = {};
                // A camp keeps its minutes against the run, since no block does.
                const camps = {};
                (previewStops || []).forEach((stop) => {
                    if (stop.is_accommodation_origin && stop.place) {
                        camps[stop.place] = {
                            transit_minutes: parseInt(stop.transit_minutes, 10) || 0,
                            buffer_minutes: parseInt(stop.buffer_minutes, 10) || 0,
                        };
                    }
                });
                // Everything the run's timing is built from, in one place: the moment it
                // leaves the camp, and the minutes of the legs that have no block. The
                // departure is a decision the dispatcher made - it has to survive a
                // reload, and it cannot be read back off the blocks because the first
                // block is the first SITE, which the bus reaches after the camp leg.
                const anchorMs = (runStartMs === null || runStartMs === undefined
                    ? lastEnd.getTime() : runStartMs) + (departureShiftMs || 0);
                // The ride home: the last thing the bus does and the moment the run is
                // over, which no card row records because no card is dropped there.
                const homeStop = (previewStops || []).find((stop) => stop.kind === 'home');
                this.legTimings = {
                    ...(this.legTimings || {}),
                    [tripId]: {
                        departure: new Date(anchorMs).toISOString(),
                        arrival: homeStop
                            ? new Date(anchorMs + homeStop.arrives_offset * 1000).toISOString()
                            : null,
                        home: homeStop ? {
                            place: homeStop.place,
                            transit_minutes: parseInt(homeStop.transit_minutes, 10) || 0,
                            buffer_minutes: parseInt(homeStop.buffer_minutes, 10) || 0,
                        } : null,
                        camps,
                    },
                };
                (previewStops || []).forEach((stop) => {
                    // `serves`, not `cards`: a return card is listed at its collection stop
                    // AND at the home stop, and home carries no minutes - so keying on
                    // every card a stop mentions handed every return leg 0 transit and 0
                    // buffer. The server names the serving stop by the same rule it stamps
                    // the saved row with, so the two cannot drift.
                    (stop.serves || []).forEach((shipment) => { legs[shipment] = stop; });
                });
                const shipmentOf = (cardId) => String(cardId || '').replace(/^TSHIP-/, '');

                // A block for the joining card, if one is joining. Reopening the modal on
                // a run already on the lane adds no stop - it only re-times the ones
                // there (AC6).
                if (newCard) {
                    const adj = legs[shipmentOf(newCard.id)] || {};
                    // Placed at the tail of the run and then timed by _retimeTrip below, so
                    // the merged block and the blocks it joins are spaced by one rule.
                    self.swimItems.push({
                        id: `${newCard.id}_MIX_${uid}`, cardId: newCard.id, vehicleId,
                        direction, start: new Date(lastEnd), end: new Date(lastEnd),
                        headcount: newCard.headcount, conflict: false,
                        transitMinutes: self._legTransit(adj),
                        bufferMinutes: parseInt(adj.buffer_minutes, 10) || 0,
                        // A merged block belongs to the run it joined, name and all - without
                        // this the new card saved with a blank Trip Name while every block
                        // beside it carried one.
                        tripName: existingItems.find((i) => i.tripName)?.tripName || null,
                        tripId, stopIndex: order.indexOf(newCard.id) + 1 || existingItems.length + 1
                    });
                }

                // The legs the operator adjusted higher up the run belong to their own
                // blocks: only the block carrying them is saved with them, and only a
                // saved block can seed the next merge or reach the manifest.
                self.swimItems.forEach((item) => {
                    const leg = legs[shipmentOf(item.cardId)];
                    if (!leg || item.tripId !== tripId) return;
                    item.transitMinutes = self._legTransit(leg);
                    item.bufferMinutes = parseInt(leg.buffer_minutes, 10) || 0;
                });

                const allTrip = self.swimItems.filter((i) => i.tripId === tripId);
                allTrip.forEach((i) => { i.totalStops = allTrip.length; });

                // The minutes are not a note about the run, they ARE its timing: editing the
                // first leg has to move the first block. Without this the modal accepted
                // 60/10 for a stop already on the lane, showed the itinerary they imply,
                // and then left the block sitting on the 60/15 it was dropped with
                // (feedback on WI-002074).
                // The lane is a drawing of the itinerary the modal just showed, so it is
                // drawn from that itinerary's own numbers. Re-walking it here is what let
                // the two disagree: the modal said one thing, the blocks said another,
                // and the departure appeared to move on its own.
                const stopOf = {};
                (previewStops || []).forEach((stop) => {
                    (stop.serves || []).forEach((shipment) => { stopOf[shipment] = stop; });
                });
                let placed = false;
                self.swimItems.forEach((item) => {
                    if (item.tripId !== tripId) return;
                    const stop = stopOf[shipmentOf(item.cardId)];
                    if (!stop || stop.arrives_offset === undefined) return;
                    item.start = new Date(anchorMs + stop.departs_offset * 1000);
                    item.end = new Date(anchorMs + stop.arrives_offset * 1000);
                    placed = true;
                });
                if (placed) {
                    self.swimItems = [...self.swimItems];
                } else {
                    // No itinerary to copy (an older preview): fall back to walking it.
                    self._retimeTrip(tripId);
                }

                if (newCard) self.assignedCards.add(newCard.id);
                self.selectedPoolCard = null;
                self.checkConflicts();
                self.canSave = self.assignedCards.size > 0 || self.swimItems.length > 0;

                // The shipments are already Mixed by the time the plan is saved, so a
                // rejected save has to put them back - otherwise they return to the pool
                // describing a journey they no longer have. A run of one card was never
                // merged, so it has nothing to undo and the reload stands on its own.
                self.persistAssignments((reload) => {
                    if (!merged.merged_shipments || !merged.merged_shipments.length) {
                        reload();
                        return;
                    }
                    frappe.call({
                        method: 'one_fm.one_fm.doctype.transportation_shipment.transportation_shipment.undo_merge',
                        args: { shipments: merged.merged_shipments },
                        always: reload
                    });
                });

                frappe.show_alert({
                    message: !newCard
                        ? __('Trip re-timed — every stop moved with the legs you entered')
                        : direction === 'MIXED'
                            ? __('Trip merged — direction is now Mixed')
                            : __('Stop added — the run is timed from the legs you entered'),
                    indicator: 'green'
                });
            },

            // The order the operator has a run in: where each block sits on the lane,
            // which is what drag-to-reorder in the drawer rewrites. stopIndex only
            // breaks ties - it is the PHYSICAL stop number the server stamps from the
            // itinerary, camp stops included, so it cannot lead.
            _inRunOrder(items) {
                return [...(items || [])].sort(
                    (a, b) => (new Date(a.start) - new Date(b.start))
                        || (a.stopIndex || 0) - (b.stopIndex || 0)
                );
            },

            // Reopen the Trip Builder on a run already on the lane (AC6), so its
            // departure and per-leg minutes can be changed without taking the run apart
            // and dropping it again. Nothing is merged in: the same modal is the run's
            // own editor, and Confirm & Apply re-times its blocks by the same rule it
            // uses after a merge, so the canvas and the drawer stay in step.
            //
            // The whole run, in the order the RHS drawer lists it - the modal has to open
            // on the sequence the operator is looking at.
            editSelectedTrip() {
                const item = this.selectedItem;
                if (!item || !item.tripId) return;
                const stops = this._inRunOrder(
                    this.swimItems.filter(i => i.tripId === item.tripId)
                );
                // A single-stop run is timeable now: the
                // preview builds its camp -> site -> home shape from the one card, so the
                // outbound drive AND the run back to base both have a leg to be timed on.
                // Only the MERGE still needs two cards, and Confirm skips it for a run of
                // one. The guard used to send the operator away to Merge into Trip.
                if (!stops.length) return;
                this._openMergeTripModal(null, stops, item.vehicleId);
            },

            // Which way a block's own riders travel, whatever a merge did to the block.
            // The server resolves this from pre_merge_trip_direction and hands it over on
            // the card, so the canvas does not have to guess it back from a MIXED label.
            _ownDirection(item) {
                const card = this.planData.shipment_cards.find((c) => c.id === item.cardId);
                return (card && (card.own_direction || card.direction)) || item.direction;
            },

            // Re-draw a trip's blocks from the per-leg minutes its stops carry. Stop 1
            // keeps the shift moment it was placed on; every later stop is driven forward
            // from the one before it - dwell at the previous stop, then the drive.
            // ── A run's own two ends, and when NOT to believe them ───────────────
            // The camp departure and the ride home are stored against the trip rather
            // than on any block, so they can fall out of step with the stops - a reorder
            // used to re-time the stops and leave the pair where it was. A run then drew
            // from a departure that morning to a stop that evening, and the drawer
            // printed a negative duration from the same pair.
            //
            // The reorder now moves them (see _reorderStop), but a plan saved BEFORE that
            // still carries a stale pair, so the reads refuse one that cannot describe
            // this run: a bus leaves before its first stop and gets home after its last.
            // A pair failing that came from a different timing, and both halves are
            // dropped together rather than half-trusted.
            _legEdges(tripId, spanStartMs, spanEndMs) {
                const held = (this.legTimings || {})[tripId] || {};
                const ms = (stamp) => {
                    const at = stamp ? new Date(stamp).getTime() : NaN;
                    return isNaN(at) ? null : at;
                };
                const departure = ms(held.departure);
                const arrival = ms(held.arrival);

                const departsTooLate = departure !== null && spanStartMs !== null
                    && departure > spanStartMs;
                const arrivesTooEarly = arrival !== null && spanEndMs !== null
                    && arrival < spanEndMs;
                if (departsTooLate || arrivesTooEarly) return { departure: null, arrival: null };

                return { departure, arrival };
            },

            // ── The three moments the drawer reads a run by ──
            tripStartsAt() {
                const stops = this.selectedTripStops;
                if (!stops.length) return this.selectedTripLegs.departure || null;
                const spanStart = Math.min(...stops.map(s => new Date(s.item.start).getTime()));
                const spanEnd = Math.max(...stops.map(s => new Date(s.item.end).getTime()));
                const edges = this._legEdges(this.selectedItem && this.selectedItem.tripId,
                                             spanStart, spanEnd);
                return new Date(edges.departure ?? spanStart).toISOString();
            },

            lastStopEndsAt() {
                const stops = this.selectedTripStops;
                return stops.length
                    ? new Date(stops[stops.length - 1].item.end).toISOString() : null;
            },

            tripEndsAt() {
                const stops = this.selectedTripStops;
                if (!stops.length) return this.selectedTripLegs.arrival || this.lastStopEndsAt();
                const spanStart = Math.min(...stops.map(s => new Date(s.item.start).getTime()));
                const spanEnd = Math.max(...stops.map(s => new Date(s.item.end).getTime()));
                const edges = this._legEdges(this.selectedItem && this.selectedItem.tripId,
                                             spanStart, spanEnd);
                return new Date(edges.arrival ?? spanEnd).toISOString();
            },

            // A stored Time reads back as HH:MM:SS; the drawer shows clock times.
            fmtClock(value) {
                return value ? String(value).slice(0, 5) : '\u2014';
            },

            campLegPlaces() {
                return Object.keys(this.selectedTripLegs.camps || {});
            },

            campLegMinutes() {
                // One run can load at more than one camp; the drive to the first site is
                // everything the bus does before it, which is the sum of those legs.
                return Object.values(this.selectedTripLegs.camps || {}).reduce(
                    (total, held) => ({
                        transit: total.transit + (parseInt(held.transit_minutes, 10) || 0),
                        buffer: total.buffer + (parseInt(held.buffer_minutes, 10) || 0),
                    }),
                    { transit: 0, buffer: 0 }
                );
            },

            // A stop's minutes are the dwell there and the drive AWAY from it, so the
            // second time on its row is when the bus reaches the NEXT place - which read
            // as this stop's own arrival and put the whole run one stop out of step.
            nextStopName(stop) {
                const stops = this.selectedTripStops;
                const at = stops.findIndex((s) => s.item.id === stop.item.id);
                const next = at >= 0 ? stops[at + 1] : null;
                if (next) {
                    return next.card.site_location || next.card.stop_location || __('Next Stop');
                }
                return (this.selectedTripLegs.home || {}).place || __('Camp');
            },

            firstStopName() {
                const stops = this.selectedTripStops;
                return stops.length
                    ? (stops[0].card.site_location || stops[0].card.stop_location
                        || __('First Stop'))
                    : __('First Stop');
            },

            firstStopStartsAt() {
                const stops = this.selectedTripStops;
                return stops.length ? new Date(stops[0].item.start).toISOString() : null;
            },

            rideHomeMinutes() {
                // Nothing to show when the last drop was already at the camp: the bus is
                // home, and a zero-minute leg on the drawer is noise.
                const home = this.selectedTripLegs.home;
                if (!home) return 0;
                return (parseInt(home.transit_minutes, 10) || 0)
                    + (parseInt(home.buffer_minutes, 10) || 0);
            },

            _retimeTrip(tripId) {
                // In the order the operator has the run: re-timing lays each stop out
                // after the one before it, so walking it in stopIndex order would undo a
                // drag-to-reorder the moment any leg was re-timed.
                const stops = this._inRunOrder(
                    this.swimItems.filter((i) => i.tripId === tripId)
                );
                if (!stops.length) return;

                const MIN_BLOCK_MS = 5 * 60000;     // a block thinner than this is unclickable
                // One rule, the server's: a stop's buffer and transit are the leg that
                // BRINGS the bus to it, so Arrival = Departure + Buffer + Transit and the
                // next stop departs when this one is done. Anything else here made the
                // lane disagree with the modal that had just been confirmed.
                const span = (item) => {
                    const minutes = (parseInt(item.transitMinutes, 10) || 0)
                        + (parseInt(item.bufferMinutes, 10) || 0);
                    // A stop that was never timed keeps the width it already has, so a
                    // trip saved before the minutes were persisted is not collapsed.
                    return Math.max(
                        minutes ? minutes * 60000 : new Date(item.end) - new Date(item.start),
                        MIN_BLOCK_MS
                    );
                };

                let cursor = new Date(stops[0].start).getTime();
                stops.forEach((item) => {
                    item.start = new Date(cursor);
                    item.end = new Date(cursor + span(item));
                    cursor = item.end.getTime();
                });

                this.swimItems = [...this.swimItems];   // Vue reactivity
            },

            // ── Chain a card as the next stop on an existing trip ──
            _chainToTrip(newCard, existingItems, vehicleId, presetTransitMin) {
                const self = this;

                // ── Seats on the run being joined ──
                // The run this card is joining, not every run near the card's own shift
                // window: a bus that emptied at 06:05 has no passengers left to hold
                // when the 06:35 run boards, so pooling the two refused a seat that was
                // free.
                //
                // The run is measured leg by leg, so a card joining one going the other
                // way is judged on the seats that are actually free where its riders
                // board - not on the run's total. Adding the two instead is what turned
                // a legitimate return-onto-an-outbound-run drop into an error dialog
                // where the Trip Builder belonged.
                const vehicle = this.planData.vehicles.find(v => v.id === vehicleId);
                if (vehicle) {
                    const { total, blockers } = this.seatLoad(
                        vehicleId,
                        this.mergedOccupancy(existingItems, newCard),
                        { joining: existingItems }
                    );
                    if (total > this.passengerSeats(vehicle)) {
                        this.flashShell();
                        frappe.throw(this.capacityMessage(newCard.headcount, vehicle, blockers));
                        return;
                    }
                }

                // dropping a card onto a lane that already has a block is a merge,
                // and a merge is a decision - it changes the run's direction, re-times every
                // stop after it and can put the bus over its seats. The modal is where the
                // operator sees all three before committing, instead of the card being
                // silently re-timed on a default 30-minute transit.
                // A merge is a merge however the operator got here: skipping this when a
                // transit time arrived with the call meant the trip picker's own merges
                // never reached merge_trip_shipments.
                if (self._isMergeDrop(newCard, existingItems)) {
                    self._openMergeTripModal(newCard, existingItems, vehicleId);
                    return;
                }

                // Find or create trip ID
                let tripId = existingItems.find(i => i.tripId)?.tripId;
                const existingTripName = existingItems.find(i => i.tripName)?.tripName || null;
                if (!tripId) {
                    tripId = `TRIP_${vehicleId}_${Math.random().toString(36).slice(2, 8)}`;
                    existingItems
                        .sort((a, b) => new Date(a.start) - new Date(b.start))
                        .forEach((item, idx) => {
                            item.tripId = tripId;
                            item.stopIndex = idx + 1;
                        });
                }

                // Shared placement logic (transitMin = travel, dwellMin = buffer at prev stop)
                const doChain = (transitMin, dwellMin) => {
                    const dwellMs = (dwellMin != null ? dwellMin : 0) * 60000;
                    const transitMs = Math.max((transitMin != null ? transitMin : 30), 5) * 60000; // min 5min block for visibility
                    const lastEnd = new Date(Math.max(
                        ...existingItems.map(i => new Date(i.end).getTime())
                    ));
                    const totalStops = self.swimItems.filter(i => i.tripId === tripId).length;

                    // Buffer gap after last stop before transit begins
                    const segStart = new Date(lastEnd.getTime() + dwellMs);
                    const segEnd = new Date(segStart.getTime() + transitMs);
                    const uid = Math.random().toString(36).slice(2, 10);

                    self.swimItems.push({
                        id: `${newCard.id}_${newCard.direction === 'RETURN' ? 'RET' : 'OUT'}_${uid}`, cardId: newCard.id, vehicleId,
                        direction: newCard.direction || 'OUTBOUND', start: segStart, end: segEnd,
                        headcount: newCard.headcount, conflict: false,
                        transitMinutes: transitMin != null ? transitMin : 0,
                        bufferMinutes: dwellMin != null ? dwellMin : 0,
                        tripId, tripName: existingTripName, stopIndex: totalStops + 1
                    });

                    const allTrip = self.swimItems.filter(i => i.tripId === tripId);
                    allTrip.forEach(i => { i.totalStops = allTrip.length; });

                    self.assignedCards.add(newCard.id);
                    self.selectedPoolCard = null;
                    self.checkConflicts();
                    self.canSave = self.assignedCards.size > 0;
                    self.persistAssignments();

                    const bufferNote = dwellMin > 0 ? ` +${dwellMin}min buffer` : '';
                    frappe.show_alert({
                        message: `Stop ${totalStops + 1}: ${newCard.site_location} (${transitMin}min transit${bufferNote})`,
                        indicator: 'green'
                    }, 4);
                };

                // If transit time was already specified (from multi-trip picker), skip dialog
                if (presetTransitMin != null) {
                    doChain(presetTransitMin, 0);
                    return;
                }

                // Otherwise show transit time dialog with buffer field
                const lastItem = existingItems
                    .sort((a, b) => new Date(a.end) - new Date(b.end))
                    .slice(-1)[0];
                const lastCard = this.planData.shipment_cards.find(c => c.id === lastItem.cardId);
                const lastSiteName = lastCard ? lastCard.site_location : 'previous stop';
                const seatInfo = vehicle
                    ? ` (${this.passengerSeats(vehicle)} passenger seats, ${this.seatLoad(vehicleId, this.mergedOccupancy(existingItems, newCard), { joining: existingItems }).total} needed)`
                    : '';

                const d = new frappe.ui.Dialog({
                    title: `Transit to ${newCard.site_location}`,
                    fields: [
                        {
                            fieldtype: 'HTML',
                            options: `<p style="margin:0 0 12px;color:#555;font-size:13px">
                                How long from <strong>${lastSiteName}</strong>
                                to <strong>${newCard.site_location}</strong>?${seatInfo}</p>`
                        },
                        {
                            fieldtype: 'Int', fieldname: 'transit_min',
                            label: 'Transit Time (minutes)',
                            default: DEFAULT_TRANSIT_MIN, reqd: 1,
                            description: 'Driving time between stops'
                        },
                        { fieldtype: 'Column Break' },
                        {
                            fieldtype: 'Int', fieldname: 'dwell_min',
                            label: 'Dwell/Buffer Time (minutes)',
                            default: DEFAULT_BUFFER_MIN,
                            description: 'Loading/unloading time at previous stop before departing'
                        }
                    ],
                    primary_action_label: 'Add Stop',
                    primary_action(vals) {
                        d.hide();
                        doChain(vals.transit_min, vals.dwell_min || 0);
                    }
                });
                d.show();
            },

            // A red pulse across the board, so a refusal is felt as well as read.
            flashShell() {
                const shell = document.getElementById('rp-shell');
                if (!shell) return;
                shell.style.transition = 'background-color 0.2s';
                shell.style.backgroundColor = '#ffebee';
                setTimeout(() => { shell.style.backgroundColor = ''; }, 400);
            },

            // ── When two runs are on the road together ──────────────────────
            // Seconds past midnight of a lane timestamp, read in the site's own clock so
            // it agrees with every time the board prints (fmtTime).
            _clockSeconds(value) {
                const d = new Date(value);
                if (isNaN(d.getTime())) return null;
                const [h, m, s] = d.toLocaleTimeString('en-GB', {
                    hour: '2-digit', minute: '2-digit', second: '2-digit',
                    hour12: false, timeZone: 'Asia/Kuwait'
                }).split(':').map(Number);
                return ((h % 24) * 3600 + m * 60 + s);
            },

            // The daily window a run occupies. Mirrors _row_time_window on the server:
            // the DATE half of a lane timestamp is the multi-day lock lifespan (TR-8),
            // not the day the bus runs, so two runs are only ever compared by the hour
            // they are on the road. Comparing raw epochs made a run whose lock began
            // last month invisible to the seat check, and pooled two runs the moment
            // their stored dates happened to agree.
            _dayWindow(start, end) {
                const DAY = 86400;
                let from = this._clockSeconds(start);
                let to = this._clockSeconds(end);
                if (from === null && to === null) return { from: 0, to: DAY };
                if (from === null) from = 0;
                if (to === null) to = DAY;
                if (to <= from) to += DAY;      // a run over midnight (22:00 -> 01:00)
                return { from, to };
            },

            // True when two runs put passengers on the same bus at the same moment.
            // Windows that merely touch do not - a bus can turn straight around.
            // Circular over the day so a run past midnight still meets an early-morning
            // one. Mirrors _trips_share_the_road.
            _sharesTheRoad(a, b) {
                if (!a || !b) return false;
                const DAY = 86400;
                return [-DAY, 0, DAY].some(shift => a.from < b.to + shift && b.from + shift < a.to);
            },

            // What the run would carry once this card joins it, walked as the stops the
            // bus actually makes.
            //
            // A run that both drops off and picks up never has all its stops aboard at
            // once - the seats an outward load vacates are what a return load boards
            // into - so adding the card's riders to the run's total refused merges the
            // bus can make (WI-002160, and the return-card-onto-an-outbound-run drop in
            // WI-002401). For a run going one way it is simply the sum, which is right:
            // everybody is aboard together.
            mergedOccupancy(stops, card) {
                const merged = stops.concat([{
                    cardId: card.id,
                    direction: card.direction || 'OUTBOUND',
                    headcount: card.headcount || 0,
                    stopIndex: Math.max(0, ...stops.map(i => i.stopIndex || 0)) + 1
                }]);
                return this.tripOccupancy({
                    direction: this.runDirection(merged),
                    headcount: merged.reduce((sum, i) => sum + (i.headcount || 0), 0),
                    stops: merged
                });
            },

            // What the bus is asked to hold, given a load of `occupancy` going on it.
            //
            // One trip is one bus run (AC5): a run that put its passengers down at 06:05
            // is empty when the 06:35 run boards, so sequential runs never see each
            // other's riders. Only runs whose DAILY windows really do overlap are added
            // together - those are on the road at once - which is the rule
            // _peak_concurrent_headcount applies on save.
            //
            // `joining` is the swim items the load is going onto, so the run they belong
            // to is not counted twice; a load starting a run of its own passes only the
            // `window` it will occupy. Pooling every run that overlapped the CARD's own
            // shift window instead refused a drop while naming two sequential runs the
            // operator was never aiming at.
            seatLoad(vehicleId, occupancy, { joining, window } = {}) {
                const ids = new Set((joining || []).map(i => i.id));
                const trips = this._getLogicalTrips(vehicleId);
                const target = ids.size
                    ? trips.find(t => t.stops.some(s => ids.has(s.id)))
                    : null;
                const road = target ? target.window : window;
                const others = trips.filter(
                    t => t !== target && this._sharesTheRoad(road, t.window)
                );
                return {
                    total: occupancy + others.reduce((sum, t) => sum + t.occupancy, 0),
                    blockers: target ? [target, ...others] : others
                };
            },

            // Offer the split when the card is bigger than the seats this drop can
            // have, then carry on. Returns true when the split was offered, so the
            // caller stops and resumes from `next` once the roster has moved.
            //
            // `joining` is the run the card is going onto, or null for a run of its own -
            // that is the whole difference between the three endings of handleDrop.
            _splitIfOver(card, vehicle, joining, next) {
                const free = this._seatsAvailableFor(card, vehicle.id, joining);
                if (card.headcount <= free) return false;
                this._openSplitModal(card, vehicle, { joining, free, onSplit: next });
                return true;
            },

            // How many of THIS card's staff can ride on this drop.
            //
            // For a run of its own that is the whole bus. For a card joining a run it is
            // the most of them the merged run can carry - and that is not the bus minus
            // what the run already holds, because how many fit depends on WHEN they
            // board. A return card joining an outbound run takes the seats the outward
            // load has already got out of, so a run that is full outbound can still
            // carry it; subtracting the run's peak answered zero and put a split, or a
            // "No Seats Free", in front of a merge that fits perfectly well.
            //
            // So the question is asked as the seat check asks it - the largest headcount
            // whose merged run still fits, measured with the same leg walk - rather than
            // re-derived per direction. The gate, the size the split keeps and the
            // refusal downstream then cannot disagree, whatever shape the run is.
            _seatsAvailableFor(card, vehicleId, joining) {
                const vehicle = this.planData.vehicles.find(v => v.id === vehicleId);
                if (!vehicle) return 0;
                const seats = this.passengerSeats(vehicle);
                if (!joining || !joining.length) return seats;

                const fits = (headcount) => this.seatLoad(
                    vehicleId,
                    this.mergedOccupancy(joining, { ...card, headcount }),
                    { joining }
                ).total <= seats;

                if (fits(card.headcount)) return card.headcount;

                // Monotone in headcount - a bigger load can only raise the peak - so the
                // largest one that fits is a binary search away.
                let lo = 0, hi = card.headcount;
                while (lo < hi) {
                    const mid = Math.ceil((lo + hi) / 2);
                    if (fits(mid)) lo = mid; else hi = mid - 1;
                }
                return lo;
            },

            // ── Time-aware peak load helper ─────────────────────────────────
            // The trips a vehicle actually runs today. One tripId is one bus run, however
            // its stops are headed: keying the direction in as well split a chained run
            // into two overlapping pseudo-trips, so the seat check added the same bus to
            // itself. A run that both drops off and picks up is measured leg
            // by leg instead.
            _getLogicalTrips(vehicleId) {
                const vi = this.swimItems.filter(i => i.vehicleId === vehicleId && this._liveToday(i));
                const tripsMap = {};
                let soloIdx = 0;

                vi.forEach(item => {
                    const key = item.tripId || `_solo_${soloIdx++}`;
                    if (!tripsMap[key]) {
                        tripsMap[key] = {
                            tripId: item.tripId || null,
                            start: new Date(item.start).getTime(),
                            end: new Date(item.end).getTime(),
                            headcount: item.headcount || 0,
                            direction: item.direction,
                            tripName: item.tripName || null,
                            stops: [item]
                        };
                    } else {
                        tripsMap[key].start = Math.min(tripsMap[key].start, new Date(item.start).getTime());
                        tripsMap[key].end = Math.max(tripsMap[key].end, new Date(item.end).getTime());
                        tripsMap[key].headcount += (item.headcount || 0);
                        tripsMap[key].tripName = tripsMap[key].tripName || item.tripName || null;
                        tripsMap[key].stops.push(item);
                    }
                });

                // A merged trip's stops are not all aboard at once, so its headcount is a
                // total the bus is never asked to hold. Summing it painted a merged block
                // purple for overcapacity on a run that fits.
                const trips = Object.values(tripsMap);
                trips.forEach(t => {
                    t.direction = this.runDirection(t.stops);
                    t.occupancy = this.tripOccupancy(t);
                    // The hours it is on the road, which is what decides whether another
                    // run shares them. Its calendar date is a lock lifespan, not a day.
                    t.window = this._dayWindow(t.start, t.end);
                });
                return trips;
            },

            // Which way a whole run travels — every seat check reads it through here.
            // Stops that do not all agree make it mixed whatever each one is labelled:
            // only the Merge Trip modal ever writes MIXED onto a stop.
            runDirection(stops) {
                if (!stops || !stops.length) return 'OUTBOUND';
                const first = stops[0].direction || 'OUTBOUND';
                return stops.some(s => (s.direction || 'OUTBOUND') !== first) ? 'MIXED' : first;
            },

            // What is left of a run after a stop leaves it may no longer be Mixed
            // (AC3). The merge stamped MIXED on every stop, so reading the stops back
            // answers MIXED for ever - the real answer is each remaining card's OWN
            // heading. Re-stamping them is what updates the block colour, the prefix
            // arrow and the RHS badge, all of which read item.direction.
            //
            // Only a run currently marked Mixed is re-read, and only when every stop
            // still has a card on the board to read a heading from: a stop whose card
            // has gone has no own direction, and guessing one would quietly relabel a
            // genuinely mixed run as Outbound.
            _resyncTripDirection(tripId) {
                if (!tripId) return;
                const stops = this.swimItems.filter(i => i.tripId === tripId);
                if (!stops.length || !stops.every(i => i.direction === 'MIXED')) return;
                if (!stops.every(i => this.planData.shipment_cards.some(c => c.id === i.cardId))) return;

                const headings = stops.map(i => this.cardOwnDirection(i));
                if (headings.some(h => h !== headings[0])) return;   // still mixed

                stops.forEach(i => { i.direction = headings[0]; });
                this.swimItems = [...this.swimItems];               // Vue reactivity
            },

            // The most passengers one trip ever has aboard. Mirrors _trip_peak on the
            // server so the lane and the save agree about whether a run fits.
            tripOccupancy(trip) {
                if (trip.direction !== 'MIXED') return trip.headcount;

                // The order the operator has the run in, the same one the server walks.
                // Sorting on stopIndex alone read the physical stop number the save
                // stamps from the itinerary, so a reordered run was walked in its old
                // order and the lane and the save could reach different peaks.
                const boards = (item) => this.cardOwnDirection(item) === 'RETURN';
                const ordered = this._inRunOrder(trip.stops);

                // Stops that start at the same time of day are served drop-off first,
                // as the server does (arrival_order): at a handover the outbound card
                // alights before the return card boards, whichever is listed first.
                // The tie is read off the clock, not the stamp - the stored date half
                // is a lock lifespan, not the day the bus runs, and the stamps are UTC
                // while the board shows Kuwait time. _inRunOrder is left as it is: the
                // drawer and the modal read it too.
                const stops = [];
                for (let i = 0; i < ordered.length;) {
                    const at = this._clockSeconds(ordered[i].start);
                    let j = i + 1;
                    // A stop with no stamp (a card being tried on the run) ties with nothing.
                    while (at !== null && j < ordered.length
                           && this._clockSeconds(ordered[j].start) === at) j++;
                    const tied = ordered.slice(i, j);
                    stops.push(...tied.filter(s => !boards(s)), ...tied.filter(boards));
                    i = j;
                }

                // Everyone the trip carries out of the camp is aboard before stop 1.
                let onBoard = stops.reduce((n, s) => n + (boards(s) ? 0 : (s.headcount || 0)), 0);
                let peak = onBoard;
                stops.forEach(s => {
                    // Alighting first: the seats a load vacates are what the next boards into.
                    onBoard += boards(s) ? (s.headcount || 0) : -(s.headcount || 0);
                    peak = Math.max(peak, onBoard);
                });
                return peak;
            },

            // The driver's report time for a leg, or '' where QOA does not apply. Only the
            // leg that leaves the accommodation carrying outward riders has one: an
            // intermediate pickup and a return leg heading home are neither (AC 1.2).
            stopQoaTime(stop) {
                if (!stop || stop.stopNum !== 1) return '';
                if (this.cardOwnDirection(stop.item) === 'RETURN') return '';
                const buffer = (this.planData.qoa_buffer_minutes || 0) * 60000;
                return this.fmtTime(new Date(stop.item.start).getTime() - buffer);
            },

            // Whole days between a run's first departure and this stop's arrival, so a leg
            // that crosses midnight says so instead of reading as though it landed earlier
            // the same morning (AC 1.6).
            stopDayOffset(stop) {
                const stops = this.selectedTripStops || [];
                if (!stops.length || !stop) return 0;
                const first = new Date(stops[0].item.start).getTime();
                const arrival = new Date(stop.item.end).getTime();
                return Math.max(0, Math.floor((arrival - first) / 86400000));
            },

            // Which way one stop's own riders travel. A merged card reads MIXED, so the
            // answer comes from the direction the merge recorded (own_direction).
            cardOwnDirection(item) {
                const card = this.planData.shipment_cards.find(c => c.id === item.cardId);
                const own = card && card.own_direction;
                return own || (item.direction === 'RETURN' ? 'RETURN' : 'OUTBOUND');
            },

            // How many passengers a vehicle may carry — its Max Passenger Capacity,
            // which the Vehicle record derives from its seat count and whether that
            // count includes the driver. The canvas used to compare
            // against the raw seat count while the save reserved a seat, so a
            // last-seat run passed the drop and was then refused. Every seat check
            // here goes through this.
            passengerSeats(vehicle) {
                if (!vehicle) return 0;
                if (vehicle.max_passenger_capacity != null) return vehicle.max_passenger_capacity;
                return Math.max((vehicle.seats || 0) - (vehicle.custom_includes_driver_seat ? 1 : 0), 0);
            },

            // One wording for every seat refusal, naming the limit the check actually
            // applied rather than the size of the bus.
            capacityMessage(headcount, vehicle, blockers) {
                const base = __(
                    'Capacity Exceeded: cannot assign {0} employees to {1} — it takes {2} passengers.',
                    [headcount, this.vehicleString(vehicle), this.passengerSeats(vehicle)]
                );

                // Name the runs the seats are counted against, and say why each one
                // counts: it is the run being loaded, or a run on the road at the same
                // hour. The refusal used to name only the bus, and every run whose
                // window merely touched the card's shift got pooled in - so the run
                // named was routinely not the one the operator was aiming at, and the
                // message could not be acted on.
                const named = (blockers || [])
                    .filter(t => t && t.occupancy)
                    .map(t => __('{0} ({1} aboard, {2}–{3})', [
                        t.tripName || __('an unnamed run'),
                        t.occupancy,
                        this.fmtTime(t.start),
                        this.fmtTime(t.end)
                    ]));
                if (!named.length) return base;

                return `${base} ${__('Counted for this drop: {0}. A run at another hour on this lane is not counted against it.', [named.join(', ')])}`;
            },

            // ─ Place card + direction picker ─────────────────────────────

            // Check which directions are already on the timeline for a card
            placedDirections(cardId) {
                const dirs = new Set();
                this.swimItems.forEach(i => {
                    if (i.cardId === cardId) dirs.add(i.direction);
                });
                return dirs;
            },

            // Each card is now direction-specific (_OUT or _RET)
            // A card is fully assigned when it has a swim item placed
            isFullyAssigned(cardId) {
                return this.assignedCards.has(cardId);
            },

            // No longer needed — cards are direction-specific, badge is in the template
            cardAssignmentLabel(cardId) {
                return null;
            },

            // A dropped card is timed from its SHIFT, not from where the pointer let go.
            //
            // AC1 asks for the release position to seed the Initial Departure Time, and it
            // did. In use that reads as a fault rather than a feature: a 17:00 card has to
            // reach site BY 17:00, so it leaves the camp at 16:40, and releasing it
            // anywhere else offered a departure with no operational meaning - one tester
            // dropped a 17:00 card and was shown 12:34. Worse, the block itself still went
            // to 16:40, so the modal and the lane disagreed until Confirm re-timed them,
            // and cancelling left them disagreeing for good.
            //
            // So the release point decides WHICH LANE, and nothing else. The departure
            // comes from the same place the block does - the arrival anchor less buffer
            // and transit - which is why the two now always agree. Deviation from AC1,
            // agreed with the requester; flagged for the BA on the PR.
            placeCard(card, vehicleId) {
                const self = this;
                const isOutbound = card.direction === 'OUTBOUND';
                const dirLabel = isOutbound ? 'Outbound (→ To Site)' : 'Return (← From Site)';

                // ── Duration dialog with buffer + transit ──
                const d = new frappe.ui.Dialog({
                    title: `Assign ${dirLabel} — ${card.site_location}`,
                    fields: [
                        {
                            fieldtype: 'HTML',
                            options: `<p style="margin:0 0 12px;color:#555;font-size:13px">
                                <strong>${card.shift_name}</strong><br>
                                ${card.headcount} employee(s) · Shift ${self.fmtISO(card.shift_start)} – ${self.fmtISO(card.shift_end)}<br>
                                Direction: <strong>${dirLabel}</strong></p>`
                        },
                        {
                            fieldtype: 'Data', fieldname: 'trip_name',
                            label: 'Trip Name', reqd: 1,
                            description: 'Auto-generated sequential trip name.',
                            default: self.generateTripName(vehicleId),
                            read_only: 1
                        },
                        { fieldtype: 'Section Break' },
                        {
                            fieldtype: 'Int', fieldname: 'buffer_min',
                            label: 'Buffer Time (minutes)',
                            description: isOutbound
                                ? 'Time for loading employees at accommodation'
                                : 'Time for loading employees at site',
                            // The dispatchers' own baseline for a new trip (
                            // AC1). It carries straight through to the Trip Builder's
                            // first leg, so the number seen here is the number timed.
                            default: DEFAULT_BUFFER_MIN, reqd: 1
                        },
                        {
                            fieldtype: 'Column Break'
                        },
                        {
                            fieldtype: 'Int', fieldname: 'duration_min',
                            label: 'Transit Time (minutes)',
                            description: isOutbound
                                ? 'Driving time from accommodation to site'
                                : 'Driving time from site to accommodation',
                            default: DEFAULT_TRANSIT_MIN, reqd: 1
                        },
                        { fieldtype: 'Section Break', label: 'Multi-Day Vehicle Lock' },
                        {
                            fieldtype: 'Datetime', fieldname: 'start_datetime',
                            label: 'Start Date Time',
                            description: 'First day this run holds the vehicle. Defaults to the card\'s From Date (or today).',
                            default: self._defaultLockStart(card)
                        },
                        { fieldtype: 'Column Break' },
                        {
                            fieldtype: 'Datetime', fieldname: 'end_datetime',
                            label: 'End Date Time',
                            description: 'Last day this run holds the vehicle. Leave blank for a continuous (open-ended) run.',
                            default: self._defaultLockEnd(card)
                        }
                    ],
                    primary_action_label: __('Open Trip Builder'),
                    primary_action(vals) {
                        // ── Validate the multi-day lock window before placing ──
                        const startDt = vals.start_datetime || '';
                        const endDt = vals.end_datetime || '';
                        if (startDt) {
                            const today = frappe.datetime.get_today();
                            if (startDt.slice(0, 10) < today) {
                                frappe.throw('Start Date Time cannot be in the past.');
                                return;
                            }
                        }
                        if (startDt && endDt && startDt > endDt) {
                            frappe.throw('Start Date Time must be on or before End Date Time.');
                            return;
                        }
                        // Block a date range that overlaps an existing multi-day
                        // lock on this vehicle — including future reservations —
                        // before the drop is committed (mirrors the backend).
                        const newFrom = startDt ? startDt.slice(0, 10) : frappe.datetime.get_today();
                        const newTo = endDt ? endDt.slice(0, 10) : newFrom;
                        const clash = self._overlappingLock(vehicleId, newFrom, newTo, card.id);
                        if (clash) {
                            const [cf, ct] = self._lockDateRange(clash);
                            frappe.throw(`Vehicle Reserved: ${self.vehicleLabelForItem({ vehicleId })} is already locked from ${cf} to ${ct} for an overlapping run. Choose different dates or another vehicle.`);
                            return;
                        }
                        d.hide();
                        const bufferMin = vals.buffer_min || DEFAULT_BUFFER_MIN;
                        const transitMin = vals.duration_min || DEFAULT_TRANSIT_MIN;
                        self._doPlace(card, vehicleId, transitMin * 60000, isOutbound,
                            !isOutbound, bufferMin * 60000, vals.trip_name || '',
                            startDt, endDt);

                        // The card is on the lane; now open the Trip Builder on it so the
                        // outbound and the drive back can be timed in one go, seeded with
                        // the minutes just entered. The block has to exist
                        // first — the Builder times a run that is already placed, and
                        // Confirm & Apply re-times these same blocks.
                        const placed = self.swimItems.filter((i) => i.cardId === card.id
                            && i.vehicleId === vehicleId);
                        if (placed.length) {
                            self._openMergeTripModal(null, placed, vehicleId, {
                                [card.id]: {
                                    transit_minutes: transitMin,
                                    buffer_minutes: bufferMin,
                                },
                            });
                        }
                    }
                });
                d.show();
            },

            // A placement is "bounded" (its lock can lapse) when it spans more than
            // one day, or when its linked shipment carries a to_date. A single-day
            // run with no to_date is an open-ended / continuous run that never
            // lapses (AC2). Mirrors the backend _expired_assigned_shipments rule so
            // the canvas and the expiry job agree on what "expired" means.
            _isBoundedItem(item) {
                const from = item.lockFrom ? String(item.lockFrom).slice(0, 10) : null;
                const to = item.lockTo ? String(item.lockTo).slice(0, 10) : null;
                if (from && to && to > from) return true;   // multi-day span
                const card = this.planData.shipment_cards.find(c => c.id === item.cardId);
                return !!(card && card.to_date);
            },

            // True when a swim item is active on the current system date. A future
            // placement (lockFrom later than today) stays hidden until its start
            // date; a bounded lapsed one (lockTo before today) drops off; a
            // continuous run is always live. This is what makes a future-dated card
            // wait for its start date and an expired one disappear (TR-8).
            _liveToday(item) {
                const t = frappe.datetime.get_today();
                if (item.lockFrom && String(item.lockFrom).slice(0, 10) > t) return false;
                if (this._isBoundedItem(item) && item.lockTo && String(item.lockTo).slice(0, 10) < t) return false;
                return true;
            },

            // Serialize a render-position Date to an ISO stamp, replacing its
            // calendar date with the lock lifespan date when one is set. The time
            // of day (the daily trip window) is preserved either way.
            _stampLifespan(renderDate, lockDate) {
                const iso = new Date(renderDate).toISOString();
                if (!lockDate) return iso;
                return lockDate + iso.slice(10);
            },

            // Default the lock window's Start Date Time to the card's From Date,
            // clamped to today: use From Date when it is today or later, otherwise
            // fall back to today so the default never lands in the past (the "cannot
            // be in the past" rule). Undated cards default to today. The time part
            // is cosmetic — the block always runs at the card's own trip time.
            _defaultLockStart(card) {
                const today = frappe.datetime.get_today();
                let day = today;
                if (card && card.from_date) {
                    const fd = String(card.from_date).slice(0, 10);
                    day = fd > today ? fd : today;
                }
                return day + ' 00:00:00';
            },

            // Default the End Date Time to the card's To Date at end of day. Undated
            // (continuous / standing) cards get a blank end — an open-ended lock.
            _defaultLockEnd(card) {
                if (card && card.to_date) return card.to_date + ' 23:59:59';
                return '';
            },

            _doPlace(card, vehicleId, durMs, placeOutbound, placeReturn, bufferMs, tripName, startDatetime, endDatetime) {
                bufferMs = bufferMs || 0;
                tripName = tripName || '';
                // The lock lifespan lives in the DATE part of the persisted
                // start_time/end_time. We carry it separately on the swim item so
                // the block still renders at today's daily trip time; persistence
                // stamps the date onto the timestamps (see persistAssignments).
                const lockFrom = startDatetime ? String(startDatetime).slice(0, 10) : null;
                const lockTo = endDatetime ? String(endDatetime).slice(0, 10) : null;
                const totalMs = bufferMs + durMs;
                const outEnd = new Date(card.outbound_window_end);
                const outStart = new Date(outEnd.getTime() - totalMs);
                const retStart = new Date(card.return_window_start);
                const retEnd = new Date(retStart.getTime() + totalMs);
                const uid = Math.random().toString(36).slice(2, 10);

                // Auto-generate a tripId if a trip name was given
                const autoTripId = tripName ? `TRIP_${vehicleId}_${uid}` : null;

                if (placeOutbound) {
                    this.swimItems.push({
                        id: `${card.id}_OUT_${uid}`, cardId: card.id, vehicleId,
                        direction: 'OUTBOUND', start: outStart, end: outEnd,
                        headcount: card.headcount, conflict: false,
                        bufferMinutes: Math.round(bufferMs / 60000),
                        transitMinutes: Math.round(durMs / 60000),
                        tripId: autoTripId, tripName: tripName || null,
                        stopIndex: 1,
                        lockFrom, lockTo
                    });
                }
                if (placeReturn) {
                    this.swimItems.push({
                        id: `${card.id}_RET_${uid}`, cardId: card.id, vehicleId,
                        direction: 'RETURN', start: retStart, end: retEnd,
                        headcount: card.headcount, conflict: false,
                        bufferMinutes: Math.round(bufferMs / 60000),
                        transitMinutes: Math.round(durMs / 60000),
                        tripId: autoTripId, tripName: tripName || null,
                        stopIndex: 1,
                        lockFrom, lockTo
                    });
                }

                this.assignedCards.add(card.id);
                this.selectedPoolCard = null; // clear mobile selection on success
                this.checkConflicts();
                this.canSave = this.assignedCards.size > 0;
                this.persistAssignments();

                const bufferNote = bufferMs > 0 ? ` + ${Math.round(bufferMs/60000)}min buffer` : '';
                const dirLabel = (placeOutbound && placeReturn) ? 'Both trips'
                    : placeOutbound ? 'Outbound (→)' : 'Return (←)';
                const tripNote = tripName ? ` · Trip: ${tripName}` : '';

                // A future-dated placement is saved now but only appears on the
                // lane from its start date — tell the dispatcher so the "vanished"
                // block isn't mistaken for a failed drop (TR-8).
                if (lockFrom && String(lockFrom).slice(0, 10) > frappe.datetime.get_today()) {
                    frappe.show_alert({
                        message: `${dirLabel} scheduled on ${this.vehicleLabelForItem({ vehicleId })} — will appear on the lane from ${lockFrom}.`,
                        indicator: 'blue'
                    }, 6);
                } else {
                    frappe.show_alert({
                        message: `${dirLabel} placed on ${this.vehicleLabelForItem({ vehicleId })} (${Math.round(durMs/60000)}min transit${bufferNote})${tripNote}`,
                        indicator: 'green'
                    }, 4);
                }
            },



            checkConflicts() {
                this.swimItems.forEach(i => { i.conflict = false; i.overcapacity = false; });
                this.planData.vehicles.forEach(v => {
                    // Only reconcile items live today; a future-dated placement
                    // must not conflict with today's runs (TR-8).
                    const vi = this.swimItems.filter(i => i.vehicleId === v.id && this._liveToday(i));

                    // Time overlap detection
                    for (let a = 0; a < vi.length; a++) {
                        for (let b = a + 1; b < vi.length; b++) {
                            const ia = vi[a], ib = vi[b];
                            // Blocks in the same trip chain don't conflict
                            if (ia.tripId && ia.tripId === ib.tripId) continue;
                            const aS = new Date(ia.start).getTime(), aE = new Date(ia.end).getTime();
                            const bS = new Date(ib.start).getTime(), bE = new Date(ib.end).getTime();
                            if (aS < bE && aE > bS) { ia.conflict = true; ib.conflict = true; }
                        }
                    }

                    // Overcapacity detection: each run is judged on its own load plus
                    // the runs that really do share the road with it (AC5). Reading each
                    // block's raw epoch window instead pooled runs whose stored lock
                    // dates happened to line up and painted lanes purple for a load the
                    // bus never carries at once.
                    if (v.seats && vi.length > 0) {
                        const trips = this._getLogicalTrips(v.id);
                        const seats = this.passengerSeats(v);
                        const over = new Set();
                        trips.forEach(t => {
                            const load = t.occupancy + trips
                                .filter(o => o !== t && this._sharesTheRoad(t.window, o.window))
                                .reduce((sum, o) => sum + o.occupancy, 0);
                            if (load > seats) t.stops.forEach(s => over.add(s.id));
                        });
                        vi.forEach(item => {
                            if (over.has(item.id)) item.overcapacity = true;
                        });
                    }
                });
            },

            // ── Naming a direction ──
            // Kept in one place: every ad-hoc `=== 'OUTBOUND' ? ... : 'Return'` answered
            // "not outbound, so return" and quietly labelled a merged run Return
            //.
            dirName(direction) {
                if (direction === 'MIXED') return 'Mixed';
                return direction === 'RETURN' ? 'Return' : 'Outbound';
            },

            dirLabel(direction) {
                if (direction === 'MIXED') return '\u21c4 Mixed';
                return direction === 'RETURN' ? '\u2190 Return' : '\u2192 Outbound';
            },

            dirBadgeClass(direction) {
                if (direction === 'MIXED') return 'rp-dir-mixed';
                return direction === 'RETURN' ? 'rp-dir-ret' : 'rp-dir-out';
            },

            // ─ Block interaction ────────────────────────────────────────────

            onBlockClick(item, e) {
                if (this.isDraggingBlock) return;  // was a drag, ignore
                e.stopPropagation();
                this.selectedItem = (this.selectedItem && this.selectedItem.id === item.id) ? null : item;
            },
            // Drag a block to reposition — horizontal (time) + vertical (cross-lane)
            onBlockMouseDown(e, item) {
                e.stopPropagation();
                const startX = e.clientX;
                const startY = e.clientY;
                const origStart = new Date(item.start).getTime();
                const origEnd = new Date(item.end).getTime();
                const origVehicleId = item.vehicleId;
                let moved = false;
                let targetVehicleId = origVehicleId;

                // Remove any existing lane highlight
                const clearHighlight = () => {
                    document.querySelectorAll('.rp-lane-drop-target').forEach(
                        el => el.classList.remove('rp-lane-drop-target')
                    );
                };

                const onMove = me => {
                    const dx = me.clientX - startX;
                    const dy = me.clientY - startY;
                    if (!moved && (Math.abs(dx) > 3 || Math.abs(dy) > 3)) moved = true;
                    if (!moved) return;
                    this.isDraggingBlock = true;

                    // Horizontal: shift time (snapped to 5-min intervals)
                    const deltaMs = (dx / this.svgWidth) * this.windowDurationMs;
                    const rawStart = new Date(origStart + deltaMs);
                    const snappedStart = this.snapTo5Min(rawStart);
                    const snapDelta = snappedStart.getTime() - origStart;
                    item.start = snappedStart;
                    item.end = new Date(origEnd + snapDelta);

                    // Update floating tooltip
                    this.dragTooltip = {
                        x: me.clientX,
                        y: me.clientY,
                        timeLabel: this.fmtTime(snappedStart)
                    };

                    // Vertical: detect target lane
                    const el = document.elementFromPoint(me.clientX, me.clientY);
                    if (el) {
                        const laneWrap = el.closest('.rp-lane-svg-wrap');
                        if (laneWrap) {
                            const laneRow = laneWrap.closest('.rp-lane-row');
                            if (laneRow && laneRow.dataset.vehicleId) {
                                targetVehicleId = laneRow.dataset.vehicleId;
                                clearHighlight();
                                if (targetVehicleId !== origVehicleId) {
                                    laneWrap.classList.add('rp-lane-drop-target');
                                }
                            }
                        }
                    }

                    this.checkConflicts();
                };

                const onUp = () => {
                    document.removeEventListener('mousemove', onMove);
                    document.removeEventListener('mouseup', onUp);
                    clearHighlight();
                    this.dragTooltip = null;
                    setTimeout(() => { this.isDraggingBlock = false; }, 60);
                    if (moved) {
                        // If dropped on a different lane, validate seat capacity first
                        if (targetVehicleId !== origVehicleId) {
                            const targetVehicle = this.planData.vehicles.find(v => v.id === targetVehicleId);
                            if (targetVehicle) {
                                // Seats on the target bus during the hours the block was
                                // actually dragged to. Read before the move, so the block
                                // is not counted against itself, and off its own dragged
                                // window rather than the card's shift window - which is
                                // not where the operator dropped it.
                                const { total, blockers } = this.seatLoad(
                                    targetVehicleId, item.headcount || 0,
                                    { window: this._dayWindow(item.start, item.end) }
                                );
                                if (total > this.passengerSeats(targetVehicle)) {
                                    // Refused — the block stays on the lane it came from,
                                    // at the time it was already at.
                                    item.start = new Date(origStart);
                                    item.end = new Date(origEnd);
                                    this.flashShell();
                                    // Use msgprint (not throw) so checkConflicts() below still runs to clear stale flags
                                    frappe.msgprint({
                                        title: __('Capacity Exceeded'),
                                        indicator: 'red',
                                        message: this.capacityMessage(item.headcount, targetVehicle, blockers)
                                    });
                                } else {
                                    item.tripName = this.tripNameOnMove(item, targetVehicleId);
                                    item.vehicleId = targetVehicleId;
                                    frappe.show_alert({
                                        message: `Moved to ${targetVehicle.label}`,
                                        indicator: 'blue'
                                    }, 3);
                                }
                            }
                        }
                        this.checkConflicts();
                        this.canSave = this.assignedCards.size > 0;
                        this.persistAssignments();
                    }
                };

                document.addEventListener('mousemove', onMove);
                document.addEventListener('mouseup', onUp);
            },

            // Touch version of block drag (horizontal time repositioning only)
            onBlockTouchStart(e, item) {
                e.stopPropagation();
                const touch = e.touches[0];
                const startX = touch.clientX;
                const origStart = new Date(item.start).getTime();
                const origEnd = new Date(item.end).getTime();
                let moved = false;

                const onTouchMove = te => {
                    te.preventDefault();
                    const t = te.touches[0];
                    const dx = t.clientX - startX;
                    if (!moved && Math.abs(dx) > 5) moved = true;
                    if (!moved) return;
                    this.isDraggingBlock = true;
                    const deltaMs = (dx / this.svgWidth) * this.windowDurationMs;
                    const rawStart = new Date(origStart + deltaMs);
                    const snappedStart = this.snapTo5Min(rawStart);
                    const snapDelta = snappedStart.getTime() - origStart;
                    item.start = snappedStart;
                    item.end = new Date(origEnd + snapDelta);

                    // Update floating tooltip
                    this.dragTooltip = {
                        x: t.clientX,
                        y: t.clientY,
                        timeLabel: this.fmtTime(snappedStart)
                    };
                };

                const onTouchEnd = () => {
                    document.removeEventListener('touchmove', onTouchMove);
                    document.removeEventListener('touchend', onTouchEnd);
                    document.removeEventListener('touchcancel', onTouchCancel);
                    this.dragTooltip = null;
                    setTimeout(() => { this.isDraggingBlock = false; }, 60);
                    if (moved) {
                        this.checkConflicts();
                        this.canSave = this.assignedCards.size > 0;
                        this.persistAssignments();
                    }
                };

                const onTouchCancel = () => {
                    document.removeEventListener('touchmove', onTouchMove);
                    document.removeEventListener('touchend', onTouchEnd);
                    document.removeEventListener('touchcancel', onTouchCancel);
                    // Revert position on cancel
                    item.start = new Date(origStart);
                    item.end = new Date(origEnd);
                    this.dragTooltip = null;
                    setTimeout(() => { this.isDraggingBlock = false; }, 60);
                };

                document.addEventListener('touchmove', onTouchMove, { passive: false });
                document.addEventListener('touchend', onTouchEnd);
                document.addEventListener('touchcancel', onTouchCancel);
            },

            closeDetail() {
                this.selectedItem = null;
                // Ticks belong to the run that was open; leaving them set would carry
                // them into the next run the operator looks at.
                this.selectedStopIds.clear();
            },

            // What Remove from Lane will actually take. A run of several stops loses
            // ONE of them, and clicking its block always selects stop 1 - so the button
            // used to say "Remove from Lane" and then silently take the first stop while
            // the operator was reading the last one. Naming the stop, and
            // letting a stop row be clicked to pick it, makes the choice the operator's.
            removeButtonLabel() {
                const stops = this.selectedTripStops;
                if (!this.selectedItem || stops.length < 2) return __('Remove from Lane');
                const picked = stops.find(s => s.item.id === this.selectedItem.id);
                if (!picked) return __('Remove from Lane');
                return __('Remove Stop {0} ({1}) from Lane', [
                    picked.stopNum,
                    (picked.card && picked.card.site_location) || __('this stop'),
                ]);
            },

            // ── One way off a lane, whatever asked ──────────────
            // A single stop, a ticked selection, or a whole trip differ only in which
            // ids they collect. What follows is identical and used to live inside
            // removeSelectedFromLane alone, so the new controls would each have been a
            // second copy of it - and a copy that forgot _resyncTripDirection would
            // leave a run flagged MIXED after the stop that made it mixed had gone.
            //
            // Both of the WI's notes fall out of the save rather than needing anything
            // here: save_assignments rewrites the Route Plan's assignment rows, and
            // _sync_shipment_statuses reverts every shipment this plan just dropped to
            // Unassigned. persistAssignments fires immediately (made
            // reliable), so "instantly" is already true.
            _removeItems(itemIds) {
                const ids = new Set(itemIds);
                if (!ids.size) return 0;

                const going = this.swimItems.filter(i => ids.has(i.id));
                const trips = new Set(going.map(i => i.tripId).filter(Boolean));
                const cards = new Set(going.map(i => i.cardId));

                this.swimItems = this.swimItems.filter(i => !ids.has(i.id));

                // What is left of each run may now travel only one way (AC3).
                trips.forEach((tripId) => this._resyncTripDirection(tripId));

                // A card returns to the unassigned sidebar only once NOTHING of it is
                // left anywhere: a card placed in both directions keeps its place while
                // one leg still stands.
                cards.forEach((cardId) => {
                    if (!this.swimItems.some(i => i.cardId === cardId)) {
                        this.assignedCards.delete(cardId);
                    }
                });

                if (this.selectedItem && ids.has(this.selectedItem.id)) this.selectedItem = null;
                this.selectedStopIds.clear();
                this.checkConflicts();
                this.canSave = this.assignedCards.size > 0 || this.swimItems.length > 0;
                this.persistAssignments();
                return going.length;
            },

            // A stop is ticked for removal without becoming the selected stop - the
            // drawer's click already means "act on this one".
            toggleStopChecked(itemId) {
                if (this.selectedStopIds.has(itemId)) this.selectedStopIds.delete(itemId);
                else this.selectedStopIds.add(itemId);
            },

            removeSelectedFromLane() {
                if (!this.selectedItem) return;
                const dir = this.selectedItem.direction;
                this._removeItems([this.selectedItem.id]);

                frappe.show_alert({
                    message: `${this.dirLabel(dir)} removed`,
                    indicator: 'orange'
                }, 3);
            },

            // AC1: several stops at once, for a run being taken apart a piece at a time.
            removeCheckedStops() {
                const removed = this._removeItems(this.checkedStopIds);
                if (!removed) return;

                frappe.show_alert({
                    message: __('{0} stop(s) removed - their cards are back in the unassigned list', [removed]),
                    indicator: 'orange'
                }, 4);
            },

            // AC1: the whole run in one action. Confirmed first because it can take a
            // dozen stops off the board at once and there is no undo.
            removeEntireTrip() {
                const item = this.selectedItem;
                if (!item) return;
                const ids = item.tripId
                    ? this.swimItems.filter(i => i.tripId === item.tripId).map(i => i.id)
                    : [item.id];
                const name = item.tripName || this.dirLabel(item.direction);
                const self = this;

                frappe.confirm(
                    __('Remove the whole of {0} - all {1} stop(s)? Every card goes back to the unassigned list.',
                       [name, ids.length]),
                    () => {
                        self._removeItems(ids);
                        frappe.show_alert({
                            message: __('Trip {0} removed', [name]),
                            indicator: 'orange'
                        }, 4);
                    }
                );
            },

            reassignSelectedBlock() {
                if (!this.selectedItem) return;
                const item = this.selectedItem;
                const card = this.selectedCard;
                const currentVehicle = this.planData.vehicles.find(v => v.id === item.vehicleId);
                const dirLabel = this.dirName(item.direction);

                // Build options for the vehicle selector (exclude current vehicle)
                const vehicleOpts = this.planData.vehicles
                    .filter(v => v.id !== item.vehicleId)
                    // The capacity the move will be judged against, not the raw count.
                    .map(v => `${v.label} (${this.passengerSeats(v)} seats)`);

                if (vehicleOpts.length === 0) {
                    frappe.show_alert({ message: 'No other vehicles available', indicator: 'orange' });
                    return;
                }

                const self = this;
                const d = new frappe.ui.Dialog({
                    title: `Reassign ${dirLabel} — ${card.site_location}`,
                    fields: [
                        {
                            fieldtype: 'HTML',
                            options: `<p style="margin:0 0 8px;color:#666">
                                Currently on <strong>${currentVehicle ? currentVehicle.label : item.vehicleId}</strong>.
                                Select a new vehicle for the <strong>${dirLabel.toLowerCase()}</strong> trip.</p>`
                        },
                        {
                            fieldtype: 'Select', fieldname: 'target_vehicle',
                            label: 'Move to Vehicle', reqd: 1,
                            options: vehicleOpts.join('\n')
                        }
                    ],
                    primary_action_label: 'Reassign',
                    primary_action(vals) {
                        // Parse vehicle label from selection
                        const label = vals.target_vehicle.split(' (')[0];
                        const targetVehicle = self.planData.vehicles.find(v => v.label === label);
                        if (!targetVehicle) return;

                        // The whole journey leg moves together (MA4-13 AC2): every stop
                        // sharing this block's trip id AND direction. Outbound and return
                        // legs stay independently assignable, so direction is part of the
                        // match; a standalone block (no tripId) moves on its own.
                        const journeyItems = item.tripId
                            ? self.swimItems.filter(i =>
                                i.tripId === item.tripId && i.direction === item.direction)
                            : [item];
                        // What the moving journey actually needs on the target bus. A
                        // merged run's stops are not all aboard at once, so its total is
                        // not what has to fit.
                        const movingHeadcount = self.tripOccupancy({
                            direction: self.runDirection(journeyItems),
                            headcount: journeyItems.reduce((sum, i) => sum + (i.headcount || 0), 0),
                            stops: journeyItems
                        });

                        // Seats on the target bus during the hours this journey is on the
                        // road. The selector excludes the current vehicle, so none of the
                        // moving stops are already on the target. The journey arrives as a
                        // run of its own, so only the target's runs that share those hours
                        // count - not every run whose stored lock date happened to line up
                        // with this one's.
                        const { total, blockers } = self.seatLoad(
                            targetVehicle.id, movingHeadcount,
                            {
                                window: self._dayWindow(
                                    Math.min(...journeyItems.map(i => new Date(i.start).getTime())),
                                    Math.max(...journeyItems.map(i => new Date(i.end).getTime()))
                                )
                            }
                        );

                        if (total > self.passengerSeats(targetVehicle)) {
                            self.flashShell();
                            frappe.throw(self.capacityMessage(movingHeadcount, targetVehicle, blockers));
                            return;
                        }

                        // Move every stop of the journey leg to the new vehicle/driver,
                        // renamed into that lane's series.
                        const fresh = self.tripNameOnMove(item, targetVehicle.id);
                        journeyItems.forEach(i => {
                            i.tripName = fresh;
                            i.vehicleId = targetVehicle.id;
                        });
                        self.checkConflicts();
                        self.canSave = self.assignedCards.size > 0;
                        self.persistAssignments();
                        self.selectedItem = null;
                        d.hide();
                        const stopNote = journeyItems.length > 1 ? ` (${journeyItems.length} stops)` : '';
                        frappe.show_alert({
                            message: `${dirLabel} moved to ${targetVehicle.label}${stopNote}`,
                            indicator: 'green'
                        });
                    }
                });
                d.show();
            },

            // ─ Stop drag-to-reorder handlers ──────────────────────────────
            onStopDragStart(event, sourceIndex) {
                this.stopDragSourceIndex = sourceIndex;
                event.dataTransfer.effectAllowed = 'move';
                event.dataTransfer.setData('text/plain', String(sourceIndex));
                // Slight delay to allow the drag image to render
                requestAnimationFrame(() => {
                    event.target.style.opacity = '0.4';
                });
            },

            onStopDragOver(event, targetIndex) {
                event.dataTransfer.dropEffect = 'move';
                this.stopDragOverIndex = targetIndex;
                this._autoScrollDrawer(event);
            },

            // ── AC3: the drawer follows the drag ─────────────────────────────────
            // A run of a dozen stops is taller than the drawer, and HTML5 drag does not
            // scroll a container by itself - the target row simply cannot be reached.
            // Within 15% of either edge the drawer scrolls, faster the closer to it.
            _autoScrollDrawer(event) {
                const body = document.getElementById('rp-detail-body');
                if (!body) return;
                const rect = body.getBoundingClientRect();
                if (!rect.height) return;

                const EDGE = 0.15;
                const MAX_STEP = 18;
                const zone = rect.height * EDGE;
                const fromTop = event.clientY - rect.top;
                const fromBottom = rect.bottom - event.clientY;

                let step = 0;
                if (fromTop < zone) step = -MAX_STEP * (1 - Math.max(fromTop, 0) / zone);
                else if (fromBottom < zone) step = MAX_STEP * (1 - Math.max(fromBottom, 0) / zone);

                if (!step) { this._stopAutoScroll(); return; }
                // Repeat on a timer: dragover only fires while the pointer MOVES, and a
                // dispatcher holding still at the edge still expects it to keep scrolling.
                this._autoScrollStep = step;
                if (this._autoScrollTimer) return;
                this._autoScrollTimer = setInterval(() => {
                    const el = document.getElementById('rp-detail-body');
                    if (!el || !this._autoScrollStep) { this._stopAutoScroll(); return; }
                    el.scrollTop += this._autoScrollStep;
                }, 16);
            },

            _stopAutoScroll() {
                this._autoScrollStep = 0;
                if (this._autoScrollTimer) {
                    clearInterval(this._autoScrollTimer);
                    this._autoScrollTimer = null;
                }
            },

            onStopDrop(event, targetIndex) {
                const sourceIndex = this.stopDragSourceIndex;
                if (sourceIndex === null || sourceIndex === targetIndex) {
                    this.stopDragSourceIndex = null;
                    this.stopDragOverIndex = null;
                    return;
                }
                this._stopAutoScroll();
                this._reorderStop(sourceIndex, targetIndex);
            },

            // ── One reorder, three ways to ask for it ────────────
            // Dragging, the up arrow and the down arrow all land here. AC4 asks that a
            // move made with the arrows re-index and re-time "exactly as before", and the
            // only way to mean that literally is for it to BE the same code - a second
            // implementation would drift the moment either was touched.
            //
            // `targetIndex` keeps the drop semantics: the position to insert BEFORE, in
            // the order the drawer lists. That is why moving down passes index + 2 rather
            // than index + 1 (see moveStopDown).
            _reorderStop(sourceIndex, targetIndex) {
                const tripId = this.selectedItem && this.selectedItem.tripId;
                if (!tripId) return;

                // The same order the drawer lists, because sourceIndex and targetIndex
                // are positions in THAT list. Sorting differently here mapped the drag
                // onto whichever stop happened to hold that stopIndex, so a reorder could
                // move a stop the operator was not dragging.
                const tripStops = this._inRunOrder(
                    this.swimItems.filter(i => i.tripId === tripId)
                );

                // targetIndex is an insert-BEFORE position, so `length` is legal: it means
                // "put it at the end". A drag never produces that - every drop target is
                // an existing row - so the old `>=` was never wrong for dragging, but it
                // silently swallowed the down arrow on the second-to-last stop, which is
                // exactly the move that has to append.
                if (sourceIndex >= tripStops.length || targetIndex > tripStops.length) return;

                // ponytail: the reorder re-derives each stop's length and dwell from where
                // its block sits rather than from the minutes the block now carries. It
                // stays consistent because those timestamps are generated from the
                // minutes - swap this for _retimeTrip if a reorder ever has to survive a
                // leg being re-timed in the same gesture.
                // Capture durations and inter-stop gaps BEFORE reorder
                const durations = tripStops.map(s =>
                    new Date(s.end).getTime() - new Date(s.start).getTime()
                );
                const gaps = []; // gaps[i] = gap AFTER stop i (before stop i+1)
                for (let i = 0; i < tripStops.length - 1; i++) {
                    const gapMs = new Date(tripStops[i + 1].start).getTime()
                               - new Date(tripStops[i].end).getTime();
                    gaps.push(Math.max(0, gapMs));
                }

                // Fix #2: adjust target index for downward drags.
                // After splice(sourceIndex, 1), indices above sourceIndex shift down by 1.
                let insertAt = targetIndex;
                if (sourceIndex < targetIndex) {
                    insertAt = targetIndex - 1;
                }

                // Perform the reorder: remove source, insert at adjusted target
                const [moved] = tripStops.splice(sourceIndex, 1);
                const movedDuration = durations.splice(sourceIndex, 1)[0];
                // Remove the gap that was AFTER the source stop (or before it if at start)
                const removedGapIdx = Math.min(sourceIndex, gaps.length - 1);
                const removedGap = gaps.length > 0 ? gaps.splice(removedGapIdx, 1)[0] : 0;

                tripStops.splice(insertAt, 0, moved);
                durations.splice(insertAt, 0, movedDuration);
                // Re-insert the gap before the moved stop's new position
                if (gaps.length > 0 && insertAt < gaps.length) {
                    gaps.splice(insertAt, 0, removedGap);
                } else {
                    gaps.push(removedGap);
                }

                // The run's own two ends BEFORE the walk. The camp departure and the ride
                // home are stored against the TRIP, not on any block, and the reorder
                // never moved them - so a run re-timed to the evening kept the departure
                // it had that morning, and since the lane draws a trip from
                // min(stored departure, first stop) to max(stored arrival, last stop),
                // the block stretched across the whole day instead of following its
                // stops. The drawer read the same stale pair and printed a negative
                // duration.
                const edgesOf = (rows, key) => rows.map(r => new Date(r[key]).getTime());
                const oldFirstStart = Math.min(...edgesOf(tripStops, 'start'));
                const oldLastEnd = Math.max(...edgesOf(tripStops, 'end'));

                // Rebuild times: recalculate from the NEW first stop's shift window
                // The first stop's time window determines the trip start, not the old order
                const firstStop = tripStops[0];
                const firstCard = this.planData.shipment_cards.find(c => c.id === firstStop.cardId);
                let baseStartMs;
                if (firstCard) {
                    // Use the card's actual shift window as the anchor
                    const isOut = firstStop.direction === 'OUTBOUND' || (firstStop.direction !== 'RETURN');
                    const windowField = isOut ? 'outbound_window_start' : 'return_window_start';
                    const windowTime = new Date(firstCard[windowField]).getTime();
                    // Subtract the first stop's duration (transit time) to get departure time
                    baseStartMs = windowTime - durations[0];
                } else {
                    // Fallback: use the old minimum if card not found
                    baseStartMs = Math.min(
                        ...this.swimItems
                            .filter(i => i.tripId === tripId)
                            .map(s => new Date(s.start).getTime())
                    );
                }
                let cursor = baseStartMs;
                tripStops.forEach((stop, idx) => {
                    stop.stopIndex = idx + 1;
                    stop.start = new Date(cursor);
                    stop.end = new Date(cursor + durations[idx]);
                    cursor = cursor + durations[idx];
                    // Add inter-stop gap (dwell/buffer) if not the last stop
                    if (idx < gaps.length) {
                        cursor += gaps[idx];
                    }
                });

                // Each end moves with the end it belongs to: the camp departure keeps its
                // lead over the first stop, the ride home keeps its trail after the last.
                // One shared delta would put the arrival wrong whenever the reorder
                // changed the run's overall length, which it does whenever the gaps are
                // not all equal.
                const held = (this.legTimings || {})[tripId];
                if (held) {
                    const shifted = (stamp, delta) => {
                        const ms = stamp ? new Date(stamp).getTime() : NaN;
                        return isNaN(ms) ? (stamp || null) : new Date(ms + delta).toISOString();
                    };
                    const startDelta = Math.min(...edgesOf(tripStops, 'start')) - oldFirstStart;
                    const endDelta = Math.max(...edgesOf(tripStops, 'end')) - oldLastEnd;
                    this.legTimings = {
                        ...this.legTimings,
                        [tripId]: {
                            ...held,
                            departure: shifted(held.departure, startDelta),
                            arrival: shifted(held.arrival, endDelta),
                        },
                    };
                }

                // Update totalStops on all trip items
                tripStops.forEach(s => { s.totalStops = tripStops.length; });

                // Trigger Vue reactivity
                this.swimItems = [...this.swimItems];

                // Clear drag state (a no-op when the arrows got here)
                this.stopDragSourceIndex = null;
                this.stopDragOverIndex = null;

                // Re-check conflicts and persist. The saved rows carry the new
                // stop_index, and the manifest reads the run in that order (AC4).
                this.checkConflicts();
                this.persistAssignments();

                frappe.show_alert({
                    message: `Stop reordered — now ${tripStops.map((s, i) => `${i + 1}. ${(this.planData.shipment_cards.find(c => c.id === s.cardId) || {}).site_location || 'Unknown'}`).join(' → ')}`,
                    indicator: 'blue'
                }, 4);
            },

            onStopDragEnd(event) {
                event.target.style.opacity = '';
                this.stopDragSourceIndex = null;
                this.stopDragOverIndex = null;
                this._stopAutoScroll();
            },

            // ── AC1: one click instead of a drag ────────────────────────────────
            // `stopNum` is the 1-based sequence the drawer prints, so index = stopNum-1.
            canMoveStopUp(stopNum) { return stopNum > 1; },
            canMoveStopDown(stopNum) { return stopNum < this.selectedTripStops.length; },

            moveStopUp(stopNum) {
                if (!this.canMoveStopUp(stopNum)) return;
                const index = stopNum - 1;
                // Insert before the stop above: source i, target i-1.
                this._reorderStop(index, index - 1);
            },

            moveStopDown(stopNum) {
                if (!this.canMoveStopDown(stopNum)) return;
                const index = stopNum - 1;
                // index + 2, not + 1. `targetIndex` is an insert-BEFORE position measured
                // on the list as it stands, and the reorder removes the source first -
                // so everything above it shifts down by one and target index+1 puts the
                // stop straight back where it started.
                this._reorderStop(index, index + 2);
            },

            mergeSelectedBlock() {
                if (!this.selectedItem || this.selectedItem.tripId) return;
                const item = this.selectedItem;
                const card = this.selectedCard;

                // Find all existing chained trips across all vehicles
                const tripOptions = [];
                const tripsMap = {};

                this.swimItems.forEach(i => {
                    if (i.id === item.id) return; // Exclude the block we are moving
                    const key = i.tripId || `solo_${i.id}`;
                    if (!tripsMap[key]) tripsMap[key] = { vehicleId: i.vehicleId, items: [], isSolo: !i.tripId };
                    tripsMap[key].items.push(i);
                });

                Object.keys(tripsMap).forEach(tid => {
                    const t = tripsMap[tid];
                    t.items.sort((a, b) => new Date(a.start) - new Date(b.start));
                    const lastItem = t.items[t.items.length - 1];
                    const lastCard = this.planData.shipment_cards.find(c => c.id === lastItem.cardId);
                    const vehicle = this.planData.vehicles.find(v => v.id === t.vehicleId);

                    if (vehicle && lastCard && lastItem.direction === item.direction) {
                        const tName = t.items.find(i => i.tripName)?.tripName;
                        const prefix = tName ? tName : (t.isSolo ? 'Single stop' : 'Trip');
                        tripOptions.push({
                            label: `[${this.vehicleString(vehicle)}] ${prefix} ending at ${lastCard.site_location}`,
                            value: tid,
                            lastItem, lastCard, vehicle,
                            tripName: tName || null
                        });
                    }
                });

                if (tripOptions.length === 0) {
                    frappe.show_alert({ message: 'No existing trips available in the same direction', indicator: 'orange' });
                    return;
                }

                const self = this;
                const d = new frappe.ui.Dialog({
                    title: `Merge ${card.site_location}`,
                    fields: [
                        {
                            fieldtype: 'HTML',
                            options: `<p style="margin:0 0 12px;color:#555;font-size:13px">Select an existing trip to merge this stop into. It will be appended to the end of the selected trip.</p>`
                        },
                        {
                            fieldtype: 'Select', fieldname: 'target_trip',
                            label: 'Select Target Trip', reqd: 1,
                            options: tripOptions.map(o => o.label).join('\n')
                        },
                        { fieldtype: 'Section Break' },
                        {
                            fieldtype: 'Int', fieldname: 'transit_min',
                            label: 'Transit Time (minutes)',
                            default: DEFAULT_TRANSIT_MIN, reqd: 1,
                            description: 'Driving time from previous stop'
                        },
                        { fieldtype: 'Column Break' },
                        {
                            fieldtype: 'Int', fieldname: 'dwell_min',
                            label: 'Dwell/Buffer Time (minutes)',
                            default: DEFAULT_BUFFER_MIN,
                            description: 'Loading/unloading time at previous stop'
                        }
                    ],
                    primary_action_label: 'Merge',
                    primary_action(vals) {
                        const selectedOpt = tripOptions.find(o => o.label === vals.target_trip);
                        if (!selectedOpt) return;

                        let targetTripId = selectedOpt.value;
                        const targetTripItems = tripsMap[targetTripId].items;
                        const targetVehicleId = selectedOpt.vehicle.id;

                        // The target run's own load once this card is on it, not the
                        // lane's. Walked as stops rather than summed: a run that both
                        // drops off and picks up never carries its stops all at once, and
                        // summing them refused a merge the bus could make.
                        const { total, blockers } = self.seatLoad(
                            targetVehicleId,
                            self.mergedOccupancy(targetTripItems, card),
                            { joining: targetTripItems }
                        );
                        if (total > self.passengerSeats(selectedOpt.vehicle)) {
                            frappe.msgprint({
                                title: __('Capacity Exceeded'),
                                indicator: 'red',
                                message: self.capacityMessage(card.headcount, selectedOpt.vehicle, blockers)
                            });
                            return;
                        }

                        d.hide();

                        // Remove original solo block
                        self.swimItems = self.swimItems.filter(i => i.id !== item.id);

                        // If merging into a solo block, convert it to a trip first
                        if (tripsMap[targetTripId].isSolo) {
                            targetTripId = `TRIP_${targetVehicleId}_${Math.random().toString(36).slice(2, 8)}`;
                            targetTripItems[0].tripId = targetTripId;
                            targetTripItems[0].stopIndex = 1;
                        }

                        // Append logic
                        const dwellMs = (vals.dwell_min || 0) * 60000;
                        const transitMs = (vals.transit_min || DEFAULT_TRANSIT_MIN) * 60000;
                        const lastEnd = new Date(Math.max(...targetTripItems.map(i => new Date(i.end).getTime())));

                        const segStart = new Date(lastEnd.getTime() + dwellMs);
                        const segEnd = new Date(segStart.getTime() + transitMs);
                        const totalStops = targetTripItems.length;

                        const existingTripName = targetTripItems.find(i => i.tripName)?.tripName || selectedOpt.tripName || null;

                        self.swimItems.push({
                            id: item.id, // keep original ID
                            cardId: card.id, 
                            vehicleId: targetVehicleId,
                            direction: item.direction, 
                            start: segStart, 
                            end: segEnd,
                            headcount: item.headcount, 
                            conflict: false,
                            tripId: targetTripId, 
                            tripName: existingTripName,
                            stopIndex: totalStops + 1,
                            bufferMinutes: vals.dwell_min || 0,
                            transitMinutes: vals.transit_min || DEFAULT_TRANSIT_MIN
                        });

                        const allTrip = self.swimItems.filter(i => i.tripId === targetTripId);
                        allTrip.forEach(i => { i.totalStops = allTrip.length; });

                        self.selectedItem = null;
                        self.checkConflicts();
                        self.canSave = self.assignedCards.size > 0;
                        self.persistAssignments();

                        frappe.show_alert({ message: `Merged into ${self.vehicleString(selectedOpt.vehicle)} trip`, indicator: 'green' });
                    }
                });
                d.show();
            },

            /**
             * a dispatcher identifies a vehicle by its plate and model, so
             * both are shown as "<plate>, <model>". A vehicle whose master record has
             * no model shows the plate alone - the parts are filtered before joining,
             * so there is no orphaned comma. With neither, the vehicle code stands in
             * so a lane is never left unlabelled.
             */
            vehicleString(v) {
                if (!v) return '';
                return [v.license_plate, v.model].filter(Boolean).join(', ') || v.label || v.id;
            },

            vehicleLabelForItem(item) {
                const v = this.planData.vehicles.find(v => v.id === item.vehicleId);
                return v ? this.vehicleString(v) : item.vehicleId;
            },

            /**
             * Next free trip name on a vehicle: its lane series plus a 2-digit sequence.
             * The series ("S-9", "26") is the lane's row on the board, computed by the
             * server's canvas_trip_series so Route Plan repairs names in the same series.
             */
            generateTripName(vehicleId) {
                const vehicle = this.planData.vehicles.find(v => v.id === vehicleId);
                if (!vehicle || !vehicle.trip_series) return '';
                const name = (seq) => `${vehicle.trip_series}${String(seq).padStart(2, '0')}`;

                // The next FREE number, not the count: counting re-issued a name the
                // moment any trip but the last was removed.
                const taken = new Set();
                this.swimItems.forEach(item => {
                    if (item.vehicleId === vehicleId && item.tripName) taken.add(item.tripName);
                });
                let seq = 1;
                while (taken.has(name(seq))) seq++;
                return name(seq);
            },

            // The name a run takes when it moves to another vehicle, mirroring
            // RoutePlan._rename_into_series: join the run already on that lane if there
            // is one, keep a blank or hand-typed name, otherwise mint one in the lane's
            // series. Read before vehicleId changes so the moving run is not counted.
            tripNameOnMove(item, vehicleId) {
                if (!item.tripName || !/^(S-)?\d+\d{2}$/.test(String(item.tripName).trim())) {
                    return item.tripName;
                }
                const joined = item.tripId && this.swimItems.find(i =>
                    i.vehicleId === vehicleId && i.tripId === item.tripId && i.tripName);
                return joined ? joined.tripName : (this.generateTripName(vehicleId) || item.tripName);
            },

            // ─ Persistence (save/load to Route Plan DocType) ──────────────

            loadSavedAssignments() {
                this.planLoading = true;
                // First fetch available plans, then load active
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.transportation_schedule.get_route_plans',
                    async: true,
                    callback: (r) => {
                        this.planList = r.message || [];
                        // Now load the active plan
                        frappe.call({
                            method: 'one_fm.one_fm.page.transportation_schedule.transportation_schedule.load_assignments',
                            args: { plan_name: '' }, // empty = load active
                            async: true,
                            callback: (r2) => {
                                this.planLoading = false;
                                if (r2.message && r2.message.status === 'ok') {
                                    this._applyLoadedPlan(r2.message);
                                }
                            }
                        });
                    }
                });
            },

            _applyLoadedPlan(msg) {
                const items = msg.swim_items || [];
                const cards = msg.assigned_cards || [];
                // The version of each card this board has seen; a save sends it back so
                // the server can tell a card another planner changed since.
                this._knownRows = Object.fromEntries(items.map(i => [i.cardId, i.rowModified]));
                this.legTimings = msg.leg_timings || {};

                this.currentPlan = {
                    name: msg.plan_name,
                    title: msg.plan_title,
                    status: msg.plan_status,
                    effective_from: msg.effective_from,
                    effective_until: msg.effective_until,
                    is_default: Number(msg.is_default) || 0
                };

                // Restore swim items. start_time/end_time encode two things: the
                // TIME-of-day is the daily trip window (drives render position) and
                // the DATE is the multi-day lock lifespan. We split them here.
                const dayMs = 24 * 3600000;
                const todayStr = frappe.datetime.get_today();

                const DEFAULT_DUR_MS = 60 * 60000;
                let parsedItems = items.map(i => {
                    const startD = new Date(i.start);
                    const endD = new Date(i.end);
                    // Daily trip length = time-of-day span; the % dayMs strips the
                    // multi-day date component so the block is never days wide.
                    // Guard a missing/invalid end_time (e.g. edited away on the
                    // assignment) so the block falls back to a 1h daily bar instead
                    // of collapsing to a NaN/zero-width invisible one.
                    let dur;
                    if (!i.end || isNaN(endD.getTime())) {
                        dur = DEFAULT_DUR_MS;
                    } else {
                        dur = (((endD.getTime() - startD.getTime()) % dayMs) + dayMs) % dayMs;
                        if (!dur) dur = DEFAULT_DUR_MS;
                    }
                    return {
                        ...i,
                        start: startD,
                        end: (!i.end || isNaN(endD.getTime())) ? new Date(startD.getTime() + dur) : endD,
                        lockFrom: i.start ? String(i.start).slice(0, 10) : null,
                        lockTo: i.end ? String(i.end).slice(0, 10) : null,
                        _dailyDurMs: dur
                    };
                });

                // ── Multi-day lifespan gate (TR-8) ──
                // A placed block re-renders every day until the system date crosses
                // its lock end, then disappears. Continuous cards (linked shipment
                // has no to_date) are always shown; bounded cards stop once today
                // passes the lock end. This is AC1's "disappear after To Date".
                parsedItems = parsedItems.filter(i => {
                    if (!this._isBoundedItem(i)) return true;   // continuous — keep
                    const card = this.planData.shipment_cards.find(c => c.id === i.cardId);
                    const endDate = i.lockTo
                        ? String(i.lockTo).slice(0, 10)
                        : (card && card.to_date ? String(card.to_date).slice(0, 10) : todayStr);
                    return endDate >= todayStr;   // drop lapsed (release the lane)
                });

                // Rebase onto today's timeline by whole days, which preserves the UTC
                // time-of-day and so the render position. Each block carries its own
                // lifespan start date, so it is shifted on its own: a shared offset would
                // let one block sitting in the past drag every other one off-screen.
                // The anchor is today's local midnight, not planStart, which sits 3h before
                // it — reaching the window is not the same as reaching today.
                const todayStart = this.planStart.getTime() + (3 * 3600000);
                const dayShift = (startMs) => -Math.floor((startMs - todayStart) / dayMs) * dayMs;
                parsedItems = parsedItems.map(i => {
                    const startMs = i.start.getTime();
                    return { ...i, start: new Date(startMs + dayShift(startMs)) };
                });

                // Then pull each trip back onto one day: shifted per block, a run
                // straddling the ~30h window's edge came back spanning nearly a day and
                // "overlapped" every other run on the lane. Each stop takes the day
                // NEAREST its trip's first stop — nearest, not next, because the stops of
                // one trip carry unrelated save-dates and one landing slightly before stop
                // one must stay where it is.
                const tripAnchor = {};
                parsedItems.forEach(i => {
                    if (!i.tripId) return;
                    const idx = i.stopIndex || 0;
                    const ms = i.start.getTime();
                    const held = tripAnchor[i.tripId];
                    if (!held || idx < held.idx || (idx === held.idx && ms < held.ms)) {
                        tripAnchor[i.tripId] = { idx, ms };
                    }
                });
                parsedItems = parsedItems.map(i => {
                    const anchor = i.tripId ? tripAnchor[i.tripId] : null;
                    let startMs = i.start.getTime();
                    if (anchor) startMs += Math.round((anchor.ms - startMs) / dayMs) * dayMs;
                    const start = new Date(startMs);
                    const end = new Date(startMs + i._dailyDurMs);
                    return { ...i, start, end };
                });

                // And the legs no block carries, onto the same day as the run they belong
                // to. A camp departure and a home arrival are stored stamps like any
                // other, so their DATE half is a lock lifespan too - and the lifespan they
                // inherited is whichever row of the run the server anchored them on, which
                // is not the row the canvas draws first. Left raw while every block was
                // rebased onto today, a departure stored 26 days from its own run put the
                // trip block's left edge that far off the axis and drew it as a bar across
                // the whole board. Same rule as the stops: the nearest day to
                // the run's own first stop, time of day untouched.
                const runStart = {};
                parsedItems.forEach(i => {
                    if (!i.tripId) return;
                    const ms = i.start.getTime();
                    if (runStart[i.tripId] === undefined || ms < runStart[i.tripId]) {
                        runStart[i.tripId] = ms;
                    }
                });
                const ontoRun = (stamp, anchorMs) => {
                    if (!stamp || anchorMs === undefined) return stamp || null;
                    const ms = new Date(stamp).getTime();
                    if (isNaN(ms)) return null;
                    return new Date(
                        ms + Math.round((anchorMs - ms) / dayMs) * dayMs
                    ).toISOString();
                };
                this.legTimings = Object.fromEntries(
                    Object.entries(this.legTimings || {}).map(([tripId, held]) => [
                        tripId,
                        {
                            ...held,
                            departure: ontoRun(held.departure, runStart[tripId]),
                            arrival: ontoRun(held.arrival, runStart[tripId]),
                        },
                    ])
                );

                this.swimItems = parsedItems;
                this.assignedCards = new Set(cards);
                this.checkConflicts();
                this.canSave = this.assignedCards.size > 0;

                if (items.length > 0) {
                    frappe.show_alert({
                        message: `Loaded plan "${msg.plan_title}" — ${items.length} assignments`,
                        indicator: 'blue'
                    }, 4);
                }
            },

            switchPlan(planName) {
                if (!planName) return;
                this.planLoading = true;
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.transportation_schedule.load_assignments',
                    args: { plan_name: planName },
                    async: true,
                    callback: (r) => {
                        this.planLoading = false;
                        if (r.message && r.message.status === 'ok') {
                            this._applyLoadedPlan(r.message);
                        } else {
                            // Plan exists but has no assignments yet
                            this.swimItems = [];
                            this.assignedCards = new Set();
                            this.canSave = false;
                            const plan = this.planList.find(p => p.name === planName);
                            if (plan) {
                                this.currentPlan = {
                                    name: plan.name,
                                    title: plan.title,
                                    status: plan.status,
                                    effective_from: plan.effective_from,
                                    effective_until: plan.effective_until,
                                    is_default: Number(plan.is_default) || 0
                                };
                            }
                        }
                    }
                });
            },

            createNewPlan() {
                const self = this;
                const d = new frappe.ui.Dialog({
                    title: __("Create New Route Plan"),
                    fields: [
                        {
                            fieldname: "title", label: "Plan Title", fieldtype: "Data", reqd: 1,
                            description: "e.g. May 2026 Plan"
                        },
                        {
                            fieldname: "effective_from", label: "Effective From", fieldtype: "Date", reqd: 1,
                            default: frappe.datetime.get_today()
                        },
                        {
                            fieldname: "effective_until", label: "Effective Until", fieldtype: "Date",
                            description: "Leave blank for indefinite"
                        },
                        {
                            fieldname: "is_default", label: "Is Default", fieldtype: "Check",
                            default: 0,
                            description: "Auto-load this plan when opening Transportation Schedule"
                        },
                    ],
                    primary_action_label: __("Create"),
                    primary_action(values) {
                        frappe.call({
                            method: 'one_fm.one_fm.page.transportation_schedule.transportation_schedule.create_route_plan',
                            args: values,
                            callback: (r) => {
                                if (r.message && r.message.status === 'ok') {
                                    d.hide();
                                    frappe.show_alert({
                                        message: `Plan "${r.message.plan_title}" created`,
                                        indicator: 'green'
                                    }, 4);
                                    self.refreshPlanList(() => {
                                        self.switchPlan(r.message.plan_name);
                                    });
                                }
                            }
                        });
                    }
                });
                d.show();
            },

            togglePlanStatus(newStatus) {
                if (!this.currentPlan) return;
                const self = this;
                const planName = this.currentPlan.name;
                const planTitle = this.currentPlan.title;

                const indicators = { Active: 'green', Draft: 'orange', Expired: 'grey' };
                const taskActions = { Active: 'Activate', Draft: 'Return To Draft', Expired: 'Expire' };

                // Plans created before the Route Plan Lifecycle process went live have no
                // waiting task, so they keep using the whitelisted method.
                const updateDirect = () => {
                    frappe.call({
                        method: 'one_fm.one_fm.page.transportation_schedule.transportation_schedule.update_route_plan_status',
                        args: { plan_name: planName, new_status: newStatus },
                        callback: (r) => {
                            if (r.message && r.message.status === 'ok') {
                                self.currentPlan.status = newStatus;
                                // Refresh plan list to reflect status changes (incl. deactivated plans)
                                self.refreshPlanList();
                                frappe.show_alert({
                                    message: `"${planTitle}" is now ${newStatus}`,
                                    indicator: indicators[newStatus] || 'blue'
                                }, 4);
                            }
                        }
                    });
                };

                const doUpdate = () => {
                    frappe.call({
                        method: 'processa.api.instances.get_active_bpmn_tasks',
                        args: { doctype: 'Route Plan', docname: planName },
                        callback: (r) => {
                            const task = (r.message || []).find(t => t.task_name === 'Route Plan Status');
                            if (!task) {
                                updateDirect();
                                return;
                            }
                            frappe.call({
                                method: 'processa.api.instances.complete_task',
                                args: {
                                    instance_name: task.instance_name,
                                    task_id: task.task_id,
                                    data: JSON.stringify({ action: taskActions[newStatus] })
                                },
                                freeze: true,
                                freeze_message: __('Applying action…'),
                                callback: () => {
                                    // The process decides the outcome (its gate can refuse a move),
                                    // so read the status back instead of assuming it.
                                    self.refreshPlanList(() => {
                                        const plan = (self.planList || []).find(p => p.name === planName);
                                        const status = (plan && plan.status) || newStatus;
                                        self.currentPlan.status = status;
                                        frappe.show_alert({
                                            message: __('"{0}" is now {1}', [planTitle, __(status)]),
                                            indicator: indicators[status] || 'blue'
                                        }, 4);
                                    });
                                }
                            });
                        }
                    });
                };

                if (newStatus === 'Active') {
                    frappe.confirm(
                        `Activate <strong>"${planTitle}"</strong>?<br><br>` +
                        `<span style="color:#888;font-size:12px">Any other Active plan will be automatically set to Draft.</span>`,
                        doUpdate
                    );
                } else if (newStatus === 'Expired') {
                    frappe.confirm(
                        `Mark <strong>"${planTitle}"</strong> as Expired?<br><br>` +
                        `<span style="color:#888;font-size:12px">This plan will no longer be available for dispatch.</span>`,
                        doUpdate
                    );
                } else {
                    doUpdate();
                }
            },

            refreshPlanList(callback) {
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.transportation_schedule.get_route_plans',
                    async: true,
                    callback: (r) => {
                        this.planList = r.message || [];
                        if (callback) callback();
                    }
                });
            },



            // `onError` lets a caller undo work it committed before the save. A merge is
            // written to the shipments the moment it is confirmed, but the plan is saved a
            // beat later and can still be refused - and the cards would be left Mixed with
            // no plan holding them.
            // Take the trip names the save actually stored. The server renames a run
            // whose name is a duplicate on its vehicle or belongs to another lane's
            // series, and the save is otherwise silent, so without this the board would
            // keep showing the old name until the next load.
            // The save answered: confirm it, and remember what each written record now
            // looks like so the next save can tell it apart from another planner's change.
            _applySaveResult(result) {
                const stamps = (result || {}).modified || {};
                this._knownRows = { ...(this._knownRows || {}), ...stamps };
                this.swimItems.forEach(item => {
                    if (stamps[item.cardId]) item.rowModified = stamps[item.cardId];
                });
                this.saveState = __('Saved {0}', [frappe.datetime.now_time().slice(0, 5)]);
                this._applyStoredTripNames(result);

                // Cards another planner changed since this board loaded them were kept as
                // that planner left them. Reloading shows them through the same parsing as
                // any load; whatever was queued behind this save described the old board.
                // ponytail: reloads the whole plan; patch the returned items in place if
                // large plans make the reload noticeable.
                const stale = (result || {}).stale || [];
                if (stale.length && this.currentPlan) {
                    this._savePending = false;
                    this._savePendingOnError = null;
                    frappe.show_alert({
                        message: __('{0} card(s) were changed by another planner and have been refreshed.',
                                    [stale.length]),
                        indicator: 'orange'
                    }, 8);
                    this.switchPlan(this.currentPlan.name);
                }
            },

            _applyStoredTripNames(result) {
                const names = (result || {}).trip_names;
                if (!names) return;

                const renamed = new Set();
                this.swimItems.forEach(item => {
                    const stored = item.tripId ? names[`${item.vehicleId}|${item.tripId}`] : null;
                    if (stored && stored !== item.tripName) {
                        renamed.add(`${item.tripName || '—'} → ${stored}`);
                        item.tripName = stored;
                    }
                });
                if (!renamed.size) return;

                this.swimItems = [...this.swimItems];   // Vue reactivity
                frappe.show_alert({
                    message: __('Trip renamed to match its vehicle: {0}.',
                                [Array.from(renamed).join(', ')]),
                    indicator: 'orange'
                }, 8);
            },

            persistAssignments(onError) {
                if (!this.currentPlan) {
                    // Surface the silent failure: without a loaded Route Plan there
                    // is nowhere to save, so the assignment would vanish on refresh.
                    frappe.show_alert({
                        message: 'No Route Plan is loaded — this assignment was NOT saved. Create or select a plan (and mark it Default) first.',
                        indicator: 'red'
                    }, 6);
                    return;
                }
                // Debounce: clear any pending save and schedule a new one
                if (this._saveTimer) clearTimeout(this._saveTimer);
                this._saveTimer = setTimeout(() => this.flushAssignments(onError), 500); // 500ms debounce
            },

            // One save at a time against a Route Plan.
            //
            // The debounce alone never stopped two saves OVERLAPPING: each removal
            // schedules its own save 500ms after the click, and a full board save takes
            // several seconds, so removing cards one after another opened a second
            // request against the plan while the first was still running. The one that
            // lost the race had read the document before the winner committed, and came
            // back with "Document has been modified after you have opened it" - which
            // the error handler below turned into a reload, putting the card the
            // dispatcher had just removed straight back onto the lane.
            //
            // The server now replays a save that loses that race, so the error is gone
            // either way. The board still refuses to start the race: a save asked for
            // while one is in flight is remembered and re-fired afterwards from the
            // CURRENT board state. Nothing is lost by waiting - every save posts the
            // whole canvas, so the later payload already contains the earlier change.
            flushAssignments(onError) {
                if (this._saveInFlight) {
                    this._savePending = true;
                    if (onError) this._savePendingOnError = onError;
                    return;
                }

                if (!this.currentPlan) return;

                // Enrich swim items with card metadata for persistence
                const items = this.swimItems.map(i => {
                    const card = this.planData.shipment_cards.find(c => c.id === i.cardId);
                    return {
                        ...i,
                        // Persist the daily trip time (from the render position) but
                        // stamp the multi-day lock lifespan onto the DATE part so
                        // start_time/end_time carry both (TR-8).
                        start: this._stampLifespan(i.start, i.lockFrom),
                        end: this._stampLifespan(i.end, i.lockTo || i.lockFrom),
                        // Keep what the item already carries when the card is not
                        // in the pool. A PLACED card is Assigned and so is not a pool
                        // card, so re-saving the plan overwrote its saved names with
                        // empty strings - and once they were gone the detail drawer
                        // could not build a card for the block at all and simply
                        // refused to open.
                        _site: card ? card.site : (i._site || ''),
                        _shift: card ? card.shift_name : (i._shift || ''),
                        _accommodation: card ? card.accommodation : (i._accommodation || ''),
                        _stopLocation: card ? card.stop_location : (i._stopLocation || ''),
                    };
                });
                const cards = [...this.assignedCards];

                this._saveInFlight = true;
                this.saveState = __('Saving…');
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.transportation_schedule.save_assignments',
                    args: {
                        plan_name: this.currentPlan.name,
                        swim_items: JSON.stringify(items),
                        assigned_cards: JSON.stringify(cards),
                        leg_timings: JSON.stringify(this.legTimings || {}),
                        known_rows: JSON.stringify(this._knownRows || {})
                    },
                    async: true,
                    callback: (r) => { this._applySaveResult(r.message); },
                    error: () => {
                        this.saveState = '';
                        // A server-side validation (e.g. the vehicle-retention
                        // STANDBY lock) rejected the drop. Frappe already shows
                        // the thrown message; reload the plan so the phantom
                        // block is removed and the canvas mirrors what persisted.
                        // Anything queued behind this save described the board as it
                        // was BEFORE the reload, so it is dropped rather than replayed
                        // over the state the server just handed back.
                        this._savePending = false;
                        this._savePendingOnError = null;
                        const reload = () => {
                            if (this.currentPlan && this.currentPlan.name) {
                                this.switchPlan(this.currentPlan.name);
                            }
                        };
                        if (onError) { onError(reload); } else { reload(); }
                    },
                    // always() fires for success, failure and "no connection" alike, so
                    // the lane never jams open on a save that ends any other way than a
                    // clean callback. The queued save is released on the next tick
                    // because jQuery runs always() BEFORE the failure handler above -
                    // waiting lets error() cancel it first.
                    always: () => {
                        this._saveInFlight = false;
                        if (!this._savePending) return;
                        setTimeout(() => {
                            if (!this._savePending || this._saveInFlight) return;
                            this._savePending = false;
                            const queued = this._savePendingOnError;
                            this._savePendingOnError = null;
                            this.flushAssignments(queued);
                        }, 0);
                    }
                });
            },


            bx(item) { return this.timeToX(item.start); },
            bw(item) { return Math.max(8, this.timeToX(item.end) - this.timeToX(item.start)); },

            // Google Calendar-style: y position and height based on overlap columns
            by(item) {
                const pad = 4;
                const cols = item._totalCols || 1;
                const col = item._col || 0;
                const usable = this.rowHeight - pad * 2;
                return pad + col * (usable / cols);
            },
            bh(item) {
                const pad = 4;
                const cols = item._totalCols || 1;
                const usable = this.rowHeight - pad * 2;
                return (usable / cols) - 2; // 2px gap between columns
            },
            // Vertical center of a block (for text positioning)
            bcy(item) {
                return this.by(item) + this.bh(item) / 2;
            },

            // ── Driver on the wheel for a given block ──
            // A vehicle can change hands mid-day, so the driver is resolved per block
            // rather than per lane: whoever holds the vehicle when the run starts. With
            // no Vehicle Handover Log covering that moment the permanent custodian drives.
            handoverWindows(vehicleId) {
                return (this.planData && this.planData.handover_windows
                    ? this.planData.handover_windows[vehicleId]
                    : null) || [];
            },

            handoverAt(vehicleId, at) {
                const instant = new Date(at).getTime();
                if (isNaN(instant)) return null;

                return this.handoverWindows(vehicleId).find(w =>
                    instant >= new Date(w.start).getTime() && instant <= new Date(w.end).getTime()
                ) || null;
            },

            // True when [start, end) overlaps any handover window on this vehicle.
            overlapsHandover(vehicleId, start, end) {
                const from = new Date(start).getTime();
                const to = new Date(end).getTime();
                if (isNaN(from) || isNaN(to)) return null;

                return this.handoverWindows(vehicleId).find(w =>
                    from < new Date(w.end).getTime() && to > new Date(w.start).getTime()
                ) || null;
            },

            blockDriver(item, vehicle) {
                const handover = this.handoverAt(vehicle.id, item.start);
                return handover ? handover.driver_name : (vehicle.driver || '—');
            },

            // The merged (multi-stop) block and the single block are drawn by different
            // branches of the template. They share this so a colour added to one cannot go
            // missing from the other - which is exactly how a merged trip kept rendering in
            // the Return colour after WI-002078 taught bfill about MIXED.
            mfill(entry) {
                return this.bfill({
                    conflict: entry.conflict,
                    overcapacity: entry.overcapacity,
                    direction: entry.direction,
                });
            },

            bfill(item) {
                const shell = document.getElementById('rp-shell');
                const cs = shell ? getComputedStyle(shell) : null;
                if (item.conflict) return cs ? cs.getPropertyValue('--rp-color-conflict').trim() : '#c62828';
                if (item.overcapacity) return '#7b1fa2'; // purple for overcapacity
                // A merged block is neither an outbound nor a return, so it gets its own
                // colour rather than borrowing whichever direction happened to be dropped
                // first.
                if (item.direction === 'MIXED') {
                    return cs ? cs.getPropertyValue('--rp-color-mixed').trim() : '#819171';
                }
                return item.direction === 'OUTBOUND'
                    ? (cs ? cs.getPropertyValue('--rp-color-outbound').trim() : '#1565c0')
                    : (cs ? cs.getPropertyValue('--rp-color-return').trim() : '#e65100');
            },

            bcard(item) {
                const found = this.planData.shipment_cards.find(c => c.id === item.cardId);
                if (found) return found;
                // Fallback for loaded plan items. The accommodation is carried too: a
                // card that has left the pool still boarded somewhere, and without it
                // the run summary printed the literal word "camp".
                if (item._site || item._stopLocation || item._accommodation) {
                    return {
                        site_location: item._stopLocation || item._site || '—',
                        shift_name: item._shift || '—',
                        stop_location: item._stopLocation || '—',
                        accommodation: item._accommodation || '',
                    };
                }
                return {};
            },

            bsel(item) {
                return !!(this.selectedItem && this.selectedItem.id === item.id);
            },

            // ── Multi-stop hover popup (AC: group by Pickup Accommodation) ──

            /**
             * Group a list of swim-item stops by their Pickup Accommodation,
             * summing pax (headcount) per accommodation. Stop sequence numbers
             * follow the order each accommodation first appears — matching the
             * backend Transportation Manifest rule.
             * @returns {Array<{seq:number, accommodation:string, pax:number, stops:number}>}
             */
            computeStopGroups(stops) {
                const order = [];
                const map = {};
                (stops || []).forEach(s => {
                    const card = this.bcard(s);
                    const acc = (card && card.accommodation)
                        ? card.accommodation
                        : (s._accommodation || '—');
                    if (!(acc in map)) {
                        map[acc] = { seq: order.length + 1, accommodation: acc, pax: 0, stops: 0 };
                        order.push(acc);
                    }
                    map[acc].pax += (s.headcount || 0);
                    map[acc].stops += 1;
                });
                return order.map(acc => map[acc]);
            },

            showStopHover(e, stops) {
                if (this.isDraggingBlock) return;   // don't compete with block drag
                const groups = this.computeStopGroups(stops);
                if (!groups.length) return;
                this.hoverPopup = { x: e.clientX, y: e.clientY, groups };
            },

            moveStopHover(e) {
                if (this.hoverPopup) {
                    this.hoverPopup.x = e.clientX;
                    this.hoverPopup.y = e.clientY;
                }
            },

            hideStopHover() {
                this.hoverPopup = null;
            },

            // ── Merged block position helpers ──
            mbx(entry) { return this.timeToX(entry.start); },
            mbw(entry) { return Math.max(8, this.timeToX(entry.end) - this.timeToX(entry.start)); },
            mby(entry) {
                const pad = 4;
                const cols = entry._totalCols || 1;
                const col = entry._col || 0;
                const usable = this.rowHeight - pad * 2;
                return pad + col * (usable / cols);
            },
            mbh(entry) {
                const pad = 4;
                const cols = entry._totalCols || 1;
                const usable = this.rowHeight - pad * 2;
                return (usable / cols) - 2;
            },

            // Build connector lines between consecutive trip stops for a vehicle
            tripConnectors(vehicleId) {
                const items = this.swimItems.filter(i => i.vehicleId === vehicleId && i.tripId);
                if (!items.length) return [];

                // Group by tripId
                const trips = {};
                items.forEach(i => {
                    if (!trips[i.tripId]) trips[i.tripId] = [];
                    trips[i.tripId].push(i);
                });

                const connectors = [];
                Object.entries(trips).forEach(([tripId, unordered]) => {
                    const stops = this._inRunOrder(unordered);
                    for (let i = 0; i < stops.length - 1; i++) {
                        const a = stops[i], b = stops[i + 1];
                        const aEnd = this.bx(a) + this.bw(a);
                        const bStart = this.bx(b);
                        const midY = this.by(a) + this.bh(a) / 2;
                        connectors.push({
                            key: `${tripId}_${i}`,
                            x1: aEnd,
                            x2: bStart,
                            y: midY
                        });
                    }
                });
                return connectors;
            },

            // ─ SVG width (ResizeObserver) ───────────────────────────────────

            updateSvgWidth() {
                const el = this.$refs.axisWrap;
                if (el && el.clientWidth > 0) this.svgWidth = el.clientWidth;
            },

            // ─ Theme toggle ─────────────────────────────────────────────────

            toggleTheme() {
                this.isDark = !this.isDark;
                localStorage.setItem('transportation-schedule-theme', this.isDark ? 'dark' : 'light');
                this.applyTheme();
            },

            applyTheme() {
                const shell = document.getElementById('rp-shell');
                if (shell) {
                    shell.classList.toggle('rp-dark', this.isDark);
                }
            },

            // ── Employee Traceability Matrix ──
            // Opening, closing, refreshing and adding riders only call endpoints: never
            // fetchRPData / mountRoutePlannerApp, which would discard the unsaved board.
            openMatrix() {
                if (!this.canSeeMatrix) return;
                this.matrixOpen = true;
                this.matrixNow = Date.now();
                if (!this._matrixTimer) {
                    this._matrixTimer = setInterval(() => { this.matrixNow = Date.now(); }, 30000);
                }
                this.loadMatrix();
            },

            closeMatrix() {
                this.matrixOpen = false;
                this.stopMatrixTimer();
            },

            stopMatrixTimer() {
                if (this._matrixTimer) {
                    clearInterval(this._matrixTimer);
                    this._matrixTimer = null;
                }
            },

            loadMatrix() {
                this.matrixLoading = true;
                const req = (this._matrixReq = (this._matrixReq || 0) + 1);
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.traceability_matrix.get_traceability_matrix',
                    args: {
                        date: this.matrixFilters.date,
                        plan: this.currentPlan && this.currentPlan.name,
                    },
                    callback: (r) => {
                        if (req !== this._matrixReq) return;   // a newer load superseded this one
                        this.matrixLoading = false;
                        const m = r && r.message;
                        if (!m || m.status === 'error') {
                            frappe.msgprint((m && m.message) || __('Failed to load the traceability matrix'));
                            return;
                        }
                        this.matrixRows = Array.isArray(m.rows) ? m.rows : [];
                        this.matrixSyncedAt = m.synced_at || '';
                        this.matrixSyncedMs = this.matrixNow = Date.now();
                    },
                    error: () => {
                        if (req === this._matrixReq) this.matrixLoading = false;
                    },
                });
            },

            matrixStatusClass(status) {
                return {
                    Assigned: 'rp-matrix-st-assigned',
                    Pool: 'rp-matrix-st-pool',
                    Missing: 'rp-matrix-st-missing',
                    Exempt: 'rp-matrix-st-exempt',
                    Stale: 'rp-matrix-st-stale',
                }[status] || 'rp-matrix-st-exempt';
            },

            matrixStatusText(row) {
                if (row.badge_text) return row.badge_text;
                return {
                    Assigned: __('Assigned to Live Vehicle'),
                    Pool: __('Unassigned Pool'),
                    Missing: __('MISSING FROM CARD'),
                    Exempt: __('Self-Commuting / Exempt'),
                    Stale: __('STALE BLOCK DETECTED'),
                }[row.status] || row.status || '';
            },

            matrixAccommodationText(row) {
                if (!row.camp) return __('Live-Out');
                return row.room ? row.camp + ' · ' + row.room : row.camp;
            },

            // Stored local time strings, shown as they are - no Date round trip.
            matrixRosterTimes(row) {
                if (!row.roster_start && !row.roster_end) return '';
                return (row.roster_start || '') + ' – ' + (row.roster_end || '');
            },

            // Store vocabulary (Outward/Return/Mixed) or card flag as OUTBOUND/RETURN.
            _matrixDir(value) {
                return String(value || '').toUpperCase().startsWith('RET') ? 'RETURN' : 'OUTBOUND';
            },

            _matrixDirLabel(flag) {
                return flag === 'RETURN' ? __('Return') : __('Outward');
            },

            // Templates cannot reach "_" methods: the runtime proxy hides them.
            matrixLegDirection(leg) {
                if (!leg.own_direction) return leg.direction || __('Leg');
                const label = this._matrixDirLabel(leg.own_direction);
                return leg.direction === 'Mixed' ? `${label} (${__('Mixed trip')})` : label;
            },

            // Directions the employee has no card in yet.
            _matrixOpenDirs(row) {
                const held = new Set((row.legs || []).map(l => l.own_direction || this._matrixDir(l.direction)));
                return ['OUTBOUND', 'RETURN'].filter(d => !held.has(d));
            },

            matrixCanAdd(row) {
                if (!['Missing', 'Pool', 'Assigned'].includes(row.status)) return false;
                return this._matrixOpenDirs(row).length > 0;
            },

            _matrixMinutes(hhmm) {
                const [h, m] = String(hhmm || '').split(':').map(Number);
                return Number.isFinite(h) ? h * 60 + (m || 0) : null;
            },

            // The scope select: Permanent is disabled with the AC warning when the
            // employee's master shift does not match today's roster.
            _matrixScopeFields(row) {
                return [
                    { fieldname: 'scope', fieldtype: 'Select', label: __('Assignment Scope'), reqd: 1,
                      options: [
                          { label: __('Today Only (Single-Day)'), value: 'Today Only' },
                          { label: __('Permanent (Indefinite) Allocation'), value: 'Permanent' },
                      ],
                      default: 'Today Only' },
                    { fieldname: 'scope_warning', fieldtype: 'HTML', hidden: row.can_be_permanent ? 1 : 0,
                      options: `<div class="alert alert-warning small mb-0">${__('Employee is working a temporary or reliever shift today. Assignment is limited to single-day to prevent automated midnight reset conflicts.')}</div>` },
                ];
            },

            _matrixLockScope(d, row) {
                if (row.can_be_permanent) return;
                d.fields_dict.scope.$input.find('option[value="Permanent"]').prop('disabled', true);
                d.set_value('scope', 'Today Only');
            },

            matrixAddToCard(row) {
                const self = this;
                const open = this._matrixOpenDirs(row);
                const start = this._matrixMinutes(row.roster_start);
                const cards = (this.planData.shipment_cards || [])
                    .filter(c => open.includes(this._matrixDir(c.own_direction || c.direction)))
                    .map(c => {
                        const t = this._matrixMinutes(this.fmtTime(c.shift_start));
                        return {
                            card: c,
                            sameCamp: c.accommodation === row.camp ? 0 : 1,
                            gap: start == null || t == null ? 9999 : Math.min(Math.abs(t - start), 1440 - Math.abs(t - start)),
                        };
                    })
                    .sort((a, b) => a.sameCamp - b.sameCamp || a.gap - b.gap || String(a.card.id).localeCompare(b.card.id))
                    .map(x => x.card);
                if (!cards.length) {
                    frappe.msgprint(__('No shipment card is open for this employee. Use Create New Shipment Card.'));
                    return;
                }
                const label = (c) => [
                    c.id, c.accommodation, c.shift_name,
                    this._matrixDirLabel(this._matrixDir(c.own_direction || c.direction)),
                    __('{0} pax', [c.headcount]),
                    this.assignedCards.has(c.id) ? __('Placed') : __('Pool'),
                ].join(' · ');
                const byId = Object.fromEntries(cards.map(c => [c.id, c]));
                const twinOf = (c) => (this.planData.shipment_cards || []).find(o =>
                    o.id !== c.id && c.pair_id && o.pair_id === c.pair_id
                    && open.includes(this._matrixDir(o.own_direction || o.direction))
                    && this._matrixDir(o.own_direction || o.direction) !== this._matrixDir(c.own_direction || c.direction));

                const d = new frappe.ui.Dialog({
                    title: __('Add {0} to a Card', [row.name]),
                    fields: [
                        { fieldname: 'card', fieldtype: 'Select', label: __('Shipment Card'), reqd: 1,
                          options: cards.map(c => ({ label: label(c), value: c.id })), default: cards[0].id },
                        { fieldname: 'also_pair', fieldtype: 'Check', default: 1,
                          label: __('Also add to the paired card in the other direction') },
                        ...this._matrixScopeFields(row),
                    ],
                    primary_action_label: __('Add to Card'),
                    primary_action(values) {
                        const card = byId[values.card];
                        if (!card) return;
                        d.hide();
                        const twin = values.also_pair ? twinOf(card) : null;
                        const done = () => { self.refreshCards(); self.loadMatrix(); };
                        self._matrixAdd(card, row, values.scope, 0, () => {
                            if (twin) self._matrixAdd(twin, row, values.scope, 0, done);
                            else done();
                        });
                    },
                });
                d.show();
                this._matrixLockScope(d, row);
                const syncPair = () => d.set_df_property('also_pair', 'hidden', twinOf(byId[d.get_value('card')] || {}) ? 0 : 1);
                d.fields_dict.card.$input.on('change', syncPair);
                syncPair();
            },

            // One add call; an over-capacity answer opens the Manual Override confirm.
            _matrixAdd(card, row, scope, override, then) {
                const self = this;
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.traceability_matrix.add_employee_to_shipment',
                    args: { shipment: this._shipmentOf(card), employee: row.id, scope, override },
                    freeze: true,
                    callback(r) {
                        const m = r && r.message;
                        if (!m) return;
                        if (m.over_capacity) {
                            self._matrixOverride(card, row, scope, m, then);
                            return;
                        }
                        // Lane labels, conflicts and the seat walk read item.headcount, and
                        // the next save writes it back, so placed blocks are patched here.
                        let placed = false;
                        self.swimItems.forEach(item => {
                            if (item.cardId === m.card_id) { item.headcount = m.headcount; placed = true; }
                        });
                        if (placed) self.swimItems = [...self.swimItems];
                        if (placed && override) {
                            frappe.show_alert({ message: __('Employee added. {0} is now over its seating capacity.', [card.id]), indicator: 'orange' }, 7);
                        } else if (placed) {
                            frappe.show_alert({ message: __('Employee added successfully. Vehicle capacity maintained.'), indicator: 'green' }, 5);
                        } else {
                            frappe.show_alert({ message: __('Employee added to {0} ({1} pax).', [m.card_id, m.headcount]), indicator: 'green' }, 5);
                        }
                        if (then) then(m);
                    },
                });
            },

            _matrixOverride(card, row, scope, m, then) {
                const self = this;
                const esc = (v) => frappe.utils.escape_html(String(v == null ? '' : v));
                const d = new frappe.ui.Dialog({
                    title: __('Vehicle Over Capacity'),
                    fields: [{
                        fieldname: 'info', fieldtype: 'HTML',
                        options: `
                            <p class="small">${__('Adding {0} to {1} would exceed the seating capacity of {2}.', [esc(row.name), esc(card.id), esc(m.vehicle)])}</p>
                            <table class="table table-sm table-bordered small mb-3">
                                <tr><td>${__('Peak passenger load now')}</td><td class="font-weight-bold text-right">${esc(m.load)}</td></tr>
                                <tr><td>${__('Seating capacity')}</td><td class="font-weight-bold text-right">${esc(m.limit)}</td></tr>
                            </table>
                            <p class="small text-muted">${__('Manual Override adds the employee anyway. The bus then shows as overloaded: the next card dropped on it will be refused, and the shipment generator will not seat further riders on it until the load is fixed in the shipment details.')}</p>`,
                    }],
                    primary_action_label: __('Manual Override'),
                    primary_action() {
                        d.hide();
                        self._matrixAdd(card, row, scope, 1, then);
                    },
                    secondary_action_label: __('Cancel'),
                    secondary_action() { d.hide(); },
                });
                d.show();
            },

            matrixCreateCard(row) {
                const self = this;
                const open = this._matrixOpenDirs(row);
                const d = new frappe.ui.Dialog({
                    title: __('Create New Shipment Card'),
                    fields: [
                        { fieldname: 'camp', fieldtype: 'Data', label: __('Origin (Accommodation)'), read_only: 1, default: row.camp },
                        { fieldname: 'shift', fieldtype: 'Data', label: __("Today's Rostered Shift"), read_only: 1,
                          default: [row.roster_shift, this.matrixRosterTimes(row)].filter(Boolean).join(' · ') },
                        { fieldname: 'stop_location', fieldtype: 'Link', options: 'Location', label: __('Destination (Stop Location)'), reqd: 1,
                          get_query: () => ({ filters: { location_type: 'Stop Location' } }) },
                        { fieldname: 'direction', fieldtype: 'Select', label: __('Direction'), reqd: 1,
                          options: open.map(f => ({ label: this._matrixDirLabel(f), value: f === 'RETURN' ? 'Return' : 'Outward' })),
                          default: open[0] === 'RETURN' ? 'Return' : 'Outward' },
                        { fieldname: 'passenger', fieldtype: 'Data', label: __('Passenger'), read_only: 1, default: row.name + ' (' + row.id + ') · 1 pax' },
                        ...this._matrixScopeFields(row),
                    ],
                    primary_action_label: __('Create Card'),
                    primary_action(values) {
                        frappe.call({
                            method: 'one_fm.one_fm.page.transportation_schedule.traceability_matrix.create_shipment_for_employee',
                            args: {
                                employee: row.id, stop_location: values.stop_location,
                                direction: values.direction, scope: values.scope,
                            },
                            freeze: true,
                            callback(r) {
                                if (!r.message) return;
                                d.hide();
                                self.refreshCards();
                                self.loadMatrix();
                                frappe.show_alert({ message: __('{0} created in the unassigned pool.', [r.message.card_id]), indicator: 'green' }, 5);
                            },
                        });
                    },
                });
                d.show();
                this._matrixLockScope(d, row);
            },

            // ── Removing stale riders ──
            matrixDeparted(row) {
                const legs = row.legs || [];
                return legs.length > 0 && legs.every(l => l.departed);
            },

            matrixDepartedTitle(row) {
                return this.matrixDeparted(row) ? __('Trip has departed. Riders can no longer be removed.') : '';
            },

            _matrixReasonField(value) {
                return {
                    fieldname: 'reason', fieldtype: 'Select', label: __('Reason'), reqd: 1,
                    options: [{ label: '', value: '' }].concat(MATRIX_REMOVAL_REASONS.map(r => ({ label: __(r), value: r }))),
                    default: value || '',
                };
            },

            // The reason the row's stale subtext already states.
            _matrixReasonFor(row) {
                const text = String(row.subtext || '');
                if (text.startsWith('Inactive')) return 'Resigned / Left';
                if (text.startsWith('Checked out') || text.startsWith('No accommodation')) return 'Checked out of accommodation';
                return '';
            },

            // A block's cardId may carry a direction suffix; the server keys on the bare id.
            _matrixCardKey(id) {
                return String(id || '').replace(/_(OUTBOUND|RETURN|OUT|RET)$/, '');
            },

            // Placed blocks carry their own headcount and the next save writes it back, so
            // they are patched here; cancelled cards leave the lane, which saves the plan.
            _matrixApplyResult(m) {
                const counts = m.headcounts || {};
                const cancelled = new Set(m.cancelled || []);
                let changed = false;
                this.swimItems.forEach(item => {
                    const key = this._matrixCardKey(item.cardId);
                    if (key in counts && item.headcount !== counts[key]) {
                        item.headcount = counts[key];
                        changed = true;
                    }
                });
                if (changed) this.swimItems = [...this.swimItems];
                const going = this.swimItems.filter(i => cancelled.has(this._matrixCardKey(i.cardId))).map(i => i.id);
                if (going.length) this._removeItems(going);
                this.refreshCards();
                this.loadMatrix();
            },

            // remove_from_cards. A card that would be left empty asks keep or cancel first.
            _matrixRemove(employees, cards, reason, onEmpty) {
                const self = this;
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.traceability_matrix.remove_from_cards',
                    args: {
                        employees: JSON.stringify(employees),
                        cards: JSON.stringify(cards),
                        reason,
                        on_empty: onEmpty || '',
                        plan: (this.currentPlan && this.currentPlan.name) || '',
                    },
                    freeze: true,
                    callback(r) {
                        const m = r && r.message;
                        if (!m) return;
                        if (m.needs_choice) {
                            self._matrixAskEmpty(m.empty_cards, (choice) => self._matrixRemove(employees, cards, reason, choice));
                            return;
                        }
                        self._matrixApplyResult(m);
                        frappe.show_alert({
                            message: m.cancelled.length
                                ? __('{0} employee(s) removed. Cancelled {1}.', [m.removed, m.cancelled.join(', ')])
                                : __('{0} employee(s) removed from the card.', [m.removed]),
                            indicator: 'green',
                        }, 5);
                    },
                });
            },

            _matrixAskEmpty(cards, choose) {
                const esc = (v) => frappe.utils.escape_html(String(v == null ? '' : v));
                const d = new frappe.ui.Dialog({
                    title: __('Card Left Empty'),
                    fields: [{
                        fieldname: 'info', fieldtype: 'HTML',
                        options: `<p class="small">${__('No riders will be left on {0}. Keep the empty card, or cancel it?', [esc(cards.join(', '))])}</p>`,
                    }],
                    primary_action_label: __('Cancel card'),
                    primary_action() { d.hide(); choose('cancel'); },
                    secondary_action_label: __('Keep empty card'),
                    secondary_action() { d.hide(); choose('keep'); },
                });
                d.show();
            },

            matrixRemoveFromCard(row) {
                const self = this;
                const esc = (v) => frappe.utils.escape_html(String(v == null ? '' : v));
                const legs = (row.legs || []).filter(l => !l.departed);
                if (!legs.length) return;
                const options = legs.map(l => ({ label: this.matrixLegDirection(l) + ' · ' + l.card, value: l.card }));
                if (legs.length > 1) options.push({ label: __('Both'), value: 'Both' });
                const d = new frappe.ui.Dialog({
                    title: __('Remove {0} from Card', [row.name]),
                    fields: [
                        { fieldname: 'info', fieldtype: 'HTML',
                          options: `<p class="small mb-0">${__('Card')}: <span class="font-weight-bold">${esc(legs.map(l => l.card).join(', '))}</span></p>` },
                        { fieldname: 'leg', fieldtype: 'Select', label: __('Leg'), reqd: 1,
                          options, default: options[options.length - 1].value },
                        this._matrixReasonField(this._matrixReasonFor(row)),
                    ],
                    primary_action_label: __('Remove from Card'),
                    primary_action(values) {
                        d.hide();
                        const cards = values.leg === 'Both' ? legs.map(l => l.card) : [values.leg];
                        self._matrixRemove([row.id], cards, values.reason, '');
                    },
                });
                d.show();
            },

            matrixManageCard(row) {
                const leg = (row.legs || []).find(l => !l.departed);
                if (!leg) return;
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.traceability_matrix.get_card_passengers',
                    args: { card: leg.card },
                    callback: (r) => { if (r && r.message) this._matrixManageDialog(r.message); },
                });
            },

            // Every rider of the card and its pair twin. Stale riders start ticked; ticking
            // everyone (or Cancel Entire Card) turns the confirm into a card cancel.
            _matrixManageDialog(m) {
                const self = this;
                const esc = (v) => frappe.utils.escape_html(String(v == null ? '' : v));
                const cards = (m.cards || []).filter(c => !c.departed);
                if (!cards.length) {
                    frappe.msgprint(__('Trip has departed. Riders can no longer be removed.'));
                    return;
                }
                const riders = m.riders || [];
                const ticked = new Set(riders.filter(r => r.stale).map(r => r.id));
                let cancelClicked = false;
                let wrapper = null;

                const legOptions = cards.map(c => ({ label: this._matrixDirLabel(c.own_direction) + ' · ' + c.card, value: c.card }));
                if (cards.length > 1) legOptions.push({ label: __('Both'), value: 'Both' });
                const legsChosen = () => {
                    const v = d.get_value('leg');
                    return v === 'Both' ? cards.map(c => c.card) : [v];
                };
                const summary = () => matrixCardSummary(riders, ticked, legsChosen());
                const cancelMode = (s) => s.allTicked && (s.activeLeaving > 0 || cancelClicked);
                const update = () => {
                    if (!wrapper) return;
                    const s = summary();
                    if (!s.allTicked) cancelClicked = false;
                    const cancel = cancelMode(s);
                    wrapper.find('.rp-manage-summary').text(
                        __('Removing {0} · Staying on card {1} · Seats freed {2}', [s.removing, s.staying, s.seatsFreed]));
                    wrapper.find('.rp-manage-warning').toggleClass('d-none', !cancel).text(
                        __('{0} active employees will become Missing from Card', [s.activeLeaving]));
                    const ok = s.removing > 0 && !!d.get_value('reason');
                    d.get_primary_btn()
                        .text(cancel ? __('Cancel Entire Card') : __('Remove Selected'))
                        .prop('disabled', !ok).toggleClass('disabled', !ok);
                };
                const syncTicks = () => {
                    wrapper.find('.rp-manage-tick').each((i, el) => { el.checked = ticked.has(el.dataset.id); });
                    update();
                };

                const d = new frappe.ui.Dialog({
                    title: __('Manage Card {0}', [cards.map(c => c.card).join(' / ')]),
                    size: 'large',
                    fields: [
                        { fieldname: 'leg', fieldtype: 'Select', label: __('Leg'), reqd: 1,
                          options: legOptions, default: legOptions[legOptions.length - 1].value, onchange: update },
                        Object.assign(this._matrixReasonField((riders.find(r => r.stale) || {}).stale_reason), { onchange: update }),
                        { fieldname: 'riders', fieldtype: 'HTML' },
                    ],
                    primary_action_label: __('Remove Selected'),
                    primary_action(values) {
                        const s = summary();
                        if (!s.removing || !values.reason) return;
                        d.hide();
                        if (cancelMode(s)) self._matrixCancel(legsChosen(), values.reason);
                        else self._matrixRemove(s.employees, legsChosen(), values.reason, '');
                    },
                });

                const staleCount = riders.filter(r => r.stale).length;
                const body = riders.map(r => `
                    <tr>
                      <td><input type="checkbox" class="rp-manage-tick" data-id="${esc(r.id)}"></td>
                      <td>${esc(r.name)}<div class="text-muted">${esc(r.id)}</div></td>
                      <td>${r.stale
                          ? `<span class="indicator-pill red">${__('Stale')}</span>${r.stale_reason ? `<div class="text-muted">${esc(__(r.stale_reason))}</div>` : ''}`
                          : `<span class="indicator-pill green">${__('Active')}</span>`}</td>
                      <td>${esc((r.legs || []).join(', '))}</td>
                    </tr>`).join('');
                wrapper = d.fields_dict.riders.$wrapper;
                wrapper.html(`
                    <div class="d-flex align-items-center mb-2">
                      ${staleCount > 1 ? `<a href="#" class="small rp-manage-all-stale">${__('Select all stale')}</a>` : ''}
                      <button type="button" class="btn btn-xs btn-danger ml-auto rp-manage-cancel">${__('Cancel Entire Card')}</button>
                    </div>
                    <table class="table table-sm small mb-2">
                      <thead><tr><th></th>${[__('Employee'), __('Status'), __('Card')].map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead>
                      <tbody>${body}</tbody>
                    </table>
                    <div class="rp-manage-summary small font-weight-bold"></div>
                    <div class="rp-manage-warning alert alert-warning small mt-2 mb-0 d-none"></div>`);
                wrapper.on('change', '.rp-manage-tick', (e) => {
                    if (e.target.checked) ticked.add(e.target.dataset.id);
                    else ticked.delete(e.target.dataset.id);
                    update();
                });
                wrapper.on('click', '.rp-manage-all-stale', (e) => {
                    e.preventDefault();
                    riders.filter(r => r.stale).forEach(r => ticked.add(r.id));
                    syncTicks();
                });
                wrapper.on('click', '.rp-manage-cancel', () => {
                    riders.forEach(r => ticked.add(r.id));
                    cancelClicked = true;
                    syncTicks();
                });
                d.show();
                syncTicks();
            },

            _matrixCancel(cards, reason) {
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.traceability_matrix.cancel_cards',
                    args: {
                        cards: JSON.stringify(cards),
                        reason,
                        plan: (this.currentPlan && this.currentPlan.name) || '',
                    },
                    freeze: true,
                    callback: (r) => {
                        const m = r && r.message;
                        if (!m) return;
                        this._matrixApplyResult(m);
                        frappe.show_alert({
                            message: __('Cancelled {0}. {1} active employee(s) are now Missing from Card.', [m.cancelled.join(', '), m.missing.length]),
                            indicator: 'orange',
                        }, 7);
                    },
                });
            },

            matrixClearStale() {
                const rows = this.matrixStaleRows;
                if (!rows.length) return;
                const esc = (v) => frappe.utils.escape_html(String(v == null ? '' : v));
                const list = rows.map(r => `<li>${esc(r.name)} (${esc(r.id)})</li>`).join('');
                frappe.confirm(
                    `<p>${__('Remove {0} stale employee(s) from every card they are on? Cards are kept, even when left empty.', [rows.length])}</p>`
                    + `<ul class="small mb-0">${list}</ul>`,
                    () => frappe.call({
                        method: 'one_fm.one_fm.page.transportation_schedule.traceability_matrix.clear_stale',
                        args: { employees: JSON.stringify(rows.map(r => r.id)) },
                        freeze: true,
                        callback: (r) => {
                            const m = r && r.message;
                            if (!m) return;
                            this._matrixApplyResult(m);
                            const skipped = (m.skipped || []).length;
                            frappe.show_alert({
                                message: skipped
                                    ? __('{0} stale employee(s) removed, {1} skipped.', [m.removed, skipped])
                                    : __('{0} stale employee(s) removed.', [m.removed]),
                                indicator: skipped ? 'orange' : 'green',
                            }, 6);
                        },
                    })
                );
            },

            // ─ Manifest generation (ported verbatim from vis version) ───────

            generateShipments() {
                // A run takes minutes, longer than a web request may last, so the server runs it
                // in the background and the page polls for the result.
                if (this.isGenerating) return;
                this.isGenerating = true;
                const self = this;
                const GEN = 'one_fm.one_fm.doctype.transportation_shipment.shipment_generator.';
                frappe.call({
                    method: GEN + 'enqueue_transportation_shipments',
                    type: 'POST',
                    callback: function (r) {
                        const run = r.message || {};
                        frappe.show_alert({
                            message: run.status === 'running'
                                ? __('Shipments are already being generated. The result will show here when it finishes.')
                                : __('Generating shipments in the background. This takes a few minutes.'),
                            indicator: 'blue'
                        }, 8);
                        self.pollGeneration(GEN + 'get_generation_status', run.run_id);
                    },
                    error: function (r) {
                        self.isGenerating = false;
                        self.showGenerateError(r);
                    }
                });
            },

            pollGeneration(method, runId) {
                const self = this;
                setTimeout(function () {
                    frappe.call({
                        method: method,
                        args: { run_id: runId },
                        callback: function (r) {
                            const res = r.message || {};
                            if (res.status === 'running') {
                                self.pollGeneration(method, runId);
                                return;
                            }
                            self.isGenerating = false;
                            if (res.status === 'done') {
                                self.showGenerateResult(res.summary || {});
                                return;
                            }
                            frappe.msgprint({
                                title: __('Generate Shipments'),
                                message: res.status === 'failed'
                                    ? __('Generate Shipments failed: {0}', [frappe.utils.escape_html(res.error || '')])
                                    : __('Generate Shipments stopped without a result. Check the Error Log and try again.'),
                                indicator: 'red',
                            });
                            self.refreshCards();
                        },
                        // A missed poll (slow network) is retried rather than ending the wait.
                        error: function () {
                            self.pollGeneration(method, runId);
                        }
                    });
                }, 5000);
            },

            showGenerateResult(s) {
                // The server refused to prune because it could not read any shift
                // demand at all. Say so loudly and for longer: the pool is
                // untouched, but nothing was rebuilt either, and a green
                // "0 created, 0 updated, 0 removed" reads like a quiet success.
                if (s.pruned === false) {
                    frappe.show_alert({
                        message: __('No shift demand could be read, so no cards were removed. Check that employees have an Accommodation Check-in.'),
                        indicator: 'orange'
                    }, 12);
                    this.refreshCards();
                    return;
                }
                this.showGenerateSummary(s);
                this.refreshCards();
            },

            showGenerateError(r) {
                let msg = (r && r.exception) || __('Unknown error');
                try {
                    if (r && r._server_messages) {
                        msg = JSON.parse(r._server_messages).map(m => JSON.parse(m).message).join(' ');
                    }
                } catch (e) { /* keep the exception text */ }
                frappe.msgprint({
                    title: __('Generate Shipments'),
                    message: __('Generate Shipments failed: {0}', [frappe.utils.escape_html(msg)]),
                    indicator: 'red',
                });
            },

            // One count per result; each non-zero count opens the cards, riders and reasons behind it.
            showGenerateSummary(s) {
                const esc = frappe.utils.escape_html;
                const counts = s.counts || {};
                const labels = {
                    created: __('Created'),
                    updated: __('Updated'),
                    unchanged: __('Unchanged'),
                    cancelled: __('Cancelled'),
                    skipped: __('Skipped'),
                    failed: __('Failed'),
                };
                const extra = [];
                // A placed card whose crew changed is reported apart from a rewritten pool
                // card: the run stayed where the dispatcher put it, only its people moved.
                if (s.refreshed) extra.push(__('{0} assigned run(s) re-crewed', [s.refreshed]));
                if (s.overflowed) extra.push(__('{0} overflow card(s) for joiners with no seat', [s.overflowed]));
                // Blocks whose card today's roster no longer produces. They are outlined on
                // the board and need removing by hand.
                if (s.flagged) extra.push(__('{0} block(s) need re-planning', [s.flagged]));
                // Sites left without cards because Transport Required = No, as
                // {site: riders skipped}. Absent or empty adds no text.
                const skippedSites = Object.entries(s.skipped_sites || {});
                if (skippedSites.length) {
                    extra.push(__('Skipped sites (Transport Required = No): {0}',
                        [skippedSites.map(([site, n]) => `${site} (${n})`).join(', ')]));
                }
                const tiles = Object.entries(labels).map(([key, label]) => {
                    const n = counts[key] || 0;
                    const count = n
                        ? `<button type="button" class="btn btn-link p-0 font-weight-bold" data-action="${key}">${n}</button>`
                        : `<span class="font-weight-bold">${n}</span>`;
                    return `<div class="mr-4">${count} ${esc(label)}</div>`;
                }).join('');
                const dialog = frappe.msgprint({
                    title: __('Shipments Generated'),
                    indicator: (counts.skipped || counts.failed || s.flagged) ? 'orange' : 'green',
                    message: `<div class="d-flex flex-wrap">${tiles}</div>
                        ${extra.length ? `<div class="text-muted small mt-2">${esc(extra.join(', '))}</div>` : ''}`,
                });
                dialog.$wrapper.find('[data-action]').on('click', (e) => {
                    const action = $(e.currentTarget).attr('data-action');
                    this.showGenerateDetail(s, action, labels[action]);
                });
            },

            // The rows behind one summary count, with a text filter.
            showGenerateDetail(s, action, label) {
                const esc = frappe.utils.escape_html;
                const text = (v) => esc(v == null ? '' : String(v));
                const link = (name) =>
                    `<a href="/app/transportation-shipment/${encodeURIComponent(name)}" target="_blank">${text(name)}</a>`;
                const who = (c) => c.employee ? `${text(c.employee_name)} (${text(c.employee)})` : '';
                let head, rows;
                if (action === 'skipped' || action === 'failed') {
                    head = [__('Employee'), __('Name'), __('Reason')];
                    rows = (s[action] || []).map(r => [text(r.employee), text(r.employee_name), text(r.reason)]);
                } else {
                    const cards = (s.cards || []).filter(c => c.action === action);
                    if (action === 'unchanged') {
                        head = [__('Card'), __('Direction'), __('Accommodation'), __('Shift'), __('Status'), __('Note')];
                        rows = cards.map(c => [link(c.card), text(c.direction), text(c.accommodation),
                            text(c.shift), text(c.status), text(c.note)]);
                    } else {
                        head = [__('Card'), __('Direction'), __('Employee'), __('Shift'), __('Field'),
                            __('Old'), __('New'), __('Reason')];
                        rows = cards.flatMap(c => (c.changes || []).length
                            ? c.changes.map(ch => [link(c.card), text(c.direction), who(ch), text(ch.shift),
                                text(__(ch.field)), text(ch.old), text(ch.new), text(ch.reason)])
                            : [[link(c.card), text(c.direction), '', text(c.shift), '', '', '', text(c.note)]]);
                    }
                }
                const d = new frappe.ui.Dialog({ title: `${label} (${rows.length})`, size: 'extra-large' });
                d.$body.html(`
                    <input type="search" class="form-control form-control-sm mb-3" placeholder="${text(__('Search'))}">
                    <div class="table-responsive">
                        <table class="table table-sm table-bordered mb-0">
                            <thead><tr>${head.map(h => `<th>${text(h)}</th>`).join('')}</tr></thead>
                            <tbody>${rows.map(r => `<tr>${r.map(v => `<td>${v}</td>`).join('')}</tr>`).join('')}</tbody>
                        </table>
                    </div>`);
                d.$body.find('input[type=search]').on('input', function () {
                    const q = (this.value || '').toLowerCase();
                    d.$body.find('tbody tr').each(function () {
                        $(this).toggleClass('d-none', !!q && !this.textContent.toLowerCase().includes(q));
                    });
                });
                d.show();
            },

            // Re-read the pool from the persisted shipments. Anything that changes a card
            // on the server - generating them, splitting one - goes through here rather
            // than trying to patch the browser's copy into agreement.
            refreshCards(then) {
                const self = this;
                frappe.call({
                    method: 'one_fm.one_fm.page.transportation_schedule.transportation_schedule.get_route_planner_data',
                    callback: function (rd) {
                        if (rd.message && rd.message.status === 'ok') {
                            self.planData.shipment_cards = rd.message.shipment_cards;
                            if (then) then(rd.message.shipment_cards);
                        }
                    }
                });
            },

            async openManifest() {
                if (!this.currentPlan || !this.currentPlan.name) {
                    frappe.show_alert({
                        message: 'No plan is loaded. Save a plan first before opening the manifest.',
                        indicator: 'orange'
                    });
                    return;
                }

                if (this.swimItems.length === 0) {
                    frappe.show_alert({
                        message: 'No assigned shipments to generate a manifest from.',
                        indicator: 'orange'
                    });
                    return;
                }

                // Navigate to the persistent manifest page
                const planName = this.currentPlan.name;
                const manifestUrl = `/app/transportation-manifest-page/${planName}`;
                window.open(manifestUrl, '_blank');

                frappe.show_alert({
                    message: `Manifest opened for plan "${this.currentPlan.title || planName}"`,
                    indicator: 'green'
                }, 4);
            },

            buildManifestData() {
                const slug = s => (s || '').replace(/[\s_]+/g, '-').replace(/[^a-zA-Z0-9\-]/g, '');

                const shipments = [], vehiclesList = [], routes = [];
                const shipEmp = {}, shipReturnEmp = {}, shipSite = {}, shipShift = {}, vMeta = {}, cMap = {};
                let si = 0;

                // Fix #6: Build shipments from swimItems (per direction actually placed)
                // instead of from assignedCards, to avoid phantom shipments
                this.swimItems.forEach(item => {
                    let card = this.planData.shipment_cards.find(c => c.id === item.cardId);
                    // Fuzzy-match for loaded plans where card IDs may have shifted
                    if (!card && (item._accommodation || item._stopLocation)) {
                        card = this.planData.shipment_cards.find(c =>
                            c.accommodation === item._accommodation &&
                            c.stop_location === item._stopLocation &&
                            c.direction === (item.direction || 'OUTBOUND') &&
                            (!item._shift || c.shift_name === item._shift)
                        );
                    }
                    if (!card) return;

                    const dirKey = `${item.cardId}_${item.direction}`;
                    if (cMap[dirKey]) return; // already created shipment for this card+direction

                    const lbl = `${slug(card.accommodation)}_${si}_${slug(card.site_location)}_${item.direction}`;
                    const idx = si++;

                    shipments.push({ label: lbl, pickups: [{}], deliveries: [{}] });
                    // The card's own riders, whichever way this leg travels. A return
                    // leg used to read a separate `return_employees` list that nothing
                    // ever filled, so every return leg on the manifest listed nobody
                    // while its card carried the people.
                    shipEmp[lbl] = card.employees || [];
                    shipReturnEmp[lbl] = item.direction === 'RETURN' ? (card.employees || []) : [];
                    shipSite[lbl] = card.site_location;
                    shipShift[lbl] = card.shift_name;
                    cMap[dirKey] = { lbl, idx };
                });

                this.planData.vehicles.forEach((v, vi) => {
                    vehiclesList.push({ label: v.label, startLocation: null });
                    vMeta[v.label] = {
                        accommodation: v.accommodation, driver: v.driver,
                        seats: v.seats, location: v.location,
                        license_plate: v.license_plate
                    };

                    // Sort vehicle items: trip stops by stopIndex, solo items by start time
                    const vItems = this.swimItems
                        .filter(i => i.vehicleId === v.id)
                        .sort((a, b) => {
                            // If both are in the same trip, sort by stopIndex
                            if (a.tripId && b.tripId && a.tripId === b.tripId) {
                                return (a.stopIndex || 0) - (b.stopIndex || 0);
                            }
                            // Otherwise sort by start time
                            return new Date(a.start) - new Date(b.start);
                        });
                    if (!vItems.length) return;

                    const visits = [], trans = [];
                    trans.push({ travelDuration: '0s', waitDuration: '0s', travelDistanceMeters: 0 });

                    vItems.forEach((item, idx) => {
                        const dirKey = `${item.cardId}_${item.direction}`;
                        const info = cMap[dirKey]; if (!info) return;
                        const sIdx = info.idx;
                        const hc = item.headcount || 0;
                        const iS = new Date(item.start).toISOString();
                        const iE = new Date(item.end).toISOString();
                        const dSec = Math.round((new Date(item.end) - new Date(item.start)) / 1000);

                        visits.push({
                            shipmentIndex: sIdx, isPickup: true, startTime: iS,
                            loadDemands: { seats: { amount: String(hc) } },
                            tripId: item.tripId || null,
                            tripName: item.tripName || null,
                            stopIndex: item.stopIndex || 0,
                            transitMinutes: item.transitMinutes || 0,
                            bufferMinutes: item.bufferMinutes || 0
                        });
                        const travelSec = (item.transitMinutes || 0) * 60 || dSec;
                        trans.push({
                            travelDuration: `${travelSec}s`,
                            waitDuration: `${(item.bufferMinutes || 0) * 60}s`,
                            travelDistanceMeters: Math.round(travelSec * 10)
                        });
                        visits.push({
                            shipmentIndex: sIdx, isPickup: false, startTime: iE,
                            loadDemands: { seats: { amount: String(-hc) } },
                            tripId: item.tripId || null,
                            tripName: item.tripName || null,
                            stopIndex: item.stopIndex || 0,
                            transitMinutes: item.transitMinutes || 0,
                            bufferMinutes: item.bufferMinutes || 0
                        });

                        const nxt = vItems[idx + 1];
                        const gap = nxt ? Math.max(0, new Date(nxt.start) - new Date(item.end)) : 0;
                        trans.push({
                            travelDuration: `${Math.round(gap / 1000)}s`, waitDuration: '0s',
                            travelDistanceMeters: Math.round(gap / 1000 * 8)
                        });
                    });

                    const rS = new Date(vItems[0].start).toISOString();
                    const rE = new Date(vItems[vItems.length - 1].end).toISOString();
                    const totMs = new Date(rE) - new Date(rS);

                    // Trip Time = sum of only actual trip item durations (excludes idle gaps between trips)
                    const tripTimeMs = vItems.reduce((sum, item) => {
                        return sum + (new Date(item.end) - new Date(item.start));
                    }, 0);

                    // Cap both at 24 hours (86400s) for a single daily manifest
                    const MAX_DAY_SEC = 86400;
                    const totalSec = Math.min(Math.round(totMs / 1000), MAX_DAY_SEC);
                    const tripSec = Math.min(Math.round(tripTimeMs / 1000), MAX_DAY_SEC);

                    routes.push({
                        vehicleIndex: vi, vehicleLabel: v.label,
                        vehicleStartTime: rS, vehicleEndTime: rE,
                        visits, transitions: trans,
                        metrics: {
                            travelDistanceMeters: 0,
                            totalDuration: `${totalSec}s`,
                            travelDuration: `${tripSec}s`
                        }
                    });
                });

                return {
                    request: {
                        model: {
                            shipments, vehicles: vehiclesList,
                            globalStartTime: this.planData.global_start,
                            globalEndTime: this.planData.global_end
                        }
                    },
                    response: { routes, skippedShipments: [], metrics: { totalCost: 0 } },
                    shipmentEmployees: shipEmp,
                    shipmentReturnEmployees: shipReturnEmp,
                    shipmentSiteLocations: shipSite,
                    shipmentShiftNames: shipShift,
                    vehicleMeta: vMeta
                };
            }
        },

        // ── Lifecycle ──────────────────────────────────────────────────────
        mounted() {
            this.$nextTick(() => {
                this.updateSvgWidth();
                const ro = new ResizeObserver(() => { this.updateSvgWidth(); this.updateLanesScroll(); });
                if (this.$refs.axisWrap) ro.observe(this.$refs.axisWrap);
                this._ro = ro;

                // Navigation pad: keep the top/bottom edge flags in step with the lanes.
                const area = this.$refs.lanesArea;
                if (area) {
                    this._onLanesScroll = () => this.updateLanesScroll();
                    area.addEventListener('scroll', this._onLanesScroll, { passive: true });
                    ro.observe(area);
                    this.updateLanesScroll();
                }
                this.navWake();

                // Apply saved theme
                this.applyTheme();

                // Apply the plan list and active plan fetched alongside the board data;
                // only fall back to fetching them here if either request failed.
                const pre = preloaded || {};
                if (pre.plans && pre.active) {
                    this.planList = pre.plans.message || [];
                    if (pre.active.message && pre.active.message.status === 'ok') {
                        this._applyLoadedPlan(pre.active.message);
                    }
                } else {
                    this.loadSavedAssignments();
                }
            });
        },

        // Rows added or removed change the scroll extent without a scroll or resize event.
        updated() {
            this.updateLanesScroll();
        },

        beforeUnmount() {
            if (this._ro) this._ro.disconnect();
            const area = this.$refs.lanesArea;
            if (area && this._onLanesScroll) area.removeEventListener('scroll', this._onLanesScroll);
            clearTimeout(this._navIdleTimer);
            this.navPanHoldStop();
            this.navTweenCancel();
            clearTimeout(this._filterTimer);
            this.stopMatrixTimer();
        }

    }).mount('#rp-app');
}

// ── Vue Template ──────────────────────────────────────────────────────────────

function injectRPVueTemplate() {
    if (document.getElementById('rp-vue-template')) return;
    const s = document.createElement('script');
    s.type = 'text/x-template';
    s.id = 'rp-vue-template';
    s.textContent = `
<div id="rp-shell">

  <!-- ── Drag time tooltip (5-min snap) ── -->
  <div v-if="dragTooltip"
       class="rp-drag-tooltip"
       :style="{
           left: dragTooltip.x + 'px',
           top: (dragTooltip.y - 44) + 'px'
       }">
    {{ dragTooltip.timeLabel }}
  </div>

  <!-- ── Multi-stop hover popup (rows-per-stop pax summary) ── -->
  <div v-if="hoverPopup && !isDraggingBlock"
       class="rp-stop-hover"
       :style="{
           left: hoverPopup.x + 'px',
           top: (hoverPopup.y + 18) + 'px'
       }">
    <div class="rp-stop-hover-title">
      {{ hoverPopup.groups.length > 1 ? 'Multi-Stop Route' : 'Route Stop' }}
    </div>
    <div class="rp-stop-hover-flow">
      <template v-for="(g, gi) in hoverPopup.groups" :key="'sh' + gi">
        <span class="rp-stop-hover-chip">
          <span class="rp-stop-hover-seq">Stop {{ g.seq }}</span>
          <span class="rp-stop-hover-acc">{{ g.accommodation }}</span>
          <span class="rp-stop-hover-pax">[{{ g.pax }} Pax]</span>
        </span>
        <span v-if="gi < hoverPopup.groups.length - 1" class="rp-stop-hover-arrow">&#10142;</span>
      </template>
    </div>
  </div>

  <!-- ══ Header ══ -->
  <div id="rp-header">
    <div id="rp-header-left">
      <div id="rp-title">Transportation Schedule</div>
    <div id="rp-plan-selector" style="display:flex;align-items:center;gap:8px;margin-top:4px;flex-wrap:wrap">
        <select :value="currentPlan ? currentPlan.name : ''"
                @change="switchPlan($event.target.value)"
                class="form-control input-sm"
                style="width:auto;min-width:160px">
          <option value="" disabled>Select a plan…</option>
          <option v-for="p in planList" :key="p.name" :value="p.name">
            {{ Number(p.is_default) ? '\u2605 ' : '' }}{{ p.title }} ({{ p.status }})
          </option>
        </select>
        <button class="rp-btn rp-btn-default"
                @click="createNewPlan">+ New Plan</button>
        <span v-if="currentPlan" class="indicator-pill"
              :class="currentPlan.status === 'Active' ? 'green' : currentPlan.status === 'Draft' ? 'orange' : 'gray'">
          {{ currentPlan.status }}
        </span>
        <span v-if="currentPlan && Number(currentPlan.is_default)" class="indicator-pill blue">
          \u2605 Default
        </span>
        <button v-if="currentPlan && currentPlan.status === 'Draft'"
                class="rp-btn rp-btn-success"
                @click="togglePlanStatus('Active')"
                title="Activate this route plan">
          ✓ Activate
        </button>
        <button v-if="currentPlan && currentPlan.status === 'Active'"
                class="rp-btn rp-btn-warning"
                @click="togglePlanStatus('Draft')"
                title="Set back to Draft">
          ↩ Deactivate
        </button>
        <button v-if="currentPlan && (currentPlan.status === 'Draft' || currentPlan.status === 'Active')"
                class="rp-btn rp-btn-default"
                @click="togglePlanStatus('Expired')"
                title="Mark this plan as expired">
          ✕ Expire
        </button>
        <span v-if="currentPlan && currentPlan.effective_from" class="text-muted" style="font-size:11px">
          {{ currentPlan.effective_from }}{{ currentPlan.effective_until ? ' → ' + currentPlan.effective_until : ' → ∞' }}
        </span>
        <span v-if="planLoading" class="text-muted" style="font-size:11px">Loading…</span>
        <span v-if="saveState" class="text-muted small">{{ saveState }}</span>
      </div>
    </div>
    <div id="rp-header-right">
      <!-- WI-002309: scheduling progress at a glance. Both counters are derived from
           the same reactive state the lanes are drawn from, so a drag updates them
           with the block rather than on the next load. -->
      <div class="rp-metrics">
        <div class="rp-metric" title="Shipment cards placed on a vehicle lane">
          <span class="rp-metric-label">Total Cards Planned</span>
          <span class="rp-metric-value">{{ totalCardsPlanned }}</span>
        </div>
        <div :class="['rp-metric', allCardsPlanned ? 'rp-metric-done' : '']"
             title="Shipment cards still waiting in the unassigned sidebar">
          <span class="rp-metric-label">Total Cards Remaining</span>
          <span class="rp-metric-value">{{ totalCardsRemaining }}</span>
        </div>
      </div>
      <button v-if="canSeeMatrix" class="rp-btn rp-btn-default" @click="openMatrix"
              :title="__('Open the employee transport status matrix')">
        <span class="rp-icon">fact_check</span> {{ __('Employee Traceability Matrix') }}
      </button>
      <div v-if="currentPlan" class="text-muted" style="font-size:12px; margin-right: 12px; display: flex; align-items: center; gap: 4px; color: var(--green, #16a34a)">
        <span class="rp-icon" style="font-size:16px;">check_circle</span> Auto-Saved
      </div>
      <button class="rp-btn rp-btn-default" :disabled="isGenerating" @click="generateShipments" title="Refresh unassigned shipments from Operations Shift data">
        <span class="rp-icon">{{ isGenerating ? 'hourglass_empty' : 'sync' }}</span> {{ isGenerating ? 'Generating…' : 'Generate Shipments' }}
      </button>
      <button class="rp-btn rp-btn-default rp-btn-manifest" :disabled="!canSave || !currentPlan" @click="openManifest">
        <span class="rp-icon">assignment</span> Manifest
      </button>
      <button class="rp-btn rp-btn-icon-only" @click="toggleTheme" :title="isDark ? 'Switch to light mode' : 'Switch to dark mode'">
        <span class="rp-icon">{{ isDark ? 'light_mode' : 'dark_mode' }}</span>
      </button>
    </div>
  </div>

  <!-- ══ Body ══ -->
  <div id="rp-body">

    <!-- ── Pool Panel ── -->
    <div id="rp-pool-panel">
      <div id="rp-pool-header">
        <div id="rp-pool-title">Unassigned Shipments</div>
        <!-- AC5: what the filters left, out of everything still unplaced. A bare
             count could not say whether 4 cards meant a quiet day or a narrow filter. -->
        <div id="rp-pool-count">
          <span>{{ poolCountLabel }}</span>
        </div>
      </div>

      <!-- AC1: three rows - global search, then the two entity pickers, then the two
           time pickers. Every control is full-width within its row so the sidebar's
           fixed width never truncates a shift name or grows a horizontal scrollbar. -->
      <div id="rp-pool-search">
        <div class="rp-filter-row">
          <div class="rp-filter-field">
            <input v-model="searchQuery" type="text" id="rp-search-input"
                   placeholder="Search site / accommodation..." />
            <button v-if="searchQuery" class="rp-filter-clear" @click="searchQuery = ''"
                    :title="__('Clear search')">&#x2715;</button>
          </div>
        </div>

        <div class="rp-filter-row">
          <div class="rp-filter-field">
            <input v-model="employeeQuery" type="text" class="rp-filter-input"
                   :placeholder="__('Employee name...')"
                   :title="__('Filter cards by an employee riding on them')" />
            <button v-if="employeeQuery" class="rp-filter-clear" @click="employeeQuery = ''"
                    :title="__('Clear employee name')">&#x2715;</button>
          </div>
          <div class="rp-filter-field">
            <!-- A datalist is the browser's own type-ahead: it narrows the list as the
                 dispatcher types (AC2) without another dropdown widget to maintain. -->
            <input v-model="shiftFilter" type="text" class="rp-filter-input"
                   list="rp-shift-options" :placeholder="__('Operation shift...')"
                   :title="__('Filter by operation shift — type to narrow the list')" />
            <datalist id="rp-shift-options">
              <option v-for="name in poolShiftOptions" :key="name" :value="name"></option>
            </datalist>
            <button v-if="shiftFilter" class="rp-filter-clear" @click="shiftFilter = ''"
                    :title="__('Clear operation shift')">&#x2715;</button>
          </div>
        </div>

        <div class="rp-filter-row">
          <select v-model="shiftStartFilter" id="rp-shift-start-filter"
                  class="rp-filter-select"
                  title="Filter unassigned shipments by shift start time">
            <option value="">All shift start times</option>
            <option v-for="opt in poolShiftStartOptions" :key="opt.value" :value="opt.value">
              Starts {{ opt.label }}
            </option>
          </select>
          <select v-model="shiftEndFilter" class="rp-filter-select"
                  :title="__('Filter unassigned shipments by shift end time')">
            <option value="">All shift end times</option>
            <option v-for="opt in poolShiftEndOptions" :key="opt.value" :value="opt.value">
              Ends {{ opt.label }}
            </option>
          </select>
        </div>
      </div>
      <div id="rp-pool-groups">

        <div v-for="group in poolGroups" :key="group.acc" class="rp-pool-group">
          <div class="rp-group-header" @click="toggleGroup(group.acc)">
            <span class="rp-group-label">{{ group.acc }}</span>
            <span class="rp-group-count">{{ group.cards.length }}</span>
            <span class="rp-group-chevron">{{ collapsedGroups[group.acc] ? '\u25b8' : '\u25be' }}</span>
          </div>

          <div v-show="!collapsedGroups[group.acc]" class="rp-group-cards">
            <div v-for="card in group.cards" :key="card.id"
                 :class="['rp-card', card.direction === 'OUTBOUND' ? 'rp-card-out' : 'rp-card-ret', selectedPoolCard && selectedPoolCard.id === card.id ? 'rp-card-selected' : '']"
                 draggable="true"
                 @dragstart="onCardDragStart($event, card)"
                 @dragend="onCardDragEnd"
                 @click="onCardTap(card)">
              <div class="rp-card-header">
                <span class="rp-card-site">{{ card.site_location }}</span>
                <span :class="['rp-card-dir', card.direction === 'OUTBOUND' ? 'rp-dir-out' : 'rp-dir-ret']">
                  {{ card.direction === 'OUTBOUND' ? '→ OUT' : '← RET' }}
                </span>
                <span :class="['rp-card-type', card.type === 'OLM' ? 'rp-tag-olm' : 'rp-tag-osm']">{{ card.type }}</span>
              </div>
              <!-- AC 2.5: this card holds the staff who did not fit on the bus its
                   parent was assigned to. On its own line, not in the header: every badge
                   up there refuses to shrink and the site name is the only flexible item,
                   so a third one squeezed "Kuwait Airways - T4" down to "K." in the
                   sidebar. -->
              <div v-if="card.is_split_overflow" class="rp-card-split-row">
                <span class="rp-card-type rp-tag-split"
                      :title="'Split from ' + (card.split_root || 'another card')">SPLIT OVERFLOW</span>
              </div>
              <div class="rp-card-shift" :title="card.shift_name">{{ card.shift_name }}</div>
              <div class="rp-card-meta">
                <span class="rp-card-meta-item">
                  <span class="rp-meta-icon"><span class="rp-icon">group</span></span>{{ card.headcount }} employees
                </span>
                <span class="rp-card-meta-item">
                  <span class="rp-meta-icon"><span class="rp-icon">location_on</span></span>{{ card.stop_location }}
                </span>
              </div>
              <div class="rp-card-windows">
                <div class="rp-window rp-window-out">
                  <span class="rp-window-label">SHIFT START</span>
                  <span class="rp-window-time">{{ fmtISO(card.shift_start) }}</span>
                </div>
                <div class="rp-window rp-window-ret">
                  <span class="rp-window-label">SHIFT END</span>
                  <span class="rp-window-time">{{ fmtISO(card.shift_end) }}</span>
                </div>
              </div>
              <div class="rp-card-employees">
                <span v-for="(e, ei) in chipEmployees(card).slice(0,3)" :key="card.id + '_' + ei" class="rp-emp-chip rp-emp-chip-call" @click.stop="handleEmployeeCall(e)" :title="empMobile(e) ? 'Call ' + empMobile(e) : 'No mobile number'">
                  {{ empName(e) }}
                  <span class="rp-icon rp-call-icon" :class="empMobile(e) ? '' : 'rp-call-disabled'">call</span>
                </span>
                <span v-if="card.employees.length > 3" class="rp-emp-chip rp-emp-more">+{{ card.employees.length - 3 }} more</span>
              </div>
            </div>
          </div>
        </div>

        <!-- Empty state -->
        <div v-if="poolGroups.length === 0" class="rp-pool-empty">
          <div v-if="assignedCards.size > 0 && filteredPoolCards.length === 0">\u2713 All cards assigned</div>
          <div v-else>No cards match your search</div>
        </div>

      </div>
    </div>

    <!-- ── Timeline Panel ── -->
    <div id="rp-timeline-panel">

      <!-- Toolbar -->
      <div id="rp-timeline-toolbar">
        <div id="rp-timeline-zoom">
          <button class="rp-btn-icon" title="Zoom In"  @click="zoomIn">+</button>
          <button class="rp-btn-icon" title="Zoom Out" @click="zoomOut">&#x2212;</button>
          <button class="rp-btn-icon" title="Fit all"  @click="fitAll">&#x229d; Fit</button>
          <button class="rp-btn-icon rp-btn-icon-label" title="Show full 24 hours" @click="show24h()">24h</button>
          <button class="rp-btn-icon rp-btn-icon-label" title="Show working hours (05:00–19:00)" @click="showWorkHours()"><span class="rp-icon" style="font-size:14px">schedule</span> Work</button>
        </div>
        <span v-if="blockFilter.active" class="rp-block-count">{{ blockCountLabel }}</span>
        <label class="rp-lane-groupby-wrap">
          <span>{{ __('Group by') }}</span>
          <select v-model="laneGroupBy" class="rp-filter-select rp-lane-groupby" :title="__('Group by')">
            <option value="">{{ __('None') }}</option>
            <option value="location">{{ __('Vehicle Location') }}</option>
            <option value="type">{{ __('Vehicle Type') }}</option>
          </select>
        </label>
        <div class="rp-tb-hint">
          Drag cards to lanes &nbsp;&middot;&nbsp; Drag blocks to reposition &nbsp;&middot;&nbsp;
          Scroll to pan &nbsp;&middot;&nbsp; Ctrl + Scroll to zoom
        </div>
        <div id="rp-timeline-legend">
          <span class="rp-legend-item rp-legend-out">Outbound</span>
          <span class="rp-legend-item rp-legend-ret">Return</span>
          <span class="rp-legend-item rp-legend-mixed">Mixed</span>
          <span class="rp-legend-item rp-legend-conflict">Conflict</span>
          <span class="rp-legend-item rp-legend-overcap">Overcapacity</span>
        </div>
      </div>

      <!-- Grid: axis row + scrollable lanes -->
      <div id="rp-grid-container"
           @mousemove="navWake" @mouseenter="navWake" @touchstart.passive="navWake" @focusin="navWake">

        <!-- Floating navigation pad -->
        <div class="rp-navpad"
             :class="{ 'rp-navpad-idle': navIdle, 'rp-navpad-dragging': draggingCard || isDraggingBlock }">
          <button class="rp-btn-icon rp-navpad-up" :disabled="navAtTop"
                  @click="navVertical(-1, $event)"
                  :title="__('Scroll up one screen of lanes (Shift: previous group)')"
                  :aria-label="__('Scroll up')">&#x25b2;</button>
          <button class="rp-btn-icon rp-navpad-left" :disabled="navAtLeft"
                  @pointerdown="navPanHoldStart(-1)" @pointerup="navPanHoldStop()"
                  @pointerleave="navPanHoldStop()" @pointercancel="navPanHoldStop()"
                  @click="$event.detail === 0 && navPan(-1)"
                  :title="__('Pan left by half the visible time range (hold to keep scrolling)')"
                  :aria-label="__('Pan left')">&#x25c0;</button>
          <button class="rp-btn-icon rp-navpad-right" :disabled="navAtRight"
                  @pointerdown="navPanHoldStart(1)" @pointerup="navPanHoldStop()"
                  @pointerleave="navPanHoldStop()" @pointercancel="navPanHoldStop()"
                  @click="$event.detail === 0 && navPan(1)"
                  :title="__('Pan right by half the visible time range (hold to keep scrolling)')"
                  :aria-label="__('Pan right')">&#x25b6;</button>
          <button class="rp-btn-icon rp-navpad-down" :disabled="navAtBottom"
                  @click="navVertical(1, $event)"
                  :title="__('Scroll down one screen of lanes (Shift: next group)')"
                  :aria-label="__('Scroll down')">&#x25bc;</button>
          <button class="rp-btn-icon rp-navpad-center" :disabled="navAtHome"
                  @click="navCenter()"
                  :title="__('Centre the selected block, or return to the start of the Work window')">&#x25ce; {{ __('Center') }}</button>
        </div>

        <!-- Sticky time axis -->
        <div id="rp-axis-row">
          <div class="rp-lane-label rp-label-stub"></div>
          <div id="rp-axis-wrap" ref="axisWrap">
            <svg :width="svgWidth" height="44" style="display:block;overflow:visible;">
              <!-- Tick lines -->
              <line v-for="tick in axisTicks" :key="'tl' + tick.key"
                    :x1="tick.x" :x2="tick.x"
                    :y1="tick.isMajor ? 20 : 32" y2="44"
                    :stroke="tick.isMajor ? '#aaa' : '#e0e0e0'" stroke-width="1"/>
              <!-- Hour / half-hour labels -->
              <text v-for="tick in axisTicks.filter(t => t.label)" :key="'lbl' + tick.key"
                    :x="tick.x" y="16"
                    text-anchor="middle"
                    :font-weight="tick.isMajor ? '600' : '400'"
                    :fill="tick.isMajor ? '#444' : '#aaa'"
                    font-size="11" font-family="'Google Sans', Roboto, sans-serif">
                {{ tick.label }}
              </text>
            </svg>
          </div>
        </div>

        <!-- Scrollable vehicle rows -->
        <div id="rp-lanes-area" ref="lanesArea">
          <template v-for="row in laneRows" :key="row.type === 'group' ? 'grp_' + row.key : row.vehicle.id">
          <div v-if="row.type === 'group'" class="rp-lane-group-header" :data-group-key="row.key">
            <div class="rp-lane-label rp-lane-group-label" :title="row.name">
              <span class="rp-lane-group-name">{{ row.name }}</span>
              <span class="rp-lane-group-counts">{{ __('{0} vehicles · {1} trips', [row.vehicleCount, row.tripCount]) }}</span>
            </div>
          </div>
          <template v-else>
          <template v-for="vehicle in [row.vehicle]" :key="vehicle.id">
          <div
               :class="['rp-lane-row', row.laneIndex % 2 === 1 ? 'rp-lane-alt' : '', lockedLaneIds.has(vehicle.id) ? 'rp-lane-locked' : '']"
               :data-vehicle-id="vehicle.id">

            <!-- Vehicle label column -->
            <div class="rp-lane-label">
              <div class="rp-gv-plate">
                {{ vehicleString(vehicle) }}
                <span v-if="lockedLaneIds.has(vehicle.id)" class="rp-lock-badge" title="Reserved for a multi-day run — blocked for other shipments">&#x1F512;</span>
                <span v-else-if="upcomingLockByVehicle[vehicle.id]" class="rp-lock-upcoming" :title="'Reserved for an upcoming multi-day run from ' + upcomingLockByVehicle[vehicle.id]">&#x1F512; from {{ upcomingLockByVehicle[vehicle.id] }}</span>
              </div>
              <!-- Max Passenger Capacity, which is what every seat check is against.
                   The raw seat count is one higher on a bus whose count includes the
                   driver, so the lane advertised 4 on a RAIZE that may carry 3
. -->
              <div class="rp-gv-meta">{{ vehicle.driver }} &middot; {{ passengerSeats(vehicle) }} seats</div>
              <div class="rp-gv-acc">{{ vehicle.accommodation }}</div>
            </div>

            <!-- SVG swimlane canvas -->
            <div class="rp-lane-svg-wrap"
                 @dragover="onLaneDragOver"
                 @drop="onLaneDrop($event, vehicle)"
                 @click="onLaneTap($event, vehicle)">
              <svg :width="svgWidth" :height="rowHeight"
                   class="rp-lane-svg"
                   @wheel.prevent="onSvgWheel"
                   @click.self="closeDetail">

                <!-- Vertical grid lines -->
                <line v-for="tick in axisTicks" :key="'g' + tick.key"
                      :x1="tick.x" :x2="tick.x" y1="0" :y2="rowHeight"
                      :stroke="tick.isMajor ? '#ebebeb' : '#f6f6f6'" stroke-width="1"/>

                <!-- Locked-lane wash: a vehicle held by an active multi-day lock is
                     blocked out for any other shipment (TR-8). -->
                <rect v-if="lockedLaneIds.has(vehicle.id)" x="0" y="0" :width="svgWidth" :height="rowHeight"
                      fill="rgba(120,120,120,0.10)" style="pointer-events:none"/>

                <!-- Drop target highlight when dragging a card -->
                <rect v-if="draggingCard" x="0" y="0" :width="svgWidth" :height="rowHeight"
                      fill="rgba(249,115,22,0.04)"
                      stroke="#f97316" stroke-width="1.5" stroke-dasharray="6,4"/>

                <!-- ── Trip chain connectors ── -->
                <template v-for="conn in tripConnectors(vehicle.id)" :key="conn.key">
                  <line :x1="conn.x1" :y1="conn.y" :x2="conn.x2" :y2="conn.y"
                        stroke="#7c3aed" stroke-width="2" stroke-dasharray="4,3"
                        style="pointer-events:none"/>
                  <circle :cx="conn.x1" :cy="conn.y" r="3" fill="#7c3aed" style="pointer-events:none"/>
                  <circle :cx="conn.x2" :cy="conn.y" r="3" fill="#7c3aed" style="pointer-events:none"/>
                </template>

                <!-- ── Swim items (merged trip view) ── -->
                <template v-for="entry in mergedItemsByVehicle[vehicle.id]" :key="entry.type === 'merged' ? 'trip_' + entry.tripId : entry.item.id">

                  <!-- ═══ Single (non-chained) block ═══ -->
                  <g v-if="entry.type === 'single'"
                     :class="[isDraggingBlock && bsel(entry.item) ? 'rp-block-grabbing' : 'rp-block-grab', blockDim(entry) ? 'rp-block-dim' : '']"
                     @mousedown="onBlockMouseDown($event, entry.item)"
                     @touchstart.prevent="onBlockTouchStart($event, entry.item)"
                     @mouseenter="showStopHover($event, [entry.item])"
                     @mousemove="moveStopHover($event)"
                     @mouseleave="hideStopHover()"
                     @click.stop="onBlockClick(entry.item, $event)">

                    <!-- Native tooltip showing full site name + shift + time + driver -->
                    <title>{{ bcard(entry.item).needs_replan ? '⚠ ' + __('Re-plan') + ' — ' : '' }}{{ bcard(entry.item).site_location || 'Unknown' }} — {{ bcard(entry.item).shift_name || '' }} | {{ fmtTime(entry.item.start) }}–{{ fmtTime(entry.item.end) }} · {{ entry.item.headcount }} pax · Driver: {{ blockDriver(entry.item, vehicle) }}</title>

                    <!-- Clip path for text overflow -->
                    <defs>
                      <clipPath :id="'sclip-' + entry.item.id">
                        <rect :x="bx(entry.item)" :y="by(entry.item)"
                              :width="bw(entry.item)" :height="bh(entry.item)" rx="5"/>
                      </clipPath>
                    </defs>

                    <rect :x="bx(entry.item) + 1" :y="by(entry.item) + 2"
                          :width="bw(entry.item)" :height="bh(entry.item)"
                          fill="rgba(0,0,0,0.10)" rx="5"/>
                    <rect :x="bx(entry.item)" :y="by(entry.item)"
                          :width="bw(entry.item)" :height="bh(entry.item)"
                          :fill="bfill(entry.item)"
                          :stroke="bsel(entry.item) ? '#f97316' : (bcard(entry.item).needs_replan ? '#d97706' : 'transparent')"
                          :stroke-dasharray="bcard(entry.item).needs_replan && !bsel(entry.item) ? '6 3' : null"
                          stroke-width="2.5" rx="5"/>

                    <!-- Clipped text group -->
                    <g :clip-path="'url(#sclip-' + entry.item.id + ')'">

                      <!-- Line 1: Direction arrow + trip name -->
                      <text v-if="bw(entry.item) >= 18"
                            :x="bx(entry.item) + 8" :y="by(entry.item) + 18"
                            fill="white" font-size="12"
                            font-weight="700" dominant-baseline="middle"
                            style="user-select:none;pointer-events:none">
                        {{ entry.item.direction === 'OUTBOUND' ? '\u2192' : '\u2190' }}{{ entry.item.tripName ? ' ' + entry.item.tripName : (entry.item.direction === 'OUTBOUND' ? ' To' : ' From') }}
                      </text>

                      <!-- Line 2: Site name (bold, large) -->
                      <text v-if="bw(entry.item) >= 40 && bh(entry.item) >= 36"
                            :x="bx(entry.item) + 8" :y="bcy(entry.item) + 2"
                            fill="white" font-size="14" font-weight="700"
                            dominant-baseline="middle"
                            style="user-select:none;pointer-events:none">
                        {{ bcard(entry.item).site_location }}
                      </text>

                      <!-- Line 3: Time range + headcount -->
                      <text v-if="bw(entry.item) >= 60 && bh(entry.item) >= 50"
                            :x="bx(entry.item) + 8" :y="by(entry.item) + bh(entry.item) - 12"
                            fill="rgba(255,255,255,0.85)" font-size="12"
                            dominant-baseline="middle"
                            style="user-select:none;pointer-events:none">
                        {{ fmtTime(entry.item.start) }}–{{ fmtTime(entry.item.end) }} · {{ entry.item.headcount }} pax
                      </text>

                      <!-- Line 4: driver holding the vehicle for this block.
                           Handed-over blocks are marked so a rotation is visible at a
                           glance; blocks on the permanent driver read plainly. -->
                      <text v-if="bw(entry.item) >= 60 && bh(entry.item) >= 68"
                            :x="bx(entry.item) + 8" :y="by(entry.item) + bh(entry.item) - 27"
                            fill="rgba(255,255,255,0.95)" font-size="11"
                            :font-weight="handoverAt(vehicle.id, entry.item.start) ? '700' : '400'"
                            dominant-baseline="middle"
                            style="user-select:none;pointer-events:none">
                        {{ handoverAt(vehicle.id, entry.item.start) ? '⇄ ' : '' }}{{ blockDriver(entry.item, vehicle) }}
                      </text>

                    </g>

                    <rect v-if="bw(entry.item) >= 24"
                          :x="bx(entry.item) + bw(entry.item) - 5" :y="by(entry.item) + 4"
                          width="3" :height="bh(entry.item) - 8"
                          fill="rgba(255,255,255,0.22)" rx="1.5"
                          style="cursor:ew-resize;pointer-events:none"/>
                  </g>

                  <!-- ═══ Merged trip block ═══ -->
                  <g v-else
                     class="rp-block-grab"
                     :class="{ 'rp-block-dim': blockDim(entry) }"
                     @mouseenter="showStopHover($event, entry.stops)"
                     @mousemove="moveStopHover($event)"
                     @mouseleave="hideStopHover()"
                     @click.stop="onBlockClick(entry.primaryItem, $event)">

                    <!-- Native tooltip showing all stops + time -->
                    <title>{{ entry.stops.some(s => bcard(s).needs_replan) ? '⚠ ' + __('Re-plan') + ' — ' : '' }}{{ entry.tripName ? entry.tripName + ' — ' : '' }}{{ entry.stopLabels.join(' → ') }} | {{ fmtTime(entry.start) }}–{{ fmtTime(entry.end) }} · {{ __('peak') }} {{ entry.headcount }} {{ __('aboard') }} · {{ entry.riders }} {{ __('riders in total') }} · Driver: {{ blockDriver(entry, vehicle) }}</title>

                    <!-- Clip path scoped to block bounds -->
                    <defs>
                      <clipPath :id="'mclip-' + entry.tripId">
                        <rect :x="mbx(entry)" :y="mby(entry)"
                              :width="mbw(entry)" :height="mbh(entry)" rx="5"/>
                      </clipPath>
                    </defs>

                    <!-- Drop shadow -->
                    <rect :x="mbx(entry) + 1" :y="mby(entry) + 2"
                          :width="mbw(entry)" :height="mbh(entry)"
                          fill="rgba(0,0,0,0.10)" rx="5"/>
                    <!-- Block body -->
                    <rect :x="mbx(entry)" :y="mby(entry)"
                          :width="mbw(entry)" :height="mbh(entry)"
                          :fill="mfill(entry)"
                          :stroke="selectedItem && entry.stops.some(s => s.id === selectedItem.id) ? '#f97316' : (entry.stops.some(s => bcard(s).needs_replan) ? '#d97706' : 'transparent')"
                          :stroke-dasharray="entry.stops.some(s => bcard(s).needs_replan) && !(selectedItem && entry.stops.some(s => s.id === selectedItem.id)) ? '6 3' : null"
                          stroke-width="2.5" rx="5"/>

                    <!-- Clipped content group -->
                    <g :clip-path="'url(#mclip-' + entry.tripId + ')'">

                      <!-- Line 1: Trip name + direction arrow -->
                      <text v-if="mbw(entry) >= 18"
                            :x="mbx(entry) + 8" :y="mby(entry) + 16"
                            fill="white" font-size="12"
                            font-weight="700" dominant-baseline="middle"
                            style="user-select:none;pointer-events:none">
                        {{ entry.direction === 'OUTBOUND' ? '\u2192' : '\u2190' }} {{ entry.tripName || (entry.direction === 'OUTBOUND' ? 'To' : 'From') }}
                      </text>

                      <!-- Stop names — listed vertically, capped by available height -->
                      <template v-for="(label, si) in entry.stopLabels" :key="'sl'+si">
                        <text v-if="mbw(entry) >= 40 && (mby(entry) + 34 + si * 18) < (mby(entry) + mbh(entry) - 22)"
                              :x="mbx(entry) + 8"
                              :y="mby(entry) + 33 + si * 18"
                              fill="white" font-size="13" font-weight="700"
                              dominant-baseline="middle"
                              style="user-select:none;pointer-events:none">
                          {{ entry.stopLabels.length > 1 ? '• ' : '' }}{{ label }}
                        </text>
                      </template>
                      <!-- "+N more" if truncated -->
                      <text v-if="entry.stopLabels.length > Math.floor((mbh(entry) - 56) / 18) && Math.floor((mbh(entry) - 56) / 18) > 0"
                            :x="mbx(entry) + 8"
                            :y="mby(entry) + 33 + Math.floor((mbh(entry) - 56) / 18) * 18"
                            fill="rgba(255,255,255,0.75)" font-size="11" font-weight="600"
                            dominant-baseline="middle"
                            style="user-select:none;pointer-events:none">
                        +{{ entry.stopLabels.length - Math.floor((mbh(entry) - 56) / 18) }} more
                      </text>

                      <!-- Bottom: Time range + peak aboard (not the sum of every stop) -->
                      <text v-if="mbw(entry) >= 60 && mbh(entry) >= 40"
                            :x="mbx(entry) + 8" :y="mby(entry) + mbh(entry) - 10"
                            fill="rgba(255,255,255,0.85)" font-size="12"
                            dominant-baseline="middle"
                            style="user-select:none;pointer-events:none">
                        {{ fmtTime(entry.start) }}–{{ fmtTime(entry.end) }} · {{ entry.headcount }} pax
                      </text>

                      <!-- Driver holding the vehicle for this trip -->
                      <text v-if="mbw(entry) >= 60 && mbh(entry) >= 58"
                            :x="mbx(entry) + 8" :y="mby(entry) + mbh(entry) - 25"
                            fill="rgba(255,255,255,0.95)" font-size="11"
                            :font-weight="handoverAt(vehicle.id, entry.start) ? '700' : '400'"
                            dominant-baseline="middle"
                            style="user-select:none;pointer-events:none">
                        {{ handoverAt(vehicle.id, entry.start) ? '⇄ ' : '' }}{{ blockDriver(entry, vehicle) }}
                      </text>

                    </g>

                    <!-- Resize handle (outside clip for visibility) -->
                    <rect v-if="mbw(entry) >= 24"
                          :x="mbx(entry) + mbw(entry) - 5" :y="mby(entry) + 4"
                          width="3" :height="mbh(entry) - 8"
                          fill="rgba(255,255,255,0.22)" rx="1.5"
                          style="cursor:ew-resize;pointer-events:none"/>
                  </g>
                </template>

              </svg>
            </div>
          </div>
          </template>
          </template>
          </template>

          <!-- Empty vehicles -->
          <div v-if="planData.vehicles.length === 0" class="rp-empty-state">
            No vehicles available for today
          </div>
        </div>

      </div>
    </div>

    <!-- ── Detail Panel (slides in when a block is selected) ── -->
    <div id="rp-detail-panel" :class="{ 'rp-detail-open': selectedItem && selectedCard }">
      <template v-if="selectedItem && selectedCard">
        <div id="rp-detail-header">
          <div id="rp-detail-title">Shipment Details</div>
          <!-- Offered on every run that has a stop. stopViewMode is shared across
               selections, so hiding it on a one-stop run left compact mode stuck on with
               no way back to the detail. -->
          <div class="rp-view-toggle" v-if="selectedTripStops.length > 0">
            <button class="rp-view-btn" :class="{ 'rp-view-btn-on': stopViewMode === 'compact' }"
                    @click="stopViewMode = 'compact'"
                    :title="__('Compact — one line per stop, for reordering')">{{ __('Compact') }}</button>
            <button class="rp-view-btn" :class="{ 'rp-view-btn-on': stopViewMode === 'detailed' }"
                    @click="stopViewMode = 'detailed'"
                    :title="__('Detailed — full stop information')">{{ __('Detailed') }}</button>
          </div>
          <button id="rp-detail-close" @click="closeDetail">&#x2715;</button>
        </div>

        <div id="rp-detail-body">

          <!-- Direction + Vehicle badges -->
          <div class="rp-detail-badges">
            <span :class="['rp-dir-badge', dirBadgeClass(selectedItem.direction)]">
              {{ dirLabel(selectedItem.direction) }}
            </span>
            <span v-if="selectedItem.tripName" class="rp-dir-badge" style="background:#e8f5e9;color:#2e7d32">
              {{ selectedItem.tripName }}
            </span>
            <span v-if="selectedTripStops.length > 0" class="rp-dir-badge" style="background:#f3e8fd;color:#7c3aed">
              {{ selectedTripStops.length }} Stops
            </span>
            <span class="rp-dir-badge" style="background:#e3f2fd;color:#1565c0">
              {{ vehicleLabelForItem(selectedItem) }}
            </span>
            <span v-if="selectedCard.needs_replan" class="rp-dir-badge rp-badge-replan"
                  :title="selectedCard.replan_reason">{{ __('RE-PLAN') }}</span>
          </div>
          <!-- Set by Generate Shipments: today's roster no longer produces this card, so
               its riders were moved to the cards they now ride. Removing the block lets
               the next run clear it from the pool. -->
          <div v-if="selectedCard.needs_replan" class="rp-replan-note">{{ selectedCard.replan_reason }}</div>

          <!-- ═══ TRIP VIEW: multiple stops ═══ -->
          <template v-if="selectedTripStops.length > 0">

            <!-- Trip time summary -->
            <div class="rp-detail-card">
              <div class="rp-detail-row-label" style="padding:0 0 6px 0">{{ selectedItem.tripName ? selectedItem.tripName + ' — ' : '' }}Trip Timeline</div>
              <div class="rp-detail-time-display">
                {{ fmtISO(tripStartsAt()) }}
                <span class="rp-detail-time-arrow">\u2192</span>
                {{ fmtISO(tripEndsAt()) }}
                <span class="rp-detail-time-dur">({{ Math.round((new Date(tripEndsAt()) - new Date(tripStartsAt())) / 60000) }} min)</span>
              </div>
            </div>

            <!-- Leaving the camp: the first leg of the run, and the only one before
                 this that no card is filed against - so half an hour of the journey was
                 accounted for nowhere between the timeline and the first stop. -->
            <div class="rp-detail-card" v-if="campLegPlaces().length">
              <div style="display:flex;align-items:center;gap:8px">
                <span class="rp-icon" style="font-size:18px;color:#4338ca">home</span>
                <div style="font-size:13px;font-weight:700;color:#111">
                  {{ __('Departure from Camp') }}
                </div>
              </div>
              <div class="rp-detail-row" style="padding:6px 0 0 30px">
                <div class="rp-detail-row-icon"><span class="rp-icon">place</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">{{ __('Stop Location') }}</div>
                  <div class="rp-detail-row-value">{{ campLegPlaces().join(', ') }}</div>
                </div>
              </div>
              <div class="rp-detail-row" style="padding:4px 0 0 30px">
                <div class="rp-detail-row-icon"><span class="rp-icon">schedule</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">
                    {{ __('Leaves Camp') }} &rarr; {{ __('Reaches') }} {{ firstStopName() }}
                  </div>
                  <div class="rp-detail-row-value">
                    {{ fmtISO(tripStartsAt()) }} &rarr; {{ fmtISO(firstStopStartsAt()) }}
                  </div>
                </div>
              </div>
              <div class="rp-detail-row" style="padding:4px 0 0 30px" v-if="selectedTripLegs.qoa_time">
                <div class="rp-detail-row-icon"><span class="rp-icon">alarm</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">{{ __('Driver QOA Report Time') }}</div>
                  <div class="rp-detail-row-value">{{ fmtClock(selectedTripLegs.qoa_time) }}</div>
                </div>
              </div>
              <div class="rp-detail-row" style="padding:4px 0 3px 30px">
                <div class="rp-detail-row-icon"><span class="rp-icon">timer</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">{{ __('Transit & Buffer') }}</div>
                  <div class="rp-detail-row-value">
                    {{ campLegMinutes().transit }} min transit
                    &middot; {{ campLegMinutes().buffer }} min buffer
                  </div>
                </div>
              </div>
            </div>

            <!-- Stops grouped under their pickup accommodation camp banner -->
            <template v-for="(camp, ci) in selectedTripStopsByCamp" :key="'camp_' + ci">

              <!-- Accommodation camp banner: everything below it boards at this camp -->
              <div class="rp-detail-card" style="background:#eef2ff;border-color:#c7d2fe">
                <div style="display:flex;align-items:center;justify-content:space-between">
                  <div style="display:flex;align-items:center;gap:8px">
                    <span class="rp-icon" style="font-size:18px;color:#4338ca">home</span>
                    <div style="font-size:13px;font-weight:700;color:#111">{{ camp.accommodation }}</div>
                  </div>
                  <div class="rp-detail-row-label" style="margin:0">
                    {{ camp.stops.length }} stop<span v-if="camp.stops.length !== 1">s</span>
                    · {{ camp.stops.reduce((sum, s) => sum + ((s.card.employees || []).length), 0) }} pax
                  </div>
                </div>
              </div>

              <!-- Each stop under this camp (draggable for reorder) -->
              <div v-for="stop in camp.stops" :key="stop.item.id"
                   class="rp-detail-card rp-stop-draggable"
                   :class="{ 'rp-stop-compact-row': stopViewMode === 'compact' }"
                   draggable="true"
                   @dragstart="onStopDragStart($event, stop.stopNum - 1)"
                   @dragover.prevent="onStopDragOver($event, stop.stopNum - 1)"
                   @dragend="onStopDragEnd($event)"
                   @drop.prevent="onStopDrop($event, stop.stopNum - 1)"
                   @click.stop="selectedItem = stop.item"
                   :title="__('Click to act on this stop')"
                   :class="{ 'rp-stop-drag-over': stopDragOverIndex === (stop.stopNum - 1) && stopDragSourceIndex !== null && stopDragSourceIndex !== (stop.stopNum - 1) }"
                   :style="'cursor:pointer;border-left:3px solid ' + (stop.item.id === selectedItem.id ? '#f97316' : '#1565c0')">
                <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
                  <!-- Tick to include this stop in a multi-stop removal.
                       .stop so ticking does not also re-select the stop underneath. -->
                  <input type="checkbox" class="rp-stop-check"
                         :checked="selectedStopIds.has(stop.item.id)"
                         @click.stop="toggleStopChecked(stop.item.id)"
                         :title="__('Select this stop for removal')">
                  <span class="rp-icon rp-stop-drag-handle" title="Drag to reorder">drag_indicator</span>
                  <!-- AC1: one click per position, for laptops and zoomed-in screens
                       where a long vertical drag is the awkward part. Hidden at the ends
                       of the run rather than disabled-looking, so the only arrows on
                       screen are ones that do something. -->
                  <span class="rp-stop-move">
                    <button v-if="canMoveStopUp(stop.stopNum)" class="rp-stop-move-btn"
                            @click.stop="moveStopUp(stop.stopNum)"
                            :title="__('Move this stop up one position')">&#x25b2;</button>
                    <button v-if="canMoveStopDown(stop.stopNum)" class="rp-stop-move-btn"
                            @click.stop="moveStopDown(stop.stopNum)"
                            :title="__('Move this stop down one position')">&#x25bc;</button>
                  </span>
                  <span class="rp-stop-num rp-stop-num-out">{{ stop.stopNum }}</span>
                  <div class="rp-stop-name" :title="stop.card.site_location || 'Unknown'">{{ stop.card.site_location || 'Unknown' }}</div>
                  <!-- Which way THIS card's own riders travel. A merged block reads MIXED,
                       so the answer comes from the direction the merge recorded, and the
                       drawer is where an operator checks who is going which way. -->
                  <span :class="['rp-card-dir', cardOwnDirection(stop.item) === 'RETURN' ? 'rp-dir-ret' : 'rp-dir-out']">
                    {{ dirName(cardOwnDirection(stop.item)) }}
                  </span>
                </div>
                <div v-if="stop.card.needs_replan" class="rp-replan-note rp-replan-note-stop">
                  <span class="rp-dir-badge rp-badge-replan">{{ __('RE-PLAN') }}</span>
                  {{ stop.card.replan_reason }}
                </div>
                <!-- AC2: everything below the header is the DETAIL. Compact view drops
                     it, leaving [handle] [arrows] [seq] [stop] [direction] on one line so
                     a long run fits on screen and can be reordered without scrolling. -->
                <template v-if="stopViewMode === 'detailed'">
                <div class="rp-detail-row" style="padding:4px 0 3px 30px">
                  <div class="rp-detail-row-icon"><span class="rp-icon">schedule</span></div>
                  <div class="rp-detail-row-content">
                    <div class="rp-detail-row-label">Shift</div>
                    <div class="rp-detail-row-value">{{ stop.card.shift_name || '—' }}</div>
                  </div>
                </div>
                <!-- The shift these riders are due on, which is what the whole forward
                     cascade has to land them before. -->
                <div class="rp-detail-row" style="padding:4px 0 3px 30px" v-if="stop.card.shift_start">
                  <div class="rp-detail-row-icon"><span class="rp-icon">login</span></div>
                  <div class="rp-detail-row-content">
                    <div class="rp-detail-row-label">Shift Start &rarr; End</div>
                    <div class="rp-detail-row-value">
                      {{ fmtISO(stop.card.shift_start) }} &rarr; {{ fmtISO(stop.card.shift_end) }}
                    </div>
                  </div>
                </div>
                <div class="rp-detail-row" style="padding:4px 0 3px 30px">
                  <div class="rp-detail-row-icon"><span class="rp-icon">location_on</span></div>
                  <div class="rp-detail-row-content">
                    <div class="rp-detail-row-label">Stop Location</div>
                    <div class="rp-detail-row-value">{{ stop.card.stop_location || '—' }}</div>
                  </div>
                </div>
                <!-- Passenger breakdown for this camp stop (AC5): how many board here -->
                <div class="rp-detail-row" style="padding:4px 0 3px 30px">
                  <div class="rp-detail-row-icon"><span class="rp-icon">group</span></div>
                  <div class="rp-detail-row-content">
                    <div class="rp-detail-row-label">Boarding at this stop</div>
                    <div class="rp-detail-row-value">
                      {{ (stop.card.employees || []).length - relieverCount(stop.card.employees) }} regular
                      <span v-if="relieverCount(stop.card.employees) > 0">
                        · {{ relieverCount(stop.card.employees) }} reliever
                      </span>
                      <span class="rp-detail-row-label" style="display:inline">({{ (stop.card.employees || []).length }} total)</span>
                    </div>
                  </div>
                </div>
                <!-- The forward cascade, per leg: when the vehicle leaves
                     for this stop and when it is due there. -->
                <div class="rp-detail-row" style="padding:4px 0 3px 30px">
                  <div class="rp-detail-row-icon"><span class="rp-icon">departure_board</span></div>
                  <div class="rp-detail-row-content">
                    <div class="rp-detail-row-label">
                      {{ __('Leaves Here') }} &rarr; {{ __('Reaches') }} {{ nextStopName(stop) }}
                    </div>
                    <div class="rp-detail-row-value">
                      {{ fmtTime(stop.item.start) }} &rarr; {{ fmtTime(stop.item.end) }}
                      <span v-if="stopDayOffset(stop)" class="rp-detail-row-label" style="display:inline">
                        (+{{ stopDayOffset(stop) }} Day)
                      </span>
                    </div>
                  </div>
                </div>
                <!-- QOA: shown on the camp leg where there is one, since that is the
                     leg the driver reports for; kept here for a run saved without one. -->
                <div class="rp-detail-row" style="padding:4px 0 3px 30px"
                     v-if="stopQoaTime(stop) && !campLegPlaces().length">
                  <div class="rp-detail-row-icon"><span class="rp-icon">alarm</span></div>
                  <div class="rp-detail-row-content">
                    <div class="rp-detail-row-label">Driver QOA Report Time</div>
                    <div class="rp-detail-row-value">{{ stopQoaTime(stop) }}</div>
                  </div>
                </div>
                <div class="rp-detail-row" style="padding:4px 0 3px 30px">
                  <div class="rp-detail-row-icon"><span class="rp-icon">timer</span></div>
                  <div class="rp-detail-row-content">
                    <div class="rp-detail-row-label">Transit &amp; Buffer</div>
                    <div class="rp-detail-row-value">
                      {{ stop.item.transitMinutes || 0 }} min transit
                      &middot; {{ stop.item.bufferMinutes || 0 }} min buffer
                    </div>
                  </div>
                </div>
                <div style="display:flex;gap:6px;margin:6px 0 0 30px">
                  <div class="rp-time-pill rp-time-pill-start">
                    {{ fmtISO(new Date(stop.item.start).toISOString()) }}
                  </div>
                  <span class="rp-detail-time-arrow"><span class="rp-icon" style="font-size:12px">arrow_forward</span></span>
                  <div class="rp-time-pill rp-time-pill-end">
                    {{ fmtISO(new Date(stop.item.end).toISOString()) }}
                  </div>
                </div>

                <!-- Passenger manifest for this camp stop (AC6): regular vs reliever -->
                <div class="rp-detail-emp-list" style="margin:8px 0 0 30px" v-if="stop.card.employees && stop.card.employees.length">
                  <span v-for="(e, ei) in stop.card.employees" :key="stop.stopNum + '_' + ei"
                        class="rp-emp-chip rp-emp-chip-call"
                        :class="{ 'rp-emp-chip-reliever': empIsReliever(e) }"
                        @click.stop="handleEmployeeCall(e)"
                        :title="empMobile(e) ? 'Call ' + empMobile(e) : 'No mobile number'">
                    <span class="rp-emp-tag" :class="empIsReliever(e) ? 'rp-emp-tag-reliever' : 'rp-emp-tag-regular'" :title="empRelieverTitle(e)">{{ empIsReliever(e) ? 'Reliever' : 'Regular' }}</span>
                    {{ empName(e) }}
                    <span v-if="empIsReliever(e)" class="rp-emp-covering">{{ empCoveringLine(e) }}</span>
                    <span class="rp-icon rp-call-icon" :class="empMobile(e) ? '' : 'rp-call-disabled'">call</span>
                  </span>
                </div>
                </template>
              </div>

            </template>

            <!-- The drive back to the accommodation: the last thing the bus does, and
                 the only leg of the run no card is filed against. -->
            <div class="rp-detail-card" v-if="rideHomeMinutes() > 0">
              <div style="display:flex;align-items:center;gap:8px">
                <span class="rp-icon" style="font-size:18px;color:#4338ca">home</span>
                <div style="font-size:13px;font-weight:700;color:#111">
                  {{ __('Return to Camp') }}
                </div>
              </div>
              <div class="rp-detail-row" style="padding:6px 0 0 30px">
                <div class="rp-detail-row-icon"><span class="rp-icon">place</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">{{ __('Stop Location') }}</div>
                  <div class="rp-detail-row-value">{{ selectedTripLegs.home.place || '\u2014' }}</div>
                </div>
              </div>
              <div class="rp-detail-row" style="padding:4px 0 0 30px">
                <div class="rp-detail-row-icon"><span class="rp-icon">schedule</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">{{ __('Departure') }} &rarr; {{ __('Arrival') }}</div>
                  <div class="rp-detail-row-value">
                    {{ fmtISO(lastStopEndsAt()) }} &rarr; {{ fmtISO(tripEndsAt()) }}
                  </div>
                </div>
              </div>
              <div class="rp-detail-row" style="padding:4px 0 0 30px">
                <div class="rp-detail-row-icon"><span class="rp-icon">timer</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">{{ __('Transit & Buffer') }}</div>
                  <div class="rp-detail-row-value">
                    {{ selectedTripLegs.home.transit_minutes || 0 }} min transit
                    &middot; {{ selectedTripLegs.home.buffer_minutes || 0 }} min buffer
                  </div>
                </div>
              </div>
            </div>

            <!-- Trip-wide passenger total (regular vs reliever across all stops) -->
            <div class="rp-detail-card">
              <div class="rp-detail-row-label" style="padding:0 0 6px 0"><span class="rp-icon" style="font-size:16px">group</span> Trip Total</div>
              <div class="rp-detail-row-value">
                {{ selectedTripStops.reduce((sum, s) => sum + ((s.card.employees || []).length - relieverCount(s.card.employees)), 0) }} regular
                · {{ selectedTripStops.reduce((sum, s) => sum + relieverCount(s.card.employees), 0) }} reliever
                <span class="rp-detail-row-label" style="display:inline">({{ selectedTripStops.reduce((sum, s) => sum + (s.card.employees || []).length, 0) }} passengers)</span>
              </div>
            </div>
          </template>

          <!-- ═══ SINGLE ITEM VIEW (non-trip) ═══ -->
          <template v-else>

            <!-- Type badge -->
            <div v-if="selectedCard.type === 'OLM'" class="rp-detail-card" style="background:#f3e8fd;border-color:#e0cffc;padding:8px 12px">
              <div style="display:flex;align-items:center;gap:6px">
                <span class="rp-icon" style="font-size:14px">location_on</span>
                <div>
                  <div class="rp-detail-row-label" style="color:#7c3aed;margin:0">Shared Bus Stop</div>
                  <div class="rp-detail-row-value">{{ selectedCard.stop_location }}</div>
                </div>
              </div>
            </div>

            <!-- OLM: Per-site route breakdown -->
            <template v-if="selectedCard.type === 'OLM' && selectedCard.sites && selectedCard.sites.length">
              <div class="rp-detail-card" v-for="(s, si) in selectedCard.sites" :key="si"
                   style="border-left:3px solid #7c3aed">
                <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px">
                  <span class="rp-stop-num rp-stop-num-olm">{{ si + 1 }}</span>
                  <div class="rp-detail-row-value" style="font-weight:600">{{ s.site }}</div>
                </div>
                <div style="font-size:11px;color:#888;margin-left:30px" v-for="sh in s.shifts" :key="sh">
                  <span class="rp-icon" style="font-size:14px">schedule</span> {{ sh }}
                </div>
              </div>
            </template>

            <!-- OLM accommodation -->
            <div v-if="selectedCard.type === 'OLM'" class="rp-detail-card">
              <div class="rp-detail-row" style="border:none;padding:4px 0">
                <div class="rp-detail-row-icon"><span class="rp-icon">home</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">Accommodation</div>
                  <div class="rp-detail-row-value">{{ selectedCard.accommodation }}</div>
                </div>
              </div>
            </div>

            <!-- DIRECT / OSM: Simple info card -->
            <div v-if="selectedCard.type !== 'OLM'" class="rp-detail-card">
              <div class="rp-detail-row">
                <div class="rp-detail-row-icon"><span class="rp-icon">business</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">Site</div>
                  <div class="rp-detail-row-value">{{ selectedCard.site_location }}</div>
                </div>
              </div>
              <div class="rp-detail-row">
                <div class="rp-detail-row-icon"><span class="rp-icon">schedule</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">Shift</div>
                  <div class="rp-detail-row-value">{{ selectedCard.shift_name }}</div>
                </div>
              </div>
              <div class="rp-detail-row">
                <div class="rp-detail-row-icon"><span class="rp-icon">location_on</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">Stop Location</div>
                  <div class="rp-detail-row-value">{{ selectedCard.stop_location }}</div>
                </div>
              </div>
              <div class="rp-detail-row">
                <div class="rp-detail-row-icon"><span class="rp-icon">home</span></div>
                <div class="rp-detail-row-content">
                  <div class="rp-detail-row-label">Accommodation</div>
                  <div class="rp-detail-row-value">{{ selectedCard.accommodation }}</div>
                </div>
              </div>
            </div>

            <!-- Time card -->
            <div class="rp-detail-card">
              <div class="rp-detail-row-label" style="padding:0 0 6px 0">Time on Lane</div>
              <div class="rp-detail-time-display">
                {{ fmtISO(new Date(selectedItem.start).toISOString()) }}
                <span class="rp-detail-time-arrow"><span class="rp-icon" style="font-size:14px">arrow_forward</span></span>
                {{ fmtISO(new Date(selectedItem.end).toISOString()) }}
                <span class="rp-detail-time-dur">({{ durMin(selectedItem) }} min)</span>
              </div>

              <div class="rp-detail-shift-pills">
                <div class="rp-detail-pill rp-detail-pill-start">
                  <div class="rp-detail-pill-label">Start</div>
                  <div class="rp-detail-pill-value">{{ fmtISO(selectedCard.shift_start) }}</div>
                </div>
                <div class="rp-detail-pill rp-detail-pill-end">
                  <div class="rp-detail-pill-label">End</div>
                  <div class="rp-detail-pill-value">{{ fmtISO(selectedCard.shift_end) }}</div>
                </div>
              </div>
            </div>

            <!-- Employees (regular vs reliever) -->
            <div class="rp-detail-card">
              <div class="rp-detail-row-label" style="padding:0 0 4px 0"><span class="rp-icon" style="font-size:16px">group</span> Employees ({{ selectedCard.headcount }})</div>
              <div class="rp-detail-row-value" style="padding:0 0 8px 0">
                {{ (selectedCard.employees || []).length - relieverCount(selectedCard.employees) }} regular
                <span v-if="relieverCount(selectedCard.employees) > 0">· {{ relieverCount(selectedCard.employees) }} reliever</span>
              </div>
              <div class="rp-detail-emp-list">
                <span v-for="(e, ei) in selectedCard.employees" :key="'emp_' + ei"
                      class="rp-emp-chip rp-emp-chip-call"
                      :class="{ 'rp-emp-chip-reliever': empIsReliever(e) }"
                      @click.stop="handleEmployeeCall(e)"
                      :title="empMobile(e) ? 'Call ' + empMobile(e) : 'No mobile number'">
                  <span class="rp-emp-tag" :class="empIsReliever(e) ? 'rp-emp-tag-reliever' : 'rp-emp-tag-regular'" :title="empRelieverTitle(e)">{{ empIsReliever(e) ? 'Reliever' : 'Regular' }}</span>
                  {{ empName(e) }}
                  <span v-if="empIsReliever(e)" class="rp-emp-covering">{{ empCoveringLine(e) }}</span>
                  <span class="rp-icon rp-call-icon" :class="empMobile(e) ? '' : 'rp-call-disabled'">call</span>
                </span>
              </div>
            </div>

          </template>

        </div>

        <div id="rp-detail-footer">
          <button v-if="!selectedItem.tripId" class="rp-detail-btn rp-detail-btn-primary" @click="mergeSelectedBlock" style="background-color: var(--rp-color-trip-chain); border-color: var(--rp-color-trip-chain);">
            <span class="rp-icon">merge_type</span> Merge into Trip
          </button>
          <button v-if="selectedItem.tripId" class="rp-detail-btn rp-detail-btn-primary" @click="editSelectedTrip">
            <span class="rp-icon">edit</span> Edit Trip Timings
          </button>
          <button class="rp-detail-btn rp-detail-btn-primary" @click="reassignSelectedBlock">
            <span class="rp-icon">directions_bus</span> Reassign Vehicle
          </button>
          <button class="rp-detail-btn rp-detail-btn-danger" @click="removeSelectedFromLane">
            <span class="rp-icon">close</span> {{ removeButtonLabel() }}
          </button>
          <!-- Only once something is ticked: an always-on button that removes nothing
               is a button that has to be explained (AC1). -->
          <button v-if="checkedStopIds.length > 0"
                  class="rp-detail-btn rp-detail-btn-danger" @click="removeCheckedStops">
            <span class="rp-icon">checklist</span>
            {{ __('Remove {0} Selected Stop(s)', [checkedStopIds.length]) }}
          </button>
          <button v-if="selectedTripStops.length > 1"
                  class="rp-detail-btn rp-detail-btn-danger" @click="removeEntireTrip">
            <span class="rp-icon">delete_sweep</span> {{ __('Remove Entire Trip') }}
          </button>
        </div>
      </template>
    </div>

  </div><!-- /rp-body -->

  <!-- Employee Traceability Matrix: a full-width slide-over inside the shell, so
       rp-dark applies. Read-only; the canvas underneath keeps its unsaved cards. -->
  <div v-if="matrixOpen" class="rp-matrix-drawer" role="dialog" aria-modal="true"
       :aria-label="__('Employee Traceability Matrix')">
    <div class="rp-matrix-head">
      <div class="rp-matrix-title">{{ __('Employee Traceability Matrix') }}</div>
      <span class="rp-matrix-count" :title="__('Rows shown / total rows')">{{ matrixBadge }}</span>
      <span class="rp-matrix-count" :title="__('Stale + Missing')">{{ __('Data Gaps') }}: {{ matrixDataGaps }}</span>
      <span class="rp-matrix-count" :title="__('Assigned + Pool + Missing')">{{ __('Eligible Riders') }}: {{ matrixEligible }}</span>
      <span class="rp-matrix-synced" :title="matrixSyncedAt">{{ matrixSyncedLabel }}</span>
      <button v-if="matrixStaleRows.length" class="rp-btn rp-btn-default" :disabled="matrixLoading" @click="matrixClearStale">
        <span class="rp-icon">cleaning_services</span> {{ __('Clear All Stale Blocks') }}
      </button>
      <button class="rp-btn rp-btn-default" :disabled="matrixLoading" @click="loadMatrix">
        <span class="rp-icon">sync</span> {{ __('Refresh') }}
      </button>
      <button class="rp-btn rp-btn-icon-only" @click="closeMatrix" :title="__('Close')">
        <span class="rp-icon">close</span>
      </button>
    </div>

    <div class="rp-matrix-filters">
      <label class="rp-matrix-field">
        <span>{{ __('Date') }}</span>
        <input type="date" class="form-control input-sm" v-model="matrixFilters.date" @change="loadMatrix" />
      </label>
      <label class="rp-matrix-field">
        <span>{{ __('Operations Shift') }}</span>
        <input type="search" class="form-control input-sm" list="rp-matrix-shift-options"
               v-model="matrixFilters.shift" :placeholder="__('All')" />
        <datalist id="rp-matrix-shift-options">
          <option v-for="o in matrixShiftOptions" :key="o" :value="o"></option>
        </datalist>
      </label>
      <label class="rp-matrix-field">
        <span>{{ __('Accommodation') }}</span>
        <select class="form-control input-sm" v-model="matrixFilters.accommodation">
          <option value="">{{ __('All') }}</option>
          <option v-for="o in matrixAccommodationOptions" :key="o" :value="o">{{ o === 'Live-Out' ? __('Live-Out') : o }}</option>
        </select>
      </label>
      <label class="rp-matrix-field">
        <span>{{ __('Project') }}</span>
        <select class="form-control input-sm" v-model="matrixFilters.project">
          <option value="">{{ __('All') }}</option>
          <option v-for="o in matrixProjectOptions" :key="o" :value="o">{{ o }}</option>
        </select>
      </label>
      <label class="rp-matrix-field rp-matrix-search">
        <span>{{ __('Search') }}</span>
        <input type="text" class="form-control input-sm" v-model="matrixFilters.q"
               :placeholder="__('Employee name, ID, role or reliever...')" />
      </label>
      <label class="rp-matrix-toggle">
        <input type="checkbox" v-model="matrixFilters.issuesOnly" />
        <span>{{ __('Show Issues & Data Gaps Only') }}</span>
      </label>
    </div>

    <div class="rp-matrix-body">
      <div v-if="matrixLoading" class="rp-matrix-empty">{{ __('Loading...') }}</div>
      <div v-else-if="!matrixFiltered.length" class="rp-matrix-empty">{{ __('No employees match the current filters') }}</div>
      <table v-else class="rp-matrix-table">
        <thead>
          <tr>
            <th>{{ __('Employee Details') }}</th>
            <th>{{ __('HR Master Shift') }}</th>
            <th>{{ __("Today's Rostered Shift") }}</th>
            <th>{{ __('Accommodation Check-in') }}</th>
            <th>{{ __('Dispatch Status') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in matrixFiltered" :key="row.id">
            <td>
              <div class="rp-matrix-name">{{ row.name }}
                <span v-if="row.is_reliever" class="rp-matrix-tag">{{ __('Reliever') }}</span>
              </div>
              <div class="rp-matrix-sub">{{ row.id }}<template v-if="row.designation"> · {{ row.designation }}</template></div>
            </td>
            <td>{{ row.master_shift || '—' }}</td>
            <td>
              <div>{{ row.roster_shift || '—' }}</div>
              <div class="rp-matrix-sub">{{ matrixRosterTimes(row) }}</div>
            </td>
            <td>{{ matrixAccommodationText(row) }}</td>
            <td>
              <span :class="['rp-matrix-status', matrixStatusClass(row.status)]">{{ matrixStatusText(row) }}</span>
              <div v-if="row.subtext" class="rp-matrix-sub">{{ row.subtext }}</div>
              <template v-if="row.legs && row.legs.length > 1">
                <div v-for="leg in row.legs" :key="leg.card" class="rp-matrix-sub">
                  {{ matrixLegDirection(leg) }}: {{ leg.vehicle ? leg.vehicle + (leg.trip ? ' · ' + __('Trip') + ' ' + leg.trip : '') : __('Unassigned Pool') }} · {{ leg.card }}
                </div>
              </template>
              <div v-if="matrixCanAdd(row)" class="rp-matrix-actions">
                <button class="rp-btn rp-btn-default rp-matrix-act" @click="matrixAddToCard(row)">+ {{ __('Add to Card') }}</button>
                <button class="rp-btn rp-btn-default rp-matrix-act" @click="matrixCreateCard(row)">{{ __('Create New Shipment Card') }}</button>
              </div>
              <div v-if="row.status === 'Stale'" class="rp-matrix-actions">
                <span :title="matrixDepartedTitle(row)">
                  <button class="rp-btn rp-btn-default rp-matrix-act" :disabled="matrixDeparted(row)"
                          @click="matrixRemoveFromCard(row)">{{ __('Remove from Card') }}</button>
                </span>
                <span :title="matrixDepartedTitle(row)">
                  <button class="rp-btn rp-btn-default rp-matrix-act" :disabled="matrixDeparted(row)"
                          @click="matrixManageCard(row)">{{ __('Manage Card') }}</button>
                </span>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div><!-- /rp-matrix-drawer -->
</div><!-- /rp-shell -->
    `;
    document.body.appendChild(s);
}

// ── Styles ────────────────────────────────────────────────────────────────────

function injectRPLoadingStyles() {
    if (document.getElementById('rp-loading-styles')) return;
    const s = document.createElement('style');
    s.id = 'rp-loading-styles';
    s.textContent = `
        #rp-loading {
            display: flex; flex-direction: column; align-items: center;
            justify-content: center; height: 100vh;
            background: #f5f5f5; font-family: 'Google Sans', Roboto, sans-serif; gap: 16px;
        }
        #rp-loading-spinner {
            width: 40px; height: 40px;
            border: 3px solid #e0e0e0; border-top-color: #5e5c5b;
            border-radius: 50%; animation: rp-spin 0.8s linear infinite;
        }
        @keyframes rp-spin { to { transform: rotate(360deg); } }
        #rp-loading-text { font-size: 16px; font-weight: 500; color: #1a1a1a; }
        #rp-loading-sub  { font-size: 13px; color: #888; }
    `;
    document.head.appendChild(s);
}

function injectRPStyles() {
    if (document.getElementById('rp-styles')) return;
    const s = document.createElement('style');
    s.id = 'rp-styles';
    s.textContent = `
        /* ── M3 Design Tokens ── */
        #rp-shell {
            /* M3 Color Tokens (orange 24° primary) */
            --md-sys-color-primary: #9a4500;
            --md-sys-color-on-primary: #ffffff;
            --md-sys-color-primary-container: #ffdbca;
            --md-sys-color-on-primary-container: #341100;
            --md-sys-color-secondary: #765749;
            --md-sys-color-on-secondary: #ffffff;
            --md-sys-color-secondary-container: #ffdbca;
            --md-sys-color-tertiary: #636032;
            --md-sys-color-error: #ba1a1a;
            --md-sys-color-on-error: #ffffff;
            --md-sys-color-error-container: #ffdad6;
            --md-sys-color-surface: #ffffff;
            --md-sys-color-on-surface: #1f1f1f;
            --md-sys-color-on-surface-variant: #525252;
            --md-sys-color-outline: #737373;
            --md-sys-color-outline-variant: #e2e2e2;
            --md-sys-color-surface-container: #f4f4f5;
            --md-sys-color-surface-container-low: #fafafa;
            --md-sys-color-surface-container-high: #f0f0f0;
            --md-sys-color-surface-bright: #ffffff;
            --md-sys-color-inverse-surface: #303030;
            --md-sys-color-inverse-on-surface: #f5f5f5;

            /* Semantic role colors */
            --rp-color-outbound: #1565c0;
            --rp-color-outbound-container: #dbeafe;
            --rp-color-return: #e65100;
            --rp-color-return-container: #ffedd5;
            --rp-color-mixed: #819171;
            --rp-color-mixed-container: #e4eae4;
            --rp-color-conflict: #c62828;
            --rp-color-conflict-container: #fee2e2;
            --rp-color-trip-chain: #7c3aed;
            --rp-color-trip-container: #f3e8fd;
            --rp-color-success: #2e7d32;
            --rp-color-success-container: #e8f5e9;
            --rp-color-warning: #e65100;
            --rp-color-warning-container: #fff3e0;
            --rp-color-accent: #f97316;

            /* M3 Elevation */
            --md-sys-elevation-1: 0 1px 2px rgba(0,0,0,0.3), 0 1px 3px 1px rgba(0,0,0,0.15);
            --md-sys-elevation-2: 0 1px 2px rgba(0,0,0,0.3), 0 2px 6px 2px rgba(0,0,0,0.15);
            --md-sys-elevation-3: 0 4px 8px 3px rgba(0,0,0,0.15), 0 1px 3px rgba(0,0,0,0.3);

            /* M3 Motion */
            --md-sys-motion-easing-standard: cubic-bezier(0.2, 0, 0, 1);
            --md-sys-motion-duration-short: 150ms;
            --md-sys-motion-duration-medium: 200ms;
            --md-sys-motion-duration-long: 250ms;

            /* Shell layout */
            display: flex; flex-direction: column; height: 100vh;
            background: var(--md-sys-color-surface-container);
            font-family: 'Google Sans', Roboto, sans-serif;
            overflow: hidden;
        }

        /* ── Material Symbols icon helper ── */
        .rp-icon {
            font-family: 'Material Symbols Outlined';
            font-size: 18px;
            font-weight: normal;
            font-style: normal;
            line-height: 1;
            letter-spacing: normal;
            text-transform: none;
            display: inline-block;
            white-space: nowrap;
            word-wrap: normal;
            direction: ltr;
            vertical-align: middle;
            -webkit-font-smoothing: antialiased;
        }
        .rp-meta-icon .rp-icon { font-size: 16px; }
        .rp-detail-row-icon .rp-icon { font-size: 20px; }

        /* ── Header ── */
        #rp-header {
            display: flex; align-items: center; justify-content: space-between;
            padding: 12px 24px; background: var(--md-sys-color-surface-bright);
            border-bottom: 1px solid var(--md-sys-color-outline-variant);
            box-shadow: var(--md-sys-elevation-1); flex-shrink: 0;
        }
        #rp-header-right { display: flex; align-items: center; gap: 8px; }
        #rp-title { font-size: 22px; font-weight: 500; color: var(--md-sys-color-on-surface); }
        #rp-date  { font-size: 12px; color: var(--md-sys-color-on-surface-variant); margin-top: 2px; }

        /* ── Buttons (Frappe-aligned) ── */
        .rp-btn {
            display: inline-flex; align-items: center; gap: 4px;
            padding: 5px 10px; border-radius: 6px;
            border: 1px solid transparent;
            font-size: 12px; font-weight: 500; line-height: 1.5;
            cursor: pointer; white-space: nowrap;
            user-select: none; vertical-align: middle;
            transition: background 0.15s ease, box-shadow 0.15s ease, border-color 0.15s ease;
        }
        .rp-btn:focus-visible { outline: 2px solid var(--rp-color-accent); outline-offset: 2px; }
        .rp-btn:active:not(:disabled) { box-shadow: inset 0 3px 5px rgba(0,0,0,.125); }
        .rp-btn[disabled] { pointer-events: none; cursor: not-allowed; opacity: 0.65; }

        /* Primary — Frappe blue */
        .rp-btn-primary {
            background-color: var(--primary, #5e64ff); color: #fff;
            border-color: var(--primary, #444bff);
        }
        .rp-btn-primary:hover:not(:disabled) {
            background-color: #2b33ff; border-color: #0711ff;
        }
        .rp-btn-primary:disabled { background-color: var(--primary, #5e64ff); border-color: var(--primary, #444bff); }

        /* Default — Frappe gray */
        .rp-btn-default {
            background-color: #f0f4f7; color: inherit;
            border-color: transparent;
        }
        .rp-btn-default:hover:not(:disabled) { background-color: #cfdce5; }

        /* Success — green status actions */
        .rp-btn-success {
            background-color: #98d85b; color: #fff;
            border-color: #8bd346;
        }
        .rp-btn-success:hover:not(:disabled) { background-color: #7ece32; border-color: #6db22a; }

        /* Warning — orange status actions */
        .rp-btn-warning {
            background-color: #ffa00a; color: #fff;
            border-color: #f09300;
        }
        .rp-btn-warning:hover:not(:disabled) { background-color: #d68300; border-color: #b26d00; }

        /* Danger — red */
        .rp-btn-danger {
            background-color: #ff5858; color: #fff;
            border-color: #ff3f3f; width: 100%;
        }
        .rp-btn-danger:hover:not(:disabled) { background-color: #ff2525; border-color: #ff0101; }

        /* Manifest — secondary default */
        .rp-btn-manifest { margin-left: 6px; background-color: #f0f4f7; color: inherit; border-color: transparent; }
        .rp-btn-manifest:hover:not(:disabled) { background-color: #cfdce5; }

        /* Helper classes for stop number badges */
        .rp-stop-num {
            font-size: 12px; font-weight: 700; border-radius: 50%;
            width: 22px; height: 22px; display: flex; align-items: center;
            justify-content: center; flex-shrink: 0;
        }
        .rp-stop-num-out { background: var(--rp-color-outbound-container); color: var(--rp-color-outbound); }
        .rp-stop-num-olm { background: var(--rp-color-trip-container); color: var(--rp-color-trip-chain); }

        /* Drag-to-reorder affordances */
        .rp-stop-drag-handle {
            cursor: grab; opacity: 0.35; font-size: 18px;
            transition: opacity 0.15s; flex-shrink: 0;
            color: var(--md-sys-color-on-surface-variant);
        }
        .rp-stop-draggable:hover .rp-stop-drag-handle { opacity: 0.7; }
        /* ── Stop reordering + view mode ────────────────────────── */
        .rp-stop-move { display: inline-flex; flex-direction: column; gap: 1px; flex-shrink: 0; }
        .rp-stop-move-btn {
            border: 1px solid var(--md-sys-color-outline-variant); background: transparent;
            border-radius: 4px; cursor: pointer; line-height: 1;
            font-size: 8px; padding: 1px 3px;
            color: var(--md-sys-color-on-surface-variant);
        }
        .rp-stop-move-btn:hover {
            border-color: var(--rp-color-accent); color: var(--rp-color-accent);
        }
        .rp-view-toggle { display: inline-flex; gap: 2px; margin-left: auto; margin-right: 8px; }
        .rp-view-btn {
            border: 1px solid var(--md-sys-color-outline-variant); background: transparent;
            border-radius: 6px; cursor: pointer; font-size: 11px; padding: 3px 8px;
            color: var(--md-sys-color-on-surface-variant);
        }
        .rp-view-btn-on {
            background: var(--rp-color-accent); border-color: var(--rp-color-accent);
            color: #fff;
        }
        /* Compact rows lose their vertical padding too, or collapsing the content still
           leaves the run as tall as it was (AC2 wants 6-8 stops on screen at once). */
        .rp-stop-compact-row { padding-top: 6px !important; padding-bottom: 6px !important; }
        .rp-stop-compact-row > div:first-child { margin-bottom: 0 !important; }
        /* The multi-stop removal tick. Sized to the stop number beside it
           so the row keeps its rhythm, and never shrinks when the header wraps. */
        .rp-stop-check {
            width: 15px; height: 15px; flex-shrink: 0; cursor: pointer;
            accent-color: var(--rp-color-trip-chain);
        }
        .rp-stop-draggable:active .rp-stop-drag-handle { cursor: grabbing; }
        .rp-stop-drag-over {
            border-top: 2.5px solid var(--rp-color-trip-chain) !important;
            padding-top: 10px;
            transition: border-top 0.12s, padding-top 0.12s;
        }

        /* Helper: time pill badges */
        .rp-time-pill {
            font-size: 11px; padding: 2px 8px; border-radius: 4px; font-weight: 600;
        }
        .rp-time-pill-start { background: var(--rp-color-success-container); color: var(--rp-color-success); }
        .rp-time-pill-end   { background: var(--rp-color-warning-container); color: var(--rp-color-warning); }

        /* ── Body ── */
        #rp-body { display: flex; flex: 1; overflow: hidden; }

        /* ── Pool Panel ── */
        #rp-pool-panel {
            width: 300px; min-width: 300px; background: var(--md-sys-color-surface-bright);
            border-right: 1px solid var(--md-sys-color-outline-variant);
            display: flex; flex-direction: column; overflow: hidden;
        }
        /* WI-002309: the two progress counters in the header toolbar. */
        .rp-metrics { display: flex; gap: 8px; margin-right: 12px; }
        .rp-metric {
          display: flex; flex-direction: column; align-items: flex-start;
          padding: 4px 10px; border-radius: 6px; line-height: 1.2;
          border: 1px solid var(--border-color, #d1d5db);
          background: var(--fg-color, #fff);
        }
        .rp-metric-label { font-size: 10px; text-transform: uppercase; letter-spacing: .04em; color: var(--text-muted, #6b7280); white-space: nowrap; }
        .rp-metric-value { font-size: 16px; font-weight: 600; color: var(--text-color, #111827); }
        .rp-metric-done { border-color: var(--green, #16a34a); }
        .rp-metric-done .rp-metric-value { color: var(--green, #16a34a); }

        /* Employee Traceability Matrix: read-only full-width slide-over. */
        .rp-matrix-drawer {
          position: fixed; top: 0; right: 0; bottom: 0; left: 0; z-index: 1030;
          display: flex; flex-direction: column;
          background: var(--md-sys-color-surface, #fff); color: var(--md-sys-color-on-surface, #111827);
          animation: rp-matrix-in .2s ease-out;
        }
        @keyframes rp-matrix-in { from { transform: translateX(100%); } to { transform: translateX(0); } }
        .rp-matrix-head {
          display: flex; align-items: center; gap: 12px; padding: 12px 16px;
          border-bottom: 1px solid var(--md-sys-color-outline-variant, #d1d5db);
        }
        .rp-matrix-title { font-size: 18px; font-weight: 600; margin-right: auto; }
        .rp-matrix-count {
          font-size: 12px; font-weight: 600; padding: 2px 10px; border-radius: 999px;
          border: 1px solid var(--md-sys-color-outline-variant, #d1d5db);
        }
        .rp-matrix-synced { font-size: 12px; color: var(--text-muted, #6b7280); }
        .rp-matrix-filters {
          display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; padding: 12px 16px;
          border-bottom: 1px solid var(--md-sys-color-outline-variant, #d1d5db);
        }
        .rp-matrix-field { display: flex; flex-direction: column; gap: 2px; margin: 0; font-size: 11px; font-weight: 500; }
        .rp-matrix-search { flex: 1; min-width: 220px; }
        .rp-matrix-toggle { display: flex; align-items: center; gap: 6px; margin: 0 0 6px; font-size: 12px; font-weight: 600; cursor: pointer; }
        .rp-matrix-body { flex: 1; overflow: auto; padding: 0 16px 16px; }
        .rp-matrix-empty { padding: 40px; text-align: center; color: var(--text-muted, #6b7280); }
        .rp-matrix-table { width: 100%; border-collapse: collapse; font-size: 13px; }
        .rp-matrix-table th {
          position: sticky; top: 0; text-align: left; padding: 8px; font-size: 11px; text-transform: uppercase;
          letter-spacing: .04em; background: var(--md-sys-color-surface, #fff); color: var(--text-muted, #6b7280);
          border-bottom: 1px solid var(--md-sys-color-outline-variant, #d1d5db);
        }
        .rp-matrix-table td { padding: 8px; vertical-align: top; border-bottom: 1px solid var(--md-sys-color-outline-variant, #e5e7eb); }
        .rp-matrix-name { font-weight: 600; }
        .rp-matrix-sub { font-size: 11px; color: var(--text-muted, #6b7280); margin-top: 2px; }
        .rp-matrix-tag {
          font-size: 10px; font-weight: 600; padding: 1px 6px; margin-left: 4px; border-radius: 4px;
          background: rgba(100, 116, 139, 0.15);
        }
        .rp-matrix-status {
          display: inline-block; font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 4px;
          border: 1px solid transparent;
        }
        .rp-matrix-st-assigned { background: rgba(22, 163, 74, 0.15); color: #15803d; border-color: rgba(22, 163, 74, 0.4); }
        .rp-matrix-st-pool { background: rgba(217, 119, 6, 0.15); color: #b45309; border-color: rgba(217, 119, 6, 0.4); }
        .rp-matrix-st-missing { background: transparent; color: #dc2626; border-color: #dc2626; }
        .rp-matrix-st-exempt { background: rgba(100, 116, 139, 0.15); color: #475569; border-color: rgba(100, 116, 139, 0.4); }
        .rp-matrix-st-stale { background: #dc2626; color: #fff; border-color: #dc2626; }
        .rp-matrix-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
        .rp-matrix-act { font-size: 11px; padding: 2px 8px; }
        #rp-shell.rp-dark .rp-matrix-st-assigned { color: #86efac; }
        #rp-shell.rp-dark .rp-matrix-st-pool { color: #fcd34d; }
        #rp-shell.rp-dark .rp-matrix-st-missing { color: #fca5a5; border-color: #f87171; }
        #rp-shell.rp-dark .rp-matrix-st-exempt { color: #cbd5e1; }

        #rp-pool-header {
            display: flex; align-items: center; justify-content: space-between;
            padding: 12px 16px; border-bottom: 1px solid var(--md-sys-color-surface-container-high); flex-shrink: 0;
        }
        #rp-pool-title {
            font-size: 11px; font-weight: 700; text-transform: uppercase;
            letter-spacing: .10em; color: var(--md-sys-color-on-surface-variant);
        }
        #rp-pool-count { font-size: 11px; color: var(--md-sys-color-outline); }
        #rp-pool-search { padding: 8px 12px; border-bottom: 1px solid var(--md-sys-color-surface-container-high); flex-shrink: 0; }
        #rp-search-input {
            width: 100%; padding: 7px 12px;
            border: 1px solid var(--md-sys-color-outline-variant); border-radius: 8px;
            font-size: 14px; outline: none;
            transition: border-color var(--md-sys-motion-duration-medium) var(--md-sys-motion-easing-standard);
            box-sizing: border-box;
        }
        #rp-search-input:focus { border-color: var(--rp-color-accent); }
        #rp-shift-start-filter {
            width: 100%; padding: 7px 12px;
            border: 1px solid var(--md-sys-color-outline-variant); border-radius: 8px;
            font-size: 14px; outline: none; background: transparent;
            box-sizing: border-box; cursor: pointer;
        }
        #rp-shift-start-filter:focus { border-color: var(--rp-color-accent); }

        /* ── Five-filter toolbar ──────────────────────────────────
           Three rows, each a flex line whose fields share the width equally. The
           sidebar has a fixed width, so every field is min-width:0 - without it a
           long shift name forces the row wider than the panel and the whole
           toolbar grows a horizontal scrollbar (AC1). */
        .rp-filter-row { display: flex; gap: 6px; margin-top: 6px; }
        .rp-filter-row:first-child { margin-top: 0; }
        .rp-filter-field { position: relative; flex: 1 1 0; min-width: 0; }
        .rp-filter-input, .rp-filter-select {
            width: 100%; padding: 7px 12px;
            border: 1px solid var(--md-sys-color-outline-variant); border-radius: 8px;
            font-size: 13px; outline: none; background: transparent;
            box-sizing: border-box;
            /* Ellipsis rather than overflow: a shift name is longer than the half-row
               it gets, and the full text is in the title attribute. */
            text-overflow: ellipsis;
        }
        .rp-filter-select { flex: 1 1 0; min-width: 0; cursor: pointer; }
        /* width:auto: the shared 100% resolves against this auto-width label and overflows. */
        .rp-lane-groupby { flex: 0 0 auto; width: auto; }
        .rp-lane-groupby-wrap {
            display: flex; align-items: center; gap: 6px; flex: 0 0 auto; margin: 0 8px; white-space: nowrap;
            font-size: 12px; color: var(--md-sys-color-on-surface-variant);
        }
        .rp-filter-input:focus, .rp-filter-select:focus { border-color: var(--rp-color-accent); }
        /* Room for the clear button so typed text never runs underneath it. */
        .rp-filter-field .rp-filter-input,
        .rp-filter-field #rp-search-input { padding-right: 28px; }
        /* AC6: one click empties the field it sits in. */
        .rp-filter-clear {
            position: absolute; right: 6px; top: 50%; transform: translateY(-50%);
            border: 0; background: transparent; cursor: pointer; padding: 2px 4px;
            font-size: 12px; line-height: 1; border-radius: 4px;
            color: var(--md-sys-color-outline);
        }
        .rp-filter-clear:hover {
            color: var(--md-sys-color-on-surface);
            background: var(--md-sys-color-surface-container-high);
        }
        #rp-pool-groups { flex: 1; overflow-y: auto; padding: 4px 0; }
        .rp-pool-empty  { padding: 36px 16px; text-align: center; font-size: 14px; color: var(--md-sys-color-outline); }

        /* Pool groups */
        .rp-pool-group  { }
        .rp-group-header {
            display: flex; align-items: center; padding: 8px 14px;
            cursor: pointer; user-select: none;
            background: var(--md-sys-color-surface-container-low);
            border-top: 1px solid var(--md-sys-color-surface-container-high); border-bottom: 1px solid var(--md-sys-color-surface-container-high);
            transition: background var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard);
        }
        .rp-group-header:hover { background: var(--md-sys-color-surface-container-high); }
        .rp-group-label   { flex: 1; font-size: 12px; font-weight: 700; color: var(--md-sys-color-on-surface); }
        .rp-group-count   { font-size: 11px; color: var(--md-sys-color-outline); margin-right: 6px; }
        .rp-group-chevron { font-size: 11px; color: var(--md-sys-color-outline); }
        .rp-group-cards   {
            display: flex; flex-direction: column; gap: 8px; padding: 8px 10px;
        }

        /* Cards */
        /* WI-001732: distinct colour for Unassigned Outbound vs Return cards */
        .rp-card-out { border-left: 4px solid #1565c0; }
        .rp-card-ret { border-left: 4px solid #c62828; }
        .rp-card {
            background: var(--md-sys-color-surface-bright); border: 1px solid var(--md-sys-color-outline-variant); border-radius: 12px;
            padding: 11px 12px; cursor: grab;
            transition: box-shadow var(--md-sys-motion-duration-medium) var(--md-sys-motion-easing-standard),
                        transform var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard),
                        border-color var(--md-sys-motion-duration-medium) var(--md-sys-motion-easing-standard);
            box-shadow: var(--md-sys-elevation-1);
        }
        .rp-card:hover  {
            box-shadow: var(--md-sys-elevation-3);
            transform: translateY(-1px);
            border-color: var(--md-sys-color-outline);
        }
        .rp-card:active { cursor: grabbing; }
        .rp-card:focus-visible { outline: 2px solid var(--rp-color-accent); outline-offset: 2px; }
        .rp-card-selected {
            border-color: var(--rp-color-accent) !important;
            box-shadow: 0 0 0 2px rgba(249,115,22,.25), 0 4px 12px rgba(249,115,22,.15) !important;
            transform: scale(1.01);
        }
        .rp-card-header { display: flex; align-items: center; gap: 6px; margin-bottom: 4px; }
        .rp-card-site   { font-size: 14px; font-weight: 600; color: var(--md-sys-color-on-surface); flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .rp-card-type   { font-size: 11px; font-weight: 700; letter-spacing: .06em; padding: 2px 7px; border-radius: 4px; flex-shrink: 0; }
        .rp-tag-split   { background: #fef3c7; color: #92400e; }
        .rp-badge-replan { background: #fef3c7; color: #92400e; }
        .rp-replan-note { margin: 6px 0 8px; padding: 8px 10px; border-radius: 6px; background: #fffbeb;
                          border: 1px solid #fcd34d; color: #92400e; font-size: 12px; line-height: 1.4; }
        .rp-replan-note-stop { margin: 4px 0 4px 30px; }
        #rp-shell.rp-dark .rp-replan-note { background: rgba(217, 119, 6, 0.15); border-color: #b45309; color: #fcd34d; }
        .rp-card-split-row { display: flex; margin-bottom: 4px; }
        /* The stop name is the only part of the header that can grow, and every other
           item on the line carries flex-shrink:0. A flex item will not shrink below its
           own content without min-width:0, so a long name pushed the direction badge
           past the card edge instead of truncating. flex-basis stays auto so the badge
           still sits beside the name rather than at the far right. */
        .rp-stop-name   { font-size: 13px; font-weight: 700; color: #111; flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .rp-card-dir    { font-size: 10px; font-weight: 700; letter-spacing: .04em; padding: 2px 7px; border-radius: 4px; text-transform: uppercase; flex-shrink: 0; }
        .rp-dir-out     { background: #e3f2fd; color: #1565c0; }
        .rp-dir-ret     { background: #fce4ec; color: #c62828; }
        .rp-tag-osm     { background: var(--rp-color-outbound-container); color: var(--rp-color-outbound); }
        .rp-tag-olm     { background: var(--rp-color-trip-container); color: var(--rp-color-trip-chain); }
        .rp-card-shift  { font-size: 12px; color: var(--md-sys-color-on-surface-variant); margin-bottom: 7px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        .rp-card-meta   { display: flex; flex-direction: column; gap: 2px; margin-bottom: 8px; }
        .rp-card-meta-item { font-size: 12px; color: var(--md-sys-color-on-surface-variant); display: flex; align-items: center; gap: 5px; }
        .rp-meta-icon   { font-size: 14px; }
        .rp-card-windows{ display: flex; gap: 5px; margin-bottom: 8px; }
        .rp-window      { flex: 1; border-radius: 6px; padding: 4px 8px; }
        .rp-window-out  { background: var(--rp-color-success-container); }
        .rp-window-ret  { background: var(--rp-color-warning-container); }
        .rp-window-label{ display: block; font-size: 11px; font-weight: 700; letter-spacing: .08em; color: var(--md-sys-color-on-surface-variant); }
        .rp-window-time { display: block; font-size: 12px; font-weight: 600; color: var(--md-sys-color-on-surface); }
        .rp-card-employees { display: flex; flex-wrap: wrap; gap: 3px; }
        .rp-emp-chip    { font-size: 11px; background: var(--md-sys-color-surface-container); border: 1px solid var(--md-sys-color-outline-variant); border-radius: 4px; padding: 2px 6px; color: var(--md-sys-color-on-surface-variant); display: inline-flex; align-items: center; gap: 3px; }
        .rp-emp-more    { background: var(--md-sys-color-surface-container-high); color: var(--md-sys-color-outline); }
        .rp-emp-chip-call { cursor: pointer; transition: border-color 0.15s, background 0.15s; }
        .rp-emp-chip-call:hover { border-color: var(--rp-color-success); background: rgba(34,197,94,0.06); }
        .rp-call-icon { font-size: 13px !important; color: var(--rp-color-success); transition: color 0.15s; }
        .rp-emp-chip-call:hover .rp-call-icon { color: #16a34a; }
        .rp-call-disabled { color: var(--md-sys-color-outline) !important; opacity: 0.35; cursor: default; }

        /* ── Regular vs Reliever passenger labels (MA3-12 AC6) ── */
        .rp-emp-chip-reliever { border-color: #c084fc; background: rgba(124,58,237,0.06); }
        .rp-emp-chip-reliever:hover { border-color: var(--rp-color-trip-chain); background: rgba(124,58,237,0.12); }
        .rp-emp-tag { font-size: 9px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.4px; border-radius: 3px; padding: 1px 4px; line-height: 1.4; }
        .rp-emp-tag-regular  { background: var(--rp-color-outbound-container); color: var(--rp-color-outbound); }
        .rp-emp-tag-reliever { background: var(--rp-color-trip-container); color: var(--rp-color-trip-chain); }
        .rp-emp-covering { font-size: 10px; font-weight: 600; color: var(--rp-color-trip-chain); line-height: 1.4; }

        /* ── Timeline Panel ── */
        #rp-timeline-panel {
            flex: 1; display: flex; flex-direction: column;
            overflow: hidden; min-width: 0;
        }
        #rp-timeline-toolbar {
            display: flex; align-items: center; justify-content: space-between;
            padding: 8px 14px; background: var(--md-sys-color-surface-bright);
            border-bottom: 1px solid var(--md-sys-color-outline-variant); flex-shrink: 0; gap: 12px;
        }
        #rp-timeline-zoom { display: flex; gap: 4px; }
        .rp-btn-icon {
            padding: 5px 10px; border: 1px solid #d1d5db; border-radius: 6px;
            background: #f0f4f7; cursor: pointer; font-size: 12px; color: inherit;
            line-height: 1.5; transition: background 0.15s ease;
        }
        .rp-btn-icon:hover { background: #cfdce5; border-color: #adb5bd; }
        .rp-btn-icon:focus-visible { outline: 2px solid var(--rp-color-accent); outline-offset: 2px; }
        .rp-btn-icon-label { font-weight: 600; font-size: 11px; display: inline-flex; align-items: center; gap: 3px; }
        .rp-tb-hint {
            font-size: 12px; color: var(--md-sys-color-outline); flex: 1; min-width: 0; text-align: center;
            white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
        }
        #rp-timeline-legend { display: flex; gap: 8px; align-items: center; flex-shrink: 0; }
        .rp-legend-item     { font-size: 11px; padding: 2px 9px; border-radius: 4px; font-weight: 600; }
        .rp-legend-out      { background: var(--rp-color-outbound-container); color: var(--rp-color-outbound); }
        .rp-legend-ret      { background: var(--rp-color-return-container); color: var(--rp-color-return); }
        .rp-legend-mixed    { background: var(--rp-color-mixed-container); color: var(--rp-color-mixed); }
        .rp-legend-conflict { background: var(--rp-color-conflict-container); color: var(--rp-color-conflict); }
        .rp-legend-overcap { background: #f3e5f5; color: #7b1fa2; }
        /* Trip Builder legs. The minute inputs are edited constantly, so they get room
           to show two or three digits instead of clipping them, and their columns do not
           wrap. The place columns are the ones allowed to wrap. */
        .rp-leg-min      { width: 100%; min-width: 0; text-align: right; padding: 2px 4px; }
        .rp-leg-mins-col { width: 74px; white-space: nowrap; }
        .rp-leg-time-col { white-space: nowrap; width: 76px; }

        /* ── Trip Builder leg table ──────────────────────────────
           The frame scrolls DOWN and never across: table-responsive's
           overflow-x:auto is the sideways scrollbar AC1 asks to eliminate. */
        .rp-leg-table-frame {
            max-height: 46vh; overflow-y: auto; overflow-x: hidden;
            border: 1px solid var(--md-sys-color-outline-variant); border-radius: 6px;
        }
        /* Fixed layout is what makes the widths below binding - with auto layout the
           browser sizes columns from their CONTENT, which is how one long location
           name widened the whole table (AC3). */
        .rp-leg-table { table-layout: fixed; width: 100%; margin-bottom: 0; }
        .rp-leg-num-col { width: 44px; }
        .rp-leg-act-col { width: 92px; }
        /* Everything with a fixed width above is numeric or a clock. What is left is
           shared between the three location columns, which are the ones worth the room. */
        .rp-leg-table th, .rp-leg-table td {
            overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
            vertical-align: middle;
        }
        /* AC4: the header stays put while the legs scroll under it. */
        .rp-leg-table thead th {
            position: sticky; top: 0; z-index: 2;
            background: var(--md-sys-color-surface-container-high, #eee);
        }
        /* AC2: one line, with the rest of the list behind the tooltip. */
        .rp-leg-place { max-width: 0; }
        .rp-leg-more {
            margin-left: 4px; padding: 0 4px; border-radius: 4px; font-size: 10px;
            background: var(--md-sys-color-surface-container-high, #eee);
            color: var(--md-sys-color-on-surface-variant, #666); white-space: nowrap;
        }
        /* AC1: as much of the viewport as the dialog can take. The Trip Builder is a
           working surface, not a message box. */
        .rp-trip-builder-dialog { max-width: 95vw !important; width: 95vw !important; }

        /* ── Grid ── */
        #rp-grid-container { flex: 1; display: flex; flex-direction: column; overflow: hidden; position: relative; }

        /* Floating navigation pad, bottom-right of the grid */
        /* right: 96px clears the desk chat button fixed at the viewport's bottom-right. */
        .rp-navpad {
            position: absolute; right: 96px; bottom: 16px; z-index: 5;
            display: grid; grid-template-columns: repeat(3, auto); gap: 4px; padding: 6px;
            border-radius: 10px; opacity: 1;
            background: var(--md-sys-color-surface-bright);
            border: 1px solid var(--md-sys-color-outline-variant);
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.18);
            transition: opacity 200ms ease-out;
            touch-action: none; user-select: none;
        }
        .rp-navpad-idle { opacity: 0.25; }
        .rp-navpad:hover, .rp-navpad:focus-within { opacity: 1; }
        .rp-navpad .rp-btn-icon { text-align: center; }
        .rp-navpad .rp-btn-icon:disabled { opacity: 0.4; cursor: not-allowed; }
        .rp-navpad-up { grid-column: 2; grid-row: 1; }
        .rp-navpad-left { grid-column: 1; grid-row: 2; }
        .rp-navpad-right { grid-column: 3; grid-row: 2; }
        .rp-navpad-down { grid-column: 2; grid-row: 2; }
        .rp-navpad-center { grid-column: 1 / span 3; grid-row: 3; }
        /* While a card or block is dragged the pad must not swallow the drop or hide the lane under it */
        .rp-navpad.rp-navpad-dragging, .rp-navpad.rp-navpad-dragging .rp-btn-icon { pointer-events: none; opacity: 0; }
        #rp-shell.rp-dark .rp-navpad {
            background: var(--md-sys-color-surface); border-color: var(--md-sys-color-outline-variant);
            box-shadow: 0 2px 8px rgba(0, 0, 0, 0.5);
        }
        @media (prefers-reduced-motion: reduce) {
            .rp-navpad { transition: none; }
        }

        /* Sticky axis */
        #rp-axis-row {
            display: flex; align-items: stretch; background: var(--md-sys-color-surface-bright);
            border-bottom: 2px solid var(--md-sys-color-outline-variant); flex-shrink: 0;
        }
        #rp-axis-wrap { flex: 1; overflow: hidden; min-width: 0; }

        /* Lane label column */
        .rp-lane-label {
            width: 200px; min-width: 200px; flex-shrink: 0;
            padding: 6px 14px; border-right: 1px solid var(--md-sys-color-outline-variant);
            display: flex; flex-direction: column; justify-content: center;
        }
        .rp-label-stub { background: var(--md-sys-color-surface-container-low); min-height: 44px; }

        /* Scrollable lanes */
        #rp-lanes-area { flex: 1; overflow-y: auto; overflow-x: hidden; }
        /* The header text sits in the label column only; the timeline part stays an empty band. */
        .rp-lane-group-header {
            display: flex; align-items: stretch; width: 100%; min-height: 40px;
            box-sizing: border-box;
            background: var(--md-sys-color-surface-container);
            border-bottom: 1px solid var(--md-sys-color-surface-container-high);
        }
        .rp-lane-group-label { overflow: hidden; }
        .rp-lane-group-name, .rp-lane-group-counts {
            white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
        }
        .rp-lane-group-name { font-weight: 700; font-size: 13px; color: var(--md-sys-color-on-surface); }
        .rp-lane-group-counts { font-size: 11px; color: var(--md-sys-color-on-surface-variant); }
        .rp-lane-row   {
            display: flex; align-items: stretch;
            border-bottom: 1px solid var(--md-sys-color-surface-container-high);
            transition: background var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard);
        }
        .rp-lane-alt   { background: var(--md-sys-color-surface-container-low); }
        .rp-lane-row:hover { background: rgba(249,115,22,.015); }
        .rp-lane-drop-target { background: rgba(33,150,243,0.10) !important; outline: 2px dashed #2196f3; outline-offset: -2px; }
        .rp-lane-svg-wrap  { flex: 1; overflow: hidden; min-width: 0; }
        .rp-lane-svg       { display: block; }

        .rp-gv-plate { font-size: 14px; font-weight: 700; color: var(--md-sys-color-on-surface); }
        .rp-lock-badge { font-size: 12px; margin-left: 4px; vertical-align: middle; }
        .rp-lock-upcoming { font-size: 10px; margin-left: 4px; padding: 1px 5px; border-radius: 8px; background: rgba(124,58,237,0.12); color: #7c3aed; white-space: nowrap; vertical-align: middle; }
        .rp-lane-locked .rp-lane-label { background: rgba(120,120,120,0.08); }
        .rp-gv-meta  { font-size: 12px; color: var(--md-sys-color-on-surface-variant); margin-top: 1px; }
        .rp-gv-acc   { font-size: 11px; color: var(--md-sys-color-outline); margin-top: 1px; }

        .rp-block-grab     { cursor: grab; }
        .rp-block-grabbing { cursor: grabbing; }
        /* A block no filter matched dims but stays clickable and draggable. */
        .rp-block-dim { opacity: 0.25; transition: opacity 0.15s; }
        #rp-shell.rp-dark .rp-block-dim { opacity: 0.3; }
        .rp-block-count { font-size: 12px; font-weight: 500; white-space: nowrap; padding: 2px 8px; border-radius: 10px; margin: 0 8px; color: var(--md-sys-color-on-surface-variant); background: var(--md-sys-color-surface-container-high); }
        .rp-empty-state    { padding: 48px; text-align: center; font-size: 14px; color: var(--md-sys-color-outline); }

        /* ── Drag time tooltip (5-min snap) ── */
        .rp-drag-tooltip {
            position: fixed;
            z-index: 9999;
            pointer-events: none;
            background: rgba(0, 0, 0, 0.85);
            color: #fff;
            font-family: 'Google Sans', Roboto, monospace;
            font-size: 14px;
            font-weight: 700;
            letter-spacing: 0.04em;
            padding: 6px 14px;
            border-radius: 8px;
            white-space: nowrap;
            transform: translateX(-50%);
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.3);
            backdrop-filter: blur(4px);
            animation: rp-tooltip-in 0.1s ease-out;
        }
        @keyframes rp-tooltip-in {
            from { opacity: 0; transform: translateX(-50%) translateY(4px); }
            to   { opacity: 1; transform: translateX(-50%) translateY(0); }
        }

        /* ── Multi-stop hover popup ── */
        .rp-stop-hover {
            position: fixed;
            z-index: 9999;
            pointer-events: none;
            background: rgba(17, 24, 39, 0.94);
            color: #fff;
            font-family: 'Google Sans', Roboto, sans-serif;
            padding: 10px 12px;
            border-radius: 10px;
            max-width: 460px;
            box-shadow: 0 6px 20px rgba(0, 0, 0, 0.35);
            backdrop-filter: blur(4px);
            animation: rp-tooltip-in 0.1s ease-out;
            transform: translateX(-50%);
        }
        .rp-stop-hover-title {
            font-size: 11px; font-weight: 700; letter-spacing: 0.06em;
            text-transform: uppercase; color: rgba(255, 255, 255, 0.6);
            margin-bottom: 6px;
        }
        .rp-stop-hover-flow {
            display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px;
        }
        .rp-stop-hover-chip {
            display: inline-flex; align-items: center; gap: 6px;
            background: rgba(255, 255, 255, 0.08);
            border-radius: 7px; padding: 4px 8px; font-size: 13px; white-space: nowrap;
        }
        .rp-stop-hover-seq {
            font-size: 10px; font-weight: 700; text-transform: uppercase;
            letter-spacing: 0.04em; color: #93c5fd;
            background: rgba(59, 130, 246, 0.18); border-radius: 4px; padding: 1px 6px;
        }
        .rp-stop-hover-acc  { font-weight: 600; }
        .rp-stop-hover-pax  { color: #86efac; font-weight: 700; }
        .rp-stop-hover-arrow { color: rgba(255, 255, 255, 0.5); font-size: 15px; font-weight: 700; }

        /* ── Detail Panel ── */
        #rp-detail-panel {
            width: 0; min-width: 0; background: var(--md-sys-color-surface-container-low);
            border-left: 1px solid var(--md-sys-color-outline-variant);
            display: flex; flex-direction: column;
            transition: width var(--md-sys-motion-duration-long) var(--md-sys-motion-easing-standard),
                        min-width var(--md-sys-motion-duration-long) var(--md-sys-motion-easing-standard);
            overflow: hidden; flex-shrink: 0;
        }
        #rp-detail-panel.rp-detail-open { width: 320px; min-width: 320px; }

        #rp-detail-header {
            display: flex; align-items: center; justify-content: space-between;
            padding: 14px 16px; background: var(--md-sys-color-surface-bright); border-bottom: 1px solid var(--md-sys-color-outline-variant); flex-shrink: 0;
        }
        #rp-detail-title {
            font-size: 12px; font-weight: 700; text-transform: uppercase;
            letter-spacing: .08em; color: var(--md-sys-color-on-surface-variant);
        }
        #rp-detail-close {
            background: none; border: none; cursor: pointer;
            font-size: 15px; color: var(--md-sys-color-outline); padding: 4px 8px; border-radius: 6px;
            transition: all var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard);
        }
        #rp-detail-close:hover { background: var(--md-sys-color-surface-container-high); color: var(--md-sys-color-on-surface); }
        #rp-detail-close:focus-visible { outline: 2px solid var(--rp-color-accent); outline-offset: 2px; }
        #rp-detail-body   { flex: 1; overflow-y: auto; padding: 12px; }
        #rp-detail-footer { padding: 12px 16px; background: var(--md-sys-color-surface-bright); border-top: 1px solid var(--md-sys-color-outline-variant); flex-shrink: 0; }

        .rp-detail-badges { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }

        .rp-detail-card {
            background: var(--md-sys-color-surface-bright); border-radius: 10px; padding: 12px 14px;
            margin-bottom: 10px; border: 1px solid var(--md-sys-color-outline-variant);
        }
        .rp-detail-row {
            display: flex; align-items: flex-start; gap: 10px;
            padding: 7px 0; border-bottom: 1px solid var(--md-sys-color-surface-container);
        }
        .rp-detail-row:last-child { border-bottom: none; }
        .rp-detail-row-icon { font-size: 16px; width: 24px; text-align: center; flex-shrink: 0; margin-top: 1px; }
        .rp-detail-row-content { flex: 1; min-width: 0; }
        .rp-detail-row-label {
            font-size: 11px; font-weight: 700; text-transform: uppercase;
            letter-spacing: .08em; color: var(--md-sys-color-outline); margin-bottom: 2px;
        }
        .rp-detail-row-value { font-size: 14px; color: var(--md-sys-color-on-surface); font-weight: 500; word-break: break-word; }

        .rp-detail-time-display { font-size: 14px; font-weight: 600; color: var(--md-sys-color-on-surface); margin-bottom: 10px; }
        .rp-detail-time-arrow { color: var(--md-sys-color-outline); margin: 0 4px; }
        .rp-detail-time-dur { color: var(--md-sys-color-on-surface-variant); font-size: 12px; font-weight: 400; }

        .rp-detail-shift-pills { display: flex; gap: 8px; }
        .rp-detail-pill {
            flex: 1; border-radius: 8px; padding: 8px 10px; text-align: center;
        }
        .rp-detail-pill-start { background: var(--rp-color-success-container); }
        .rp-detail-pill-end   { background: var(--rp-color-warning-container); }
        .rp-detail-pill-label { font-size: 11px; font-weight: 700; letter-spacing: .06em; color: var(--md-sys-color-on-surface-variant); text-transform: uppercase; }
        .rp-detail-pill-value { font-size: 14px; font-weight: 600; color: var(--md-sys-color-on-surface); margin-top: 2px; }

        .rp-detail-emp-list { display: flex; flex-wrap: wrap; gap: 5px; }

        .rp-detail-btn-row { display: flex; gap: 6px; margin-bottom: 8px; }
        .rp-detail-btn {
            display: block; width: 100%; padding: 9px 0; border: none; border-radius: 8px;
            font-size: 13px; font-weight: 600; cursor: pointer;
            transition: all var(--md-sys-motion-duration-short) var(--md-sys-motion-easing-standard);
            text-align: center; margin-bottom: 6px;
        }
        .rp-detail-btn:last-child { margin-bottom: 0; }
        .rp-detail-btn:focus-visible { outline: 2px solid var(--rp-color-accent); outline-offset: 2px; }
        .rp-detail-btn-row .rp-detail-btn { flex: 1; margin-bottom: 0; }
        .rp-detail-btn-neutral  { background: var(--md-sys-color-surface-container-high); color: var(--md-sys-color-on-surface); }
        .rp-detail-btn-neutral:hover { background: var(--md-sys-color-surface-container); }
        .rp-detail-btn-neutral:disabled { opacity: .4; cursor: default; }
        .rp-detail-btn-primary  { background: var(--rp-color-outbound); color: var(--md-sys-color-on-primary); }
        .rp-detail-btn-primary:hover { background: #0d47a1; }
        .rp-detail-btn-danger   { background: var(--md-sys-color-error-container); color: var(--md-sys-color-error); border: 1px solid #fecaca; }
        .rp-detail-btn-danger:hover { background: #fef2f2; }

        .rp-detail-section { margin-bottom: 16px; }
        .rp-detail-label {
            font-size: 11px; font-weight: 700; text-transform: uppercase;
            letter-spacing: .10em; color: var(--md-sys-color-outline); margin-bottom: 3px;
        }
        .rp-detail-value { font-size: 14px; color: var(--md-sys-color-on-surface); line-height: 1.5; }

        .rp-dir-badge { font-size: 11px; font-weight: 700; padding: 3px 9px; border-radius: 4px; display: inline-block; }
        .rp-dir-out   { background: var(--rp-color-outbound-container); color: var(--rp-color-outbound); }
        .rp-dir-ret   { background: var(--rp-color-return-container); color: var(--rp-color-return); }
        .rp-dir-mixed { background: var(--rp-color-mixed-container); color: var(--rp-color-mixed); }
        .rp-dir-trip  { background: var(--rp-color-trip-container); color: var(--rp-color-trip-chain); }

        /* ══════════════════════════════════════════════════════════════
           MOBILE RESPONSIVE (≤ 768px)
           ══════════════════════════════════════════════════════════════ */
        @media (max-width: 768px) {
            /* Shell: allow scroll on mobile */
            #rp-shell { height: auto; min-height: 100vh; overflow: auto; }

            /* Header: stack vertically */
            #rp-header {
                flex-direction: column; gap: 8px;
                padding: 10px 14px; align-items: stretch;
            }
            #rp-title { font-size: 16px; }
            #rp-date  { font-size: 11px; }
            .rp-btn { padding: 10px 16px; font-size: 14px; width: 100%; text-align: center; }

            /* Body: stack vertically instead of side-by-side */
            #rp-body { flex-direction: column; overflow: visible; }

            /* Pool panel: collapsible section on top */
            #rp-pool-panel {
                width: 100% !important; min-width: 0 !important;
                border-right: none; border-bottom: 1px solid #e2e2e2;
                max-height: 45vh; flex-shrink: 0;
            }
            #rp-pool-header { padding: 10px 12px; }
            .rp-card { padding: 10px; }
            .rp-card-site { font-size: 12px; }
            .rp-card-shift { font-size: 10px; }
            .rp-card-windows { flex-direction: column; gap: 4px; }
            .rp-card-employees { display: none; } /* Hide employee chips to save space */

            /* Timeline panel */
            #rp-timeline-panel { flex: none; min-height: 55vh; overflow: visible; }

            /* Timeline toolbar: wrap items */
            #rp-timeline-toolbar {
                flex-wrap: wrap; gap: 6px; padding: 6px 10px;
            }
            .rp-tb-hint { display: none; } /* Hide "Drag cards..." hint */
            #rp-timeline-legend { gap: 4px; }
            .rp-legend-item { font-size: 9px; padding: 2px 6px; }

            /* Lane labels: narrower */
            .rp-lane-label { width: 100px; min-width: 100px; padding: 4px 8px; }
            .rp-label-stub { min-height: 36px; }
            .rp-gv-plate { font-size: 11px; }
            .rp-gv-meta  { font-size: 9px; }
            .rp-gv-acc   { display: none; } /* Hide accommodation on label */

            /* Lane rows */
            .rp-lane-row { min-height: 60px; }

            /* Detail panel: full-screen overlay on mobile */
            #rp-detail-panel {
                position: fixed !important; top: 0; left: 0; right: 0; bottom: 0;
                width: 100% !important; min-width: 0 !important;
                z-index: 1050; border-left: none;
                transition: transform .25s ease;
                transform: translateY(100%);
            }
            #rp-detail-panel.rp-detail-open {
                width: 100% !important; min-width: 0 !important;
                transform: translateY(0);
            }
            #rp-detail-header { padding: 12px 14px; }
            #rp-detail-close { font-size: 18px; padding: 8px 12px; min-height: 44px; }
            #rp-detail-body { padding: 10px; }
            #rp-detail-footer { padding: 10px 12px; }
            .rp-detail-btn { padding: 12px 0; font-size: 14px; min-height: 44px; }
        }

        /* ══════════════════════════════════════════════════════════════
           SMALL MOBILE (≤ 480px)
           ══════════════════════════════════════════════════════════════ */
        @media (max-width: 480px) {
            #rp-header { padding: 8px 10px; }
            #rp-title { font-size: 14px; }

            /* Pool: shorter on very small screens */
            #rp-pool-panel { max-height: 35vh; }

            /* Lane labels: even narrower */
            .rp-lane-label { width: 75px; min-width: 75px; padding: 3px 6px; }
            .rp-gv-plate { font-size: 10px; }
            .rp-gv-meta  { display: none; }

            /* Zoom buttons */
            .rp-btn-icon { padding: 6px 10px; font-size: 16px; min-width: 36px; min-height: 36px; }

            /* Detail panel */
            .rp-detail-card { padding: 10px; }
            .rp-detail-row-icon { font-size: 14px; width: 20px; }
            .rp-detail-row-value { font-size: 12px; }
            .rp-detail-badges { gap: 4px; }
            .rp-dir-badge { font-size: 9px; padding: 2px 7px; }
        }

        /* ══════════════════════════════════════════════════════════════
           DARK MODE
           ══════════════════════════════════════════════════════════════ */
        #rp-shell.rp-dark {
            /* M3 Dark Color Tokens */
            --md-sys-color-primary: #ffb68e;
            --md-sys-color-on-primary: #552000;
            --md-sys-color-primary-container: #783100;
            --md-sys-color-on-primary-container: #ffdbca;
            --md-sys-color-secondary: #e7beaf;
            --md-sys-color-on-secondary: #442a1f;
            --md-sys-color-secondary-container: #5d4033;
            --md-sys-color-tertiary: #ceca93;
            --md-sys-color-error: #ffb4ab;
            --md-sys-color-on-error: #690005;
            --md-sys-color-error-container: #93000a;
            --md-sys-color-surface: #1a1a1a;
            --md-sys-color-on-surface: #e6e1e0;
            --md-sys-color-on-surface-variant: #d0c4bf;
            --md-sys-color-outline: #9a8e89;
            --md-sys-color-outline-variant: #52443e;
            --md-sys-color-surface-container: #242424;
            --md-sys-color-surface-container-low: #1f1f1f;
            --md-sys-color-surface-container-high: #2e2e2e;
            --md-sys-color-surface-bright: #2a2a2a;
            --md-sys-color-inverse-surface: #e6e1e0;
            --md-sys-color-inverse-on-surface: #1f1f1f;

            /* Dark semantic role colors */
            --rp-color-outbound: #64b5f6;
            --rp-color-outbound-container: #1a3a5c;
            --rp-color-return: #ffab76;
            --rp-color-return-container: #4a2800;
            --rp-color-conflict: #ff8a80;
            --rp-color-conflict-container: #4a0e0e;
            --rp-color-trip-chain: #b39ddb;
            --rp-color-trip-container: #2d1f4e;
            --rp-color-success: #81c784;
            --rp-color-success-container: #1a3a1c;
            --rp-color-warning: #ffab76;
            --rp-color-warning-container: #4a2800;
            --rp-color-accent: #fb8c00;

            /* Dark elevations */
            --md-sys-elevation-1: 0 1px 3px rgba(0,0,0,0.6), 0 1px 2px rgba(0,0,0,0.4);
            --md-sys-elevation-2: 0 2px 6px rgba(0,0,0,0.5), 0 1px 2px rgba(0,0,0,0.4);
            --md-sys-elevation-3: 0 4px 8px rgba(0,0,0,0.5), 0 1px 3px rgba(0,0,0,0.4);
        }

        /* ── Dark mode: Buttons ── */
        #rp-shell.rp-dark .rp-btn-default {
            background-color: #383838; color: #e0e0e0;
            border-color: #4a4a4a;
        }
        #rp-shell.rp-dark .rp-btn-default:hover:not(:disabled) {
            background-color: #444; border-color: #555;
        }
        #rp-shell.rp-dark .rp-btn-success {
            background-color: #2e7d32; color: #e8f5e9;
            border-color: #388e3c;
        }
        #rp-shell.rp-dark .rp-btn-warning {
            background-color: #e65100; color: #fff3e0;
            border-color: #ef6c00;
        }
        #rp-shell.rp-dark .rp-btn-icon {
            background: #383838; color: #e0e0e0; border-color: #4a4a4a;
        }
        #rp-shell.rp-dark .rp-btn-icon:hover { background: #444; }

        /* ── Dark mode: Pool panel ── */
        #rp-shell.rp-dark #rp-pool-panel { background: var(--md-sys-color-surface); border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark #rp-pool-header { border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark .rp-metric {
          border-color: var(--md-sys-color-outline-variant);
          background: var(--md-sys-color-surface-container, #1f2937);
        }
        #rp-shell.rp-dark .rp-metric-value { color: var(--md-sys-color-on-surface, #e5e7eb); }
        #rp-shell.rp-dark #rp-search-input {
            background: var(--md-sys-color-surface-container-high); color: var(--md-sys-color-on-surface);
            border-color: var(--md-sys-color-outline-variant);
        }
        #rp-shell.rp-dark #rp-search-input::placeholder { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark .rp-group-header { color: var(--md-sys-color-on-surface-variant); }
        #rp-shell.rp-dark .rp-group-header:hover { background: var(--md-sys-color-surface-container-high); }
        #rp-shell.rp-dark .rp-group-count { background: var(--md-sys-color-surface-container-high); color: var(--md-sys-color-outline); }

        /* ── Dark mode: Cards ── */
        #rp-shell.rp-dark .rp-card {
            background: var(--md-sys-color-surface-container); border-color: var(--md-sys-color-outline-variant);
        }
        #rp-shell.rp-dark .rp-card:hover { border-color: #64b5f6; box-shadow: 0 2px 8px rgba(0,0,0,0.3); }
        #rp-shell.rp-dark .rp-card-site { color: var(--md-sys-color-on-surface); }
        #rp-shell.rp-dark .rp-card-shift { color: var(--md-sys-color-on-surface-variant); }
        #rp-shell.rp-dark .rp-card-meta { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark .rp-tag-olm { background: #1a3a5c; color: #93c5fd; }
        #rp-shell.rp-dark .rp-tag-osm { background: #4a2800; color: #fdba74; }
        #rp-shell.rp-dark .rp-dir-out { background: #1a2744; color: #64b5f6; }
        #rp-shell.rp-dark .rp-dir-ret { background: #3e1e24; color: #ef9a9a; }
        #rp-shell.rp-dark .rp-window-out { background: #1a3a5c; }
        #rp-shell.rp-dark .rp-window-ret { background: #4a2800; }
        #rp-shell.rp-dark .rp-window-label { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark .rp-window-time { color: var(--md-sys-color-on-surface); }
        #rp-shell.rp-dark .rp-emp-chip { background: var(--md-sys-color-surface-container-high); color: var(--md-sys-color-on-surface-variant); border-color: var(--md-sys-color-outline-variant); }

        /* ── Dark mode: Timeline ── */
        #rp-shell.rp-dark #rp-timeline-panel { background: var(--md-sys-color-surface); }
        #rp-shell.rp-dark #rp-timeline-toolbar { border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark .rp-tb-hint { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark #rp-axis-row { background: var(--md-sys-color-surface-container); border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark .rp-lane-row { border-color: var(--md-sys-color-surface-container); }
        #rp-shell.rp-dark .rp-lane-group-header { background: var(--md-sys-color-surface-container-high); border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark .rp-lane-alt { background: rgba(255,255,255,0.02); }
        #rp-shell.rp-dark .rp-lane-label { border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark .rp-gv-plate { color: var(--md-sys-color-on-surface); }
        #rp-shell.rp-dark .rp-gv-meta { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark .rp-gv-acc { color: var(--md-sys-color-outline); }

        /* ── Dark mode: Legend ── */
        #rp-shell.rp-dark .rp-legend-out { background: #1a3a5c; color: #93c5fd; }
        #rp-shell.rp-dark .rp-legend-ret { background: #4a2800; color: #fdba74; }
        #rp-shell.rp-dark .rp-legend-mixed { background: #2b332b; color: #b7c7b7; }
        #rp-shell.rp-dark .rp-legend-conflict { background: #4a0e0e; color: #ff8a80; }
        #rp-shell.rp-dark .rp-legend-overcap { background: #2d1f4e; color: #ce93d8; }

        /* ── Dark mode: Detail Panel ── */
        #rp-shell.rp-dark #rp-detail-panel { background: var(--md-sys-color-surface); border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark #rp-detail-header { border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark #rp-detail-title { color: var(--md-sys-color-on-surface); }
        #rp-shell.rp-dark #rp-detail-close { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark #rp-detail-close:hover { background: var(--md-sys-color-surface-container-high); }
        #rp-shell.rp-dark .rp-detail-card { background: var(--md-sys-color-surface-container); border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark .rp-detail-row { border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark .rp-detail-row-label { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark .rp-detail-row-value { color: var(--md-sys-color-on-surface); }
        #rp-shell.rp-dark .rp-detail-row-icon { color: var(--md-sys-color-on-surface-variant); }
        #rp-shell.rp-dark .rp-detail-time-display { color: var(--md-sys-color-on-surface); }
        #rp-shell.rp-dark .rp-detail-time-arrow { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark .rp-detail-time-dur { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark .rp-time-pill-start { background: #1a3a5c; color: #93c5fd; }
        #rp-shell.rp-dark .rp-time-pill-end { background: #4a2800; color: #fdba74; }
        #rp-shell.rp-dark .rp-detail-pill-start { background: #1a3a5c; }
        #rp-shell.rp-dark .rp-detail-pill-end { background: #4a2800; }
        #rp-shell.rp-dark .rp-detail-pill-label { color: var(--md-sys-color-outline); }
        #rp-shell.rp-dark .rp-detail-pill-value { color: var(--md-sys-color-on-surface); }
        #rp-shell.rp-dark #rp-detail-footer { border-color: var(--md-sys-color-outline-variant); }
        #rp-shell.rp-dark .rp-detail-btn-primary { background: #1565c0; color: #e3f2fd; }
        #rp-shell.rp-dark .rp-detail-btn-primary:hover { background: #1976d2; }
        #rp-shell.rp-dark .rp-detail-btn-danger { background: #4a0e0e; color: #ff8a80; border-color: #6d1a1a; }
        #rp-shell.rp-dark .rp-detail-btn-danger:hover { background: #5a1212; }

        /* ── Dark mode: Direction badges ── */
        #rp-shell.rp-dark .rp-dir-out { background: #1a3a5c; color: #93c5fd; }
        #rp-shell.rp-dark .rp-dir-ret { background: #4a2800; color: #fdba74; }
        #rp-shell.rp-dark .rp-dir-mixed { background: #2b332b; color: #b7c7b7; }
        #rp-shell.rp-dark .rp-dir-trip { background: #2d1f4e; color: #ce93d8; }

        /* ── Dark mode: Stop number badges ── */
        #rp-shell.rp-dark .rp-stop-num-out { background: #1a3a5c; color: #93c5fd; }
        #rp-shell.rp-dark .rp-stop-num-olm { background: #2d1f4e; color: #ce93d8; }

        /* ── Dark mode: Icon-only button ── */
        .rp-btn-icon-only {
            display: inline-flex; align-items: center; justify-content: center;
            padding: 4px 8px; border-radius: 6px;
            border: 1px solid var(--md-sys-color-outline-variant);
            background: var(--md-sys-color-surface-container);
            color: var(--md-sys-color-on-surface-variant);
            cursor: pointer; font-size: 12px;
            transition: background 0.15s, color 0.15s;
        }
        .rp-btn-icon-only:hover {
            background: var(--md-sys-color-surface-container-high);
            color: var(--md-sys-color-on-surface);
        }
        .rp-btn-icon-only .rp-icon { font-size: 20px; }

        /* ── Dark mode: Plan selector ── */
        #rp-shell.rp-dark #rp-plan-selector select.form-control {
            background: var(--md-sys-color-surface-container-high); color: var(--md-sys-color-on-surface);
            border-color: var(--md-sys-color-outline-variant);
        }

        /* ── Dark mode: Pool empty state ── */
        #rp-shell.rp-dark .rp-pool-empty { color: var(--md-sys-color-outline); }

        /* ── Dark mode: Scrollbar ── */
        #rp-shell.rp-dark ::-webkit-scrollbar { width: 6px; }
        #rp-shell.rp-dark ::-webkit-scrollbar-track { background: transparent; }
        #rp-shell.rp-dark ::-webkit-scrollbar-thumb { background: #444; border-radius: 3px; }
        #rp-shell.rp-dark ::-webkit-scrollbar-thumb:hover { background: #555; }
    `;
    document.head.appendChild(s);
}