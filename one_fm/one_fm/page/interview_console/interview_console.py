import json

import frappe
from frappe import _
from frappe.utils import cint, flt, get_fullname, getdate, nowdate
from one_fm.templates.pages.applicant_docs import send_applicant_doc_magic_link

ALLOWED_ROLES = {"System Manager", "HR Manager", "Interviewer", "HR User", "Recruiter", "Senior Recruiter"}
RESET_ROLES = ALLOWED_ROLES - {"Interviewer"}
CONSOLE_HIRING_METHOD = "Bulk Recruitment"
LOCKED_STATUSES = {"Accepted", "Job Offer Issued", "Hired"}
CUSTOM_STATUSES = {"Accepted", "Job Offer Issued", "Shortlisted", "Hired", "Hold", "Rejected"}
SAVE_STATUSES = {"Open", "Replied", "Rejected", "Hold", "Accepted", "Shortlisted"}
RATED_DECISIONS = {"Accepted", "Shortlisted"}
DECISION_INTERVIEW_STATUS = {
    "Accepted": "Cleared",
    "Shortlisted": "Cleared",
    "Rejected": "Rejected",
    "Hold": "Under Review",
}
DECIDED_STATUSES = {"Accepted", "Rejected", "Hold", "Job Offer Issued", "Hired"}
MIN_HEIGHT_CM = 100
MAX_HEIGHT_CM = 250

def _check_console_access():
    """Check if the current user has at least one allowed role."""
    if not ALLOWED_ROLES.intersection(set(frappe.get_roles())):
        frappe.throw(_("You are not permitted to access this console."), frappe.PermissionError)

def _get_console_applicant(applicant: str, permission_type: str = "read"):
    """Return the Job Applicant, refusing applicants this console does not handle."""
    applicant_doc = frappe.get_doc("Job Applicant", applicant)
    applicant_doc.check_permission(permission_type)
    if applicant_doc.meta.has_field("one_fm_hiring_method") and applicant_doc.one_fm_hiring_method != CONSOLE_HIRING_METHOD:
        frappe.throw(_("Applicant {0} is not a Bulk Recruitment applicant.").format(applicant), frappe.PermissionError)
    return applicant_doc

def _get_effective_status(applicant_doc) -> str:
    """Return the applicant status the console shows, preferring the custom status field."""
    return _pick_status(applicant_doc.status, applicant_doc.get("one_fm_applicant_status"))

def _pick_status(status: str | None, custom_status: str | None) -> str:
    """Let the custom status override the standard one, except Shortlisted once a decision was made."""
    status = status or "Open"
    if custom_status == "Shortlisted" and status in DECIDED_STATUSES:
        return status
    return custom_status if custom_status in CUSTOM_STATUSES else status

def _is_locked(applicant_doc) -> bool:
    """Accepted, hired or issued a job offer. The draft offer that shortlisting creates does not lock."""
    if _get_effective_status(applicant_doc) in LOCKED_STATUSES:
        return True
    return bool(frappe.db.exists("Job Offer", {"job_applicant": applicant_doc.name, "docstatus": 1}))

def get_valid_fields():
    meta = frappe.get_meta('Job Applicant')
    return [df.fieldname for df in meta.fields]

def _ensure_skill_exists(skill_name):
    """Create a Skill document if it doesn't exist, return the skill name."""
    if not skill_name:
        skill_name = "General"
    # Truncate to max 140 chars (Frappe Link field limit)
    skill_name = skill_name[:140]
    if not frappe.db.exists("Skill", skill_name):
        try:
            frappe.get_doc({
                "doctype": "Skill",
                "skill_name": skill_name
            }).insert(ignore_permissions=True)
        except frappe.DuplicateEntryError:
            pass
    return skill_name

@frappe.whitelist()
def get_applicant_data(applicant: str, interview_round_name: str | None = None):
    """
    Returns age, remarks, score, status, and dynamic interview matrix.
    """
    _check_console_access()
    valid_fields = get_valid_fields()
    res = {"age": "--", "height": "", "remarks": "", "score": 0, "status": "Open", "matrix": [], "available_rounds": []}
    
    applicant_doc = _get_console_applicant(applicant)

    # Height
    res["height"] = applicant_doc.get('one_fm_height') or ""

    # Discovery for DOB (Updated with user's specific fields)
    found_dob = next((f for f in ['one_fm_date_of_birth', 'date_of_birth', 'dob', 'birth_date', 'custom_date_of_birth'] if f in valid_fields), None)
    if found_dob:
        dob = applicant_doc.get(found_dob)
        if dob:
            today = getdate(nowdate())
            birthday = getdate(dob)
            res["age"] = today.year - birthday.year - ((today.month, today.day) < (birthday.month, birthday.day))
            
    # Discovery for Remarks
    found_remarks = next((f for f in ['interview_remarks', 'remarks', 'custom_remarks', 'notes'] if f in valid_fields), None)
    if found_remarks:
        res["remarks"] = applicant_doc.get(found_remarks) or ""
        
    interview_round = interview_round_name or _get_default_round(applicant_doc)
    interview = _get_round_interview(applicant, interview_round) if interview_round else None

    all_interviews = frappe.db.count("Interview", {"job_applicant": applicant, "docstatus": ["<", 2]})
    res["interview_count"] = all_interviews
    
    res["status"] = _get_effective_status(applicant_doc)
    res["locked"] = _is_locked(applicant_doc)
    res["erf"] = applicant_doc.get("one_fm_erf")
            
    # Fetch Dynamic Matrix from Interview Round
    applicant_designation = applicant_doc.get('designation') or applicant_doc.get('one_fm_designation')
    
    # Gather ALL available rounds for this designation to populate the UI dropdown
    if applicant_designation:
        available_rounds = frappe.get_list("Interview Round", filters={"designation": applicant_designation}, pluck="name")
        res["available_rounds"] = available_rounds

    res["matrix"] = _get_round_matrix(interview_round) if interview_round else []
    res["interview_round"] = interview_round or None
    questions = [q["question"] for q in res["matrix"]]
    feedbacks = _get_interview_feedback(interview.name, questions) if interview else []
    own_feedback = next((fb for fb in feedbacks if fb["interviewer"] == frappe.session.user), None)

    res["score"] = _average_score(feedbacks)
    res["saved_scores"] = own_feedback["scores"] if own_feedback else []
    res["other_feedback"] = [fb for fb in feedbacks if fb["interviewer"] != frappe.session.user]
    res["rated_by_others"] = _is_rated_by_others(feedbacks)
    if own_feedback and own_feedback["remarks"]:
        res["remarks"] = own_feedback["remarks"]

    # Check for Job Offers
    offers = frappe.get_list('Job Offer', filters={'job_applicant': applicant, 'docstatus': ['<', 2]}, fields=['name'])
    res["job_offers"] = len(offers)
    if len(offers) == 1:
        res["job_offer_id"] = offers[0].name
        
    # Strictly count ONLY the dynamically generated interview console webcam shots!
    res["photo_count"] = frappe.db.count("File", {"attached_to_doctype": "Job Applicant", "attached_to_name": applicant, "file_name": ["like", f"{applicant}_photo_%"]})
        
    return res

def _get_round_matrix(interview_round: str) -> list:
    """Return the questions of an Interview Round with their five rating texts, best first."""
    round_doc = frappe.get_doc("Interview Round", interview_round)
    round_doc.check_permission("read")
    matrix_map = {}
    for m in round_doc.get("interview_matrix") or []:
        if m.question:
            matrix_map[m.question] = {
                "score_5": m.score_5 or "",
                "score_4": m.score_4 or "",
                "score_3": m.score_3 or "",
                "score_2": m.score_2 or "",
                "score_1": m.score_1 or ""
            }

    matrix_data = []
    for q in round_doc.get("interview_question") or []:
        ans = matrix_map.get(q.questions, {})
        matrix_data.append({
            "category": q.get("category") or "General",
            "category_weight": q.get("category_weight") or "",
            "question": q.questions,
            "weight": q.weight or 0,
            "ratings": [
                ans.get("score_5", q.answer_5 or "Excellent"),
                ans.get("score_4", q.answer_4 or "Good"),
                ans.get("score_3", q.answer_3 or "Average"),
                ans.get("score_2", q.answer_2 or "Poor"),
                ans.get("score_1", q.answer_1 or "Very Poor")
            ]
        })
    return matrix_data

def _get_round_interview(applicant: str, interview_round: str):
    """Return the applicant's interview for one round, the submitted one first."""
    interviews = frappe.get_list(
        "Interview",
        filters={"job_applicant": applicant, "interview_round": interview_round, "docstatus": ["<", 2]},
        fields=["name", "status", "docstatus"],
        order_by="docstatus desc, creation desc",
        limit=1,
    )
    return interviews[0] if interviews else None

def _get_default_round(applicant_doc) -> str | None:
    """Return the round of the latest interview that can still be saved for the applicant's designation."""
    interviews = frappe.get_list(
        "Interview",
        filters={"job_applicant": applicant_doc.name, "docstatus": ["<", 2]},
        fields=["interview_round", "docstatus"],
        order_by="creation desc",
    )
    for interview in interviews:
        # HRMS refuses to save a draft interview whose round is for another designation
        round_designation = frappe.db.get_value("Interview Round", interview.interview_round, "designation")
        if interview.docstatus == 1 or not round_designation or round_designation == applicant_doc.designation:
            return interview.interview_round
    return None

def _get_interview_feedback(interview_name: str, questions: list) -> list:
    """Return every interviewer's scores, in question order, and remarks for an interview, newest first."""
    names = frappe.get_list(
        "Interview Feedback",
        filters={"interview": interview_name, "docstatus": ["<", 2]},
        order_by="creation desc",
        pluck="name",
    )
    feedbacks = []
    for name in names:
        feedback_doc = frappe.get_doc("Interview Feedback", name)
        feedback_doc.check_permission("read")
        ratings = [{"question": row.questions, "score": cint(row.score)} for row in feedback_doc.get("interview_question_assessment") or []]
        scores = {rating["question"]: rating["score"] for rating in ratings}
        feedbacks.append({
            "interviewer": feedback_doc.interviewer,
            "interviewer_name": get_fullname(feedback_doc.interviewer),
            "score": round(flt(feedback_doc.average_rating) * 100),
            "scores": [scores.get(question, 0) for question in questions],
            "ratings": ratings,
            "remarks": feedback_doc.get("custom_remarks") or "",
        })
    return feedbacks

def _average_score(feedbacks: list) -> int:
    """Average the interviewers who rated; remarks without ratings do not count as zero."""
    scores = [fb["score"] for fb in feedbacks if fb["score"] > 0]
    return round(sum(scores) / len(scores)) if scores else 0

def _is_rated_by_others(feedbacks: list) -> bool:
    """Tell whether another interviewer rated every question."""
    return any(
        fb["scores"] and all(fb["scores"])
        for fb in feedbacks
        if fb["interviewer"] != frappe.session.user
    )

def _save_applicant_photo(applicant: str, photo_data: str):
    import base64
    import binascii
    from frappe.utils import random_string
    from frappe.utils.file_manager import save_file
    
    allowed_mime_types = {
        "image/jpeg": "jpg",
        "image/png": "png",
    }
    max_photo_size_bytes = 5 * 1024 * 1024
    max_base64_size_chars = ((max_photo_size_bytes + 2) // 3) * 4
    if "," not in photo_data:
        frappe.throw(_("Invalid photo format."))
    head, base64_data = photo_data.split(",", 1)
    if not head.startswith("data:") or not head.endswith(";base64"):
        frappe.throw(_("Photo must be a base64-encoded JPEG or PNG image."))
    mime_type = head[5:-7]
    ext = allowed_mime_types.get(mime_type)
    if not ext:
        frappe.throw(_("Only JPEG and PNG photos are allowed."))
    base64_data = "".join(base64_data.split())
    if not base64_data or len(base64_data) > max_base64_size_chars:
        frappe.throw(_("Photo exceeds the maximum allowed size of 5 MB."))
    try:
        content = base64.b64decode(base64_data, validate=True)
    except (binascii.Error, ValueError):
        frappe.throw(_("Invalid base64-encoded photo data."))
    if len(content) > max_photo_size_bytes:
        frappe.throw(_("Photo exceeds the maximum allowed size of 5 MB."))
    
    file_name = f"{applicant}_photo_{random_string(5)}.{ext}"
    save_file(
        file_name,
        content,
        "Job Applicant",
        applicant,
        is_private=1,
    )

def _update_applicant_status(doc, status: str, height: float | None):
    if status == "Shortlisted":
        doc.one_fm_applicant_status = "Shortlisted"
        if doc.status in {"Hold", "Rejected"}:
            doc.status = "Open"
    else:
        doc.status = status

    if height:
        doc.one_fm_height = height
    doc.save(ignore_permissions=True)

    if status == "Accepted":
        send_applicant_doc_magic_link(doc.name, doc.applicant_name, doc.one_fm_designation)

def _validate_height(height: str | None) -> float | None:
    """Return the height in cm, or None when it was left empty."""
    if not height:
        return None
    value = flt(height)
    if not MIN_HEIGHT_CM <= value <= MAX_HEIGHT_CM:
        frappe.throw(_("Height must be between {0} and {1} cm.").format(MIN_HEIGHT_CM, MAX_HEIGHT_CM))
    return value

def _parse_scores_detail(scores_detail: str | None) -> list:
    """Read the per-question scores sent by the console and refuse anything malformed."""
    if not scores_detail:
        return []
    try:
        parsed_details = json.loads(scores_detail)
    except ValueError:
        frappe.throw(_("The interview scores could not be read."))
    if not isinstance(parsed_details, list):
        frappe.throw(_("The interview scores could not be read."))
    for d in parsed_details:
        if not isinstance(d, dict) or not d.get("question") or cint(d.get("score")) not in range(0, 6):
            frappe.throw(_("Each interview score must be a question rated from 0 to 5."))
    return parsed_details

def _rate_round_questions(interview_round: str | None, parsed_details: list) -> list:
    """Put the sent scores on the round's own questions, categories and weights."""
    if not interview_round:
        return []
    sent_scores = {d["question"]: cint(d.get("score")) for d in parsed_details}
    details = [
        {"question": q["question"], "category": q["category"], "weight": flt(q["weight"]), "score": sent_scores.pop(q["question"], 0)}
        for q in _get_round_matrix(interview_round)
    ]
    if sent_scores:
        frappe.throw(_("The questions of this interview round have changed. Open the candidate again before you rate."))
    return details

def _weighted_score(details: list) -> int:
    """Score out of 100 as the console shows it: each rating counts by its question weight."""
    total_weight = sum(d["weight"] for d in details)
    if total_weight > 0:
        fraction = sum(d["score"] / 5 * d["weight"] for d in details) / total_weight
    else:
        answered = [d["score"] for d in details if d["score"] > 0]
        fraction = sum(answered) / (len(answered) * 5) if answered else 0
    return int(fraction * 100 + 0.5)

def _validate_decision(status: str, details: list, rated_by_others: bool):
    """Accept and Shortlist need a round fully rated by the current user, or by another interviewer."""
    if status not in RATED_DECISIONS:
        return
    if not details:
        frappe.throw(_("Choose an interview round and rate the candidate before you accept or shortlist."))
    rated = [d for d in details if d["score"] > 0]
    if not rated and rated_by_others:
        return
    if len(rated) < len(details):
        frappe.throw(_("Rate every question before you accept or shortlist this candidate."))

def _find_or_create_interview(applicant: str, interview_round: str, interview_status: str, designation: str) -> str:
    from frappe.utils import nowdate, nowtime
    # HRMS allows one submitted interview per round, so a changed decision updates that interview
    existing_interview = _get_round_interview(applicant, interview_round)

    if existing_interview:
        interview_doc = frappe.get_doc("Interview", existing_interview.name)
        if interview_doc.docstatus == 1:
            frappe.db.set_value("Interview", interview_doc.name, {
                "status": interview_status,
                "interview_summary": "",
            }, update_modified=True)
        else:
            interview_doc.status = interview_status
            interview_doc.interview_summary = ""
            interview_doc.save(ignore_permissions=True)
            if interview_doc.status in ["Cleared", "Rejected"]:
                # The console already set the applicant status, so skip the "Update Job Applicant" prompt
                interview_doc.flags.skip_job_applicant_update = True
                interview_doc.submit()
        return interview_doc.name
    else:
        interview_doc = frappe.new_doc("Interview")
        interview_doc.interview_round = interview_round
        interview_doc.job_applicant = applicant
        interview_doc.designation = designation
        interview_doc.status = interview_status
        interview_doc.scheduled_on = nowdate()
        interview_doc.from_time = nowtime()
        interview_doc.to_time = nowtime()
        
        round_doc = frappe.get_doc("Interview Round", interview_round)
        for interviewer in round_doc.interviewers:
            interview_doc.append("interview_details", {
                "interviewer": interviewer.user
            })
        
        interview_doc.insert(ignore_permissions=True)
        if interview_doc.status in ["Cleared", "Rejected"]:
            interview_doc.flags.skip_job_applicant_update = True
            interview_doc.submit()
        return interview_doc.name

def _create_feedback(interview_name: str, applicant: str, interview_round: str, status: str, remarks: str, parsed_details: list, score: int):
    feedback_result = "Rejected" if status == "Rejected" else "Cleared"
    
    category_scores = {}
    for d in parsed_details:
        cat = d.get("category", "General")
        q_score = float(d.get("score", 0))
        if cat not in category_scores:
            category_scores[cat] = {"total": 0, "count": 0}
        category_scores[cat]["total"] += q_score
        category_scores[cat]["count"] += 1
    
    skill_rows = []
    for cat, data in category_scores.items():
        cat_avg = data["total"] / data["count"] if data["count"] > 0 else 0
        cat_rating = cat_avg / 5.0
        skill_name = _ensure_skill_exists(cat)
        skill_rows.append({"skill": skill_name, "rating": min(max(cat_rating, 0), 1)})
    
    avg_rating = min(max(score / 100.0, 0), 1)
    
    existing_feedbacks = frappe.get_list("Interview Feedback", filters={
        "interview": interview_name,
        "interviewer": frappe.session.user
    }, pluck="name")
    
    for dfb in existing_feedbacks:
        fb_doc = frappe.get_doc("Interview Feedback", dfb)
        if fb_doc.docstatus == 1:
            fb_doc.cancel()
        frappe.delete_doc("Interview Feedback", dfb, force=True, ignore_permissions=True)

    if not score and not remarks:
        return

    fb = frappe.new_doc("Interview Feedback")
    fb.interview = interview_name
    fb.interview_round = interview_round
    fb.job_applicant = applicant
    fb.interviewer = frappe.session.user
    fb.result = feedback_result
    fb.feedback = ""
    fb.custom_remarks = remarks or ""
    for row in skill_rows:
        fb.append("skill_assessment", row)
    for d in parsed_details:
        fb.append("interview_question_assessment", {
            "questions": d.get("question", ""),
            "weight": float(d.get("weight", 0)),
            "score": int(d.get("score", 0))
        })
    fb.insert(ignore_permissions=True)
    if status != "Pending":
        fb.submit()
    fb.db_set("average_rating", avg_rating)

def _aggregate_interview_score(interview_name: str, questions: list) -> int:
    """Store the average of the interviewers' scores on the interview and return it."""
    total_score = _average_score(_get_interview_feedback(interview_name, questions))
    frappe.db.set_value("Interview", interview_name, {
        "average_rating": total_score / 100,
        "total_interview_score": total_score,
    }, update_modified=False)
    return total_score

@frappe.whitelist(methods=["POST"])
def save_interview_data(applicant: str, remarks: str, status: str, scores_detail: str | None = None, interview_round: str | None = None, height: str | None = None, photo_data: str | None = None, is_decision: int = 0):
    """Save the interview, the user's feedback and the Job Applicant status."""
    _check_console_access()
    doc = _get_console_applicant(applicant, "write")
    if _is_locked(doc):
        frappe.throw(_("{0} is already accepted or has an issued job offer, so the interview can no longer be changed.").format(doc.applicant_name))
    if status not in SAVE_STATUSES:
        frappe.throw(_("Unknown status {0}.").format(status))

    is_new_decision = status in DECISION_INTERVIEW_STATUS and (cint(is_decision) or status != _get_effective_status(doc))
    details = _rate_round_questions(interview_round, _parse_scores_detail(scores_detail))
    questions = [d["question"] for d in details]
    interview = _get_round_interview(applicant, interview_round) if interview_round else None
    feedbacks = _get_interview_feedback(interview.name, questions) if interview else []
    if is_new_decision:
        _validate_decision(status, details, _is_rated_by_others(feedbacks))
    height_cm = _validate_height(height)
    score = _weighted_score(details)

    if photo_data:
        _save_applicant_photo(applicant, photo_data)

    _update_applicant_status(doc, status, height_cm)

    # An Interview needs a round, so without one only the applicant is updated
    if not interview_round:
        return {}

    if is_new_decision:
        interview_status = DECISION_INTERVIEW_STATUS[status]
    elif interview and interview.docstatus == 1:
        interview_status = interview.status
    else:
        others_rated = any(fb["score"] > 0 for fb in feedbacks if fb["interviewer"] != frappe.session.user)
        interview_status = "Under Review" if score > 0 or others_rated else "Pending"

    interview_name = _find_or_create_interview(applicant, interview_round, interview_status, doc.designation)
    _create_feedback(interview_name, applicant, interview_round, status, remarks, details, score)
    return {"score": _aggregate_interview_score(interview_name, questions)}

@frappe.whitelist(methods=["POST"])
def clear_interview_data(applicant: str):
    """
    Cancels and deletes Interview Feedback and Interview documents for the applicant.
    Called when the Reset button is clicked in the Interview Console.
    """
    _check_console_access()
    if not RESET_ROLES.intersection(frappe.get_roles()):
        frappe.throw(_("Only recruiters and HR managers can reset an interview."), frappe.PermissionError)
    applicant_doc = _get_console_applicant(applicant, "write")
    if _is_locked(applicant_doc) or frappe.db.exists("Job Offer", {"job_applicant": applicant, "docstatus": 0}):
        frappe.throw(_("{0} is already accepted or has a job offer, so the interview cannot be reset.").format(applicant_doc.applicant_name))

    # Delete feedbacks first (child reference)
    feedbacks = frappe.get_list("Interview Feedback", filters={
        "job_applicant": applicant, "docstatus": ["<", 2]
    }, fields=["name", "docstatus"])
    for fb in feedbacks:
        if fb.docstatus == 1:
            frappe.get_doc("Interview Feedback", fb.name).cancel()
        frappe.delete_doc("Interview Feedback", fb.name, force=True, ignore_permissions=True)
    
    # Delete interviews
    interviews = frappe.get_list("Interview", filters={
        "job_applicant": applicant, "docstatus": ["<", 2]
    }, fields=["name", "docstatus"])
    for iv in interviews:
        if iv.docstatus == 1:
            frappe.get_doc("Interview", iv.name).cancel()
        frappe.delete_doc("Interview", iv.name, force=True, ignore_permissions=True)
    
    # Reset Job Applicant status to Open
    doc = applicant_doc
    doc.status = "Open"
    if doc.meta.has_field("one_fm_applicant_status"):
        doc.one_fm_applicant_status = ""
    doc.save(ignore_permissions=True)

    return "Success"

@frappe.whitelist()
def get_applicant_list(hiring_method: str | None = None, start: int = 0, page_length: int = 200, search: str | None = None):
    """
    Returns the list of applicants with discovered score fields.
    Optionally filtered by hiring method (e.g., 'Bulk Recruitment').
    Supports pagination via start and page_length.
    """
    _check_console_access()
    valid_fields = get_valid_fields()
    # Fields that are guaranteed to exist
    fields = ['name', 'applicant_name', 'status', 'job_title', 'designation']
    
    for custom_field in ['one_fm_applicant_status', 'one_fm_passport_number', 'one_fm_erf']:
        if custom_field in valid_fields:
            fields.append(custom_field)

    filters = {}
    if hiring_method and 'one_fm_hiring_method' in valid_fields:
        filters['one_fm_hiring_method'] = hiring_method
            
    or_filters = None
    if search:
        like = f"%{search.strip()}%"
        or_filters = {key: ["like", like] for key in ["name", "applicant_name", "job_title", "designation"]}
        if 'one_fm_passport_number' in valid_fields:
            or_filters['one_fm_passport_number'] = ["like", like]

    applicants = frappe.get_list('Job Applicant', fields=fields, filters=filters, or_filters=or_filters,
                                limit_start=cint(start), limit_page_length=min(cint(page_length) or 200, 500),
                                order_by='creation desc')
    
    # Batch-fetch interview scores to avoid N+1 queries
    applicant_names = [app.name for app in applicants]
    interview_scores_map = {}
    if applicant_names:
        interview_rows = frappe.get_list(
            "Interview",
            filters={"job_applicant": ["in", applicant_names], "docstatus": ["<", 2]},
            fields=["job_applicant", "total_interview_score"],
            order_by="creation desc",
        )
        for row in interview_rows:
            key = row.get("job_applicant")
            if key and key not in interview_scores_map:
                interview_scores_map[key] = row.get("total_interview_score") or 0

    # Batch-fetch Job Opening titles
    job_title_names = list(set(app.job_title for app in applicants if app.get("job_title")))
    opening_title_map = {}
    if job_title_names:
        opening_rows = frappe.get_list("Job Opening",
            filters={"name": ["in", job_title_names]},
            fields=["name", "job_title"]
        )
        opening_title_map = {r.name: r.job_title for r in opening_rows}

    # Resolve Job Opening title, apply batched scores, and override status
    for app in applicants:
        if app.get('job_title'):
            app['job_opening_title'] = opening_title_map.get(app.job_title) or app.job_title

        app['interview_score'] = interview_scores_map.get(app.name, 0)

        app['status'] = _pick_status(app.status, app.get('one_fm_applicant_status'))
                
    return applicants
