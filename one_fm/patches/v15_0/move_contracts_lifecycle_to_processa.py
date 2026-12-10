from one_fm.grd.processa import retire_workflow


def execute():
	retire_workflow(
		"Contracts",
		"Contracts",
		["Assigning Sales Manager", "Assign to Legal Manager", "Assigning Finance Manager", "Assign to Operations Admin"],
	)
