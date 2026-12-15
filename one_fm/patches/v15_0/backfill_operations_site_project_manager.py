import frappe


def execute():
	"""
	Operations Site now carries project_manager / project_manager_name, copied
	from its Project (kept in sync afterwards by update_project_manager_name).
	Fill them for every existing site that has a project. Sites whose Project has
	no manager are left empty. `modified`/`modified_by` are intentionally untouched.
	"""
	if not frappe.db.has_column("Operations Site", "project_manager"):
		return

	Project = frappe.qb.DocType("Project")
	Site = frappe.qb.DocType("Operations Site")

	projects = (
		frappe.qb.from_(Project)
		.select(Project.name, Project.project_manager, Project.project_manager_name)
		.where(Project.project_manager.isnotnull())
		.where(Project.project_manager != "")
	).run(as_dict=True)

	for project in projects:
		(
			frappe.qb.update(Site)
			.set(Site.project_manager, project.project_manager)
			.set(Site.project_manager_name, project.project_manager_name or "")
			.where(Site.project == project.name)
		).run()

	frappe.db.commit()
