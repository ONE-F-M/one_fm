from one_fm.grd.processa import retire_workflow

# The Employee Resignation Lifecycle map drives every state change and assigns every task.
ASSIGNMENT_RULES = (
	"Employee Resignation - Pending Line Manager",
	"Employee Resignation - Pending Supervisor",
	"Employee Resignation - Pending T4 Admin",
	"Employee Resignation - Pending Janitorial Head Supervisor",
	"Employee Resignation - Pending Security Manager",
	"Employee Resignation - Pending Project Manager",
	"Employee Resignation - Pending Operations Manager",
)


def execute():
	retire_workflow("Employee Resignation", "Employee Resignation", ASSIGNMENT_RULES)
