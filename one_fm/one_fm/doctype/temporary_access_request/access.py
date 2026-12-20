"""Grant read, select and report on the documents listed in an approved Temporary Access Request.

Frappe has no permission hook that can grant access: has_permission hooks can only deny and
permission_query_conditions can only narrow. The built-in way to give one user access to one
document is a DocShare, so this module keeps one read-only DocShare per (user, document) for
every live Temporary Access Request (TAR) and removes it once no live TAR covers it.

A TAR is live when it is submitted, its status is Approved, valid_till is today or later and the
requesting Employee's user is enabled. The BPMN map writes status with frappe.db.set_value, which
fires no document events, so the grants are reconciled on a schedule as well as on TAR events.

Only DocShares this module created are ever changed. Each one is recorded in
Temporary Access Request Item.granted_docshare. A DocShare a person created by hand is never
updated or deleted.
"""

import time

import frappe
from frappe import _
from frappe.core.doctype.access_log.access_log import make_access_log
from frappe.permissions import has_permission
from frappe.utils import escape_html, getdate, today

TAR_DOCTYPE = "Temporary Access Request"
ITEM_DOCTYPE = "Temporary Access Request Item"
ITEM_FIELD = "temporary_access_request_item"
CACHE_KEY = "temporary_access_request_grants"
CACHE_TTL = 300  # seconds before the grant map is rebuilt even if no sync cleared it


def get_live_grants(users: list | None = None) -> list[dict]:
	"""Return one row per item of every live TAR, optionally limited to the given users."""
	tar = frappe.qb.DocType(TAR_DOCTYPE)
	item = frappe.qb.DocType(ITEM_DOCTYPE)
	employee = frappe.qb.DocType("Employee")
	user = frappe.qb.DocType("User")

	query = (
		frappe.qb.from_(tar)
		.join(item)
		.on((item.parent == tar.name) & (item.parenttype == TAR_DOCTYPE) & (item.parentfield == ITEM_FIELD))
		.join(employee)
		.on(employee.name == tar.employee)
		.join(user)
		.on(user.name == employee.user_id)
		.select(
			tar.name.as_("tar"),
			tar.valid_till,
			item.name.as_("item"),
			item.granted_docshare,
			item.document_type,
			item.document_name,
			user.name.as_("user"),
		)
		.where(tar.docstatus == 1)
		.where(tar.status == "Approved")
		.where(tar.valid_till >= getdate(today()))
		.where(user.enabled == 1)
	)
	if users:
		query = query.where(user.name.isin(users))

	return query.run(as_dict=True)


def get_recorded_grants(users: list | None = None) -> list[dict]:
	"""Return every item row that records a DocShare, with that DocShare's current state.

	The DocShare columns are empty when the share no longer exists (someone unshared it or the
	shared document was deleted)."""
	tar = frappe.qb.DocType(TAR_DOCTYPE)
	item = frappe.qb.DocType(ITEM_DOCTYPE)
	docshare = frappe.qb.DocType("DocShare")

	query = (
		frappe.qb.from_(item)
		.join(tar)
		.on((item.parent == tar.name) & (item.parenttype == TAR_DOCTYPE) & (item.parentfield == ITEM_FIELD))
		.left_join(docshare)
		.on(docshare.name == item.granted_docshare)
		.select(
			tar.name.as_("tar"),
			item.name.as_("item"),
			item.granted_docshare,
			docshare.name.as_("docshare"),
			docshare.user,
			docshare.share_doctype,
			docshare.share_name,
			docshare.write,
			docshare.submit,
			docshare.share,
		)
		.where(item.granted_docshare.isnotnull())
		.where(item.granted_docshare != "")
	)
	if users:
		query = query.where(docshare.user.isin(users))

	return query.run(as_dict=True)


SYNC_LOCK = "temporary_access_request_sync"
SYNC_LOCK_TIMEOUT = 300  # seconds the lock lives if a worker dies holding it
SYNC_LOCK_WAIT = 60  # seconds a sync waits for another one to finish


def sync_temporary_access(users: list | None = None, serialize: bool = True) -> dict:
	"""Create and remove the DocShares so they match the live TARs. Safe to run any number of times.

	With users, only those users are reconciled; without, everyone is. Returns counts for logging and tests.

	The TAR event job and the 5-minute cron can run at the same moment. Run unserialized, both would
	see no share, both would insert one, and only one would be recorded, so the other would never be
	revoked. With serialize (the default) each run holds a site-wide Redis lock and commits before
	releasing it, so the next run sees the shares this one created. If the lock cannot be taken in
	time, the run is skipped: the next cron run reconciles everything anyway.

	serialize=False is for TAR on_trash only: it runs inside the user's delete, must not commit it,
	and so only revokes (a revoke cannot create a duplicate). Any grant waits for the next locked run."""
	if isinstance(users, str):
		users = frappe.parse_json(users) if users.startswith("[") else [users]

	if not serialize:
		return _sync(users, revoke_only=True)

	lock = frappe.cache.lock(
		frappe.cache.make_key(SYNC_LOCK), timeout=SYNC_LOCK_TIMEOUT, blocking_timeout=SYNC_LOCK_WAIT
	)
	if not lock.acquire():
		return {"granted": 0, "revoked": 0, "skipped": True}
	try:
		result = _sync(users)
		if not frappe.flags.in_test:
			# Required: the shares must be committed before the lock is released, or the next run
			# (cron or TAR event job) would not see them and would insert a duplicate DocShare.
			frappe.db.commit()  # nosemgrep
		return result
	finally:
		try:
			lock.release()
		except Exception:
			pass  # expired while running; nothing left to release


def _sync(users: list | None, revoke_only: bool = False) -> dict:
	try:
		live_grants = get_live_grants(users)
	except Exception as e:
		if frappe.db.is_table_missing(e):
			return {"granted": 0, "revoked": 0}  # site not migrated yet
		raise

	desired = {}
	for row in live_grants:
		desired.setdefault((row.user, row.document_type, row.document_name), []).append(row)

	recorded = {}
	for row in get_recorded_grants(users):
		if not row.docshare:
			# The share is gone (unshared by hand or the document was deleted): forget it.
			_set_item_docshare(row.item, None)
			continue
		recorded.setdefault((row.user, row.share_doctype, row.share_name), []).append(row)

	granted = revoked = 0

	for key, rows in recorded.items():
		if key in desired:
			continue
		_revoke(rows)
		revoked += 1

	for key, rows in desired.items():
		if revoke_only:
			break
		if key in recorded:
			# Already shared by this module. Record it on any other live TAR that covers the same
			# document, so the share survives until the last of them ends.
			docshare_name = recorded[key][0].docshare
			for row in rows:
				if not row.granted_docshare:
					_set_item_docshare(row.item, docshare_name)
			continue

		if _grant(key, rows):
			granted += 1

	if granted or revoked:
		clear_grant_cache()

	return {"granted": granted, "revoked": revoked}


def sync_all_temporary_access():
	"""Scheduled job: reconcile every user. Catches approvals and expiries that fired no event."""
	sync_temporary_access()


def enqueue_sync(users: list):
	users = [user for user in users if user]
	if not users:
		return
	frappe.enqueue(
		"one_fm.one_fm.doctype.temporary_access_request.access.sync_temporary_access",
		queue="short",
		users=users,
		enqueue_after_commit=True,
	)


def _grant(key: tuple, rows: list) -> bool:
	user, doctype, docname = key

	if frappe.db.exists("DocShare", {"user": user, "share_doctype": doctype, "share_name": docname, "everyone": 0}):
		# Shared by a person already: the user has access, and that share is not ours to manage.
		return False

	if not frappe.db.exists(doctype, docname):
		return False

	docshare = frappe.get_doc(
		{
			"doctype": "DocShare",
			"user": user,
			"share_doctype": doctype,
			"share_name": docname,
			"read": 1,
			"write": 0,
			"submit": 0,
			"share": 0,
			"everyone": 0,
			"notify_by_email": 0,
		}
	)
	docshare.flags.ignore_share_permission = True
	docshare.insert(ignore_permissions=True)

	for row in rows:
		_set_item_docshare(row.item, docshare.name)

	return True


def _revoke(rows: list):
	docshare = rows[0]
	for row in rows:
		_set_item_docshare(row.item, None)

	if docshare.write or docshare.submit or docshare.share:
		# Someone gave this share more rights by hand. Leave it to them.
		return

	try:
		frappe.delete_doc(
			"DocShare",
			docshare.docshare,
			ignore_permissions=True,
			flags=frappe._dict(ignore_share_permission=True),
		)
	except frappe.DoesNotExistError:
		# The shared document itself is gone, so DocShare.on_trash cannot load it.
		frappe.db.delete("DocShare", {"name": docshare.docshare})


def _set_item_docshare(item: str, docshare: str | None):
	frappe.db.set_value(ITEM_DOCTYPE, item, "granted_docshare", docshare, update_modified=False)


# Grant lookup for the print and audit hooks. These run on every print and form load site-wide,
# so a user with no TAR grant must cost one cached dictionary lookup and nothing else.


def get_grant_map() -> dict:
	"""{user: {"<doctype>::<name>": "<TAR name>"}} for every DocShare this module currently holds.

	Cleared whenever a sync changes a share, and rebuilt at least every CACHE_TTL seconds, so a
	change no sync sees (such as renaming a shared document) is picked up within that time. The age
	is kept inside the cached value rather than as a Redis expiry, so the value stays in Frappe's
	per-request cache and a page that runs these hooks many times still reads Redis once."""
	cached = frappe.cache.get_value(CACHE_KEY)
	if isinstance(cached, dict) and time.time() - cached.get("built_at", 0) < CACHE_TTL:
		return cached["grants"]

	try:
		grant_map = _build_grant_map()
	except Exception as e:
		# The "*" hooks call this on every form load and print. If the TAR tables do not exist yet
		# (code deployed before migrate finished), behave as if nobody has a grant instead of failing
		# every page. Not cached, so it starts working as soon as the tables exist.
		if frappe.db.is_table_missing(e):
			return {}
		raise

	frappe.cache.set_value(CACHE_KEY, {"built_at": time.time(), "grants": grant_map})
	return grant_map


def _build_grant_map() -> dict:
	grant_map = {}
	for row in get_recorded_grants():
		if row.docshare:
			grant_map.setdefault(row.user, {})[f"{row.share_doctype}::{row.share_name}"] = row.tar
	return grant_map


def clear_grant_cache():
	frappe.cache.delete_value(CACHE_KEY)


def get_granting_tar(doc) -> str | None:
	"""The TAR whose DocShare gives the session user access to doc, if any."""
	user = frappe.session.user
	if user in ("Administrator", "Guest") or not getattr(doc, "name", None):
		return None
	user_grants = get_grant_map().get(user)
	if not user_grants:
		return None
	return user_grants.get(f"{doc.doctype}::{doc.name}")


def has_access_without_tar(doc, ptype: str) -> bool:
	return bool(has_permission(doc.doctype, ptype, doc, raise_exception=False, ignore_share_permissions=True))


def deny_print_through_tar(doc, method=None, *args, **kwargs):
	"""doc_events["*"]["before_print"]: a TAR grants read, select and report, not print.

	Frappe lets anyone who can read a document print it, so without this a TAR share would allow
	printing. Users who can read or print the document on their own are not affected."""
	if not get_granting_tar(doc):
		return
	if has_access_without_tar(doc, "read") or has_access_without_tar(doc, "print"):
		return
	frappe.throw(
		_("Your Temporary Access Request allows you to view {0} {1}, not to print it.").format(
			_(doc.doctype), frappe.bold(escape_html(doc.name))
		),
		frappe.PermissionError,
	)


def log_read_through_tar(doc, method=None, *args, **kwargs):
	"""doc_events["*"]["onload"]: write an Access Log naming the TAR when a form is opened only
	because of a TAR grant."""
	tar = get_granting_tar(doc)
	if not tar or has_access_without_tar(doc, "read"):
		return
	make_access_log(doctype=doc.doctype, document=doc.name, method=TAR_DOCTYPE, filters=tar)
