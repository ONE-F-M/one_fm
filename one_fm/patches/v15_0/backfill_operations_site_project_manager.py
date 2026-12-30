import frappe


def execute():
	"""
	WI-005674 / HD 1973289: Operations Site now carries project_manager and
	project_manager_name, fetched from its Project and kept in sync by
	update_project_manager_name on Project update. Fill them for every existing
	site that has a project. Sites whose Project has no manager stay empty.
	modified/modified_by are left untouched on purpose.
	"""
	if not frappe.db.has_column("Operations Site", "project_manager"):
		return

	Site = frappe.qb.DocType("Operations Site")
	Project = frappe.qb.DocType("Project")

	# A joined UPDATE is not used: pypika leaves the SET columns unqualified and
	# MariaDB rejects them as ambiguous, since both tables have project_manager.
	# The name is taken from Employee: Project.project_manager_name is stale on some
	# projects (a fetch_from that never refreshed after an employee rename).
	Employee = frappe.qb.DocType("Employee")
	projects = (
		frappe.qb.from_(Project)
		.join(Employee)
		.on(Employee.name == Project.project_manager)
		.select(Project.name, Project.project_manager, Employee.employee_name.as_("project_manager_name"))
		.where(Project.project_manager.isnotnull())
		.where(Project.project_manager != "")
	).run(as_dict=True)

	for project in projects:
		(
			frappe.qb.update(Site)
			.set(Site.project_manager, project.project_manager)
			.set(Site.project_manager_name, project.project_manager_name)
			.where(Site.project == project.name)
		).run()
