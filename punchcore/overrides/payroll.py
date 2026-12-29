import frappe
from frappe.utils import flt, getdate

OVERTIME_COMPONENT = "Overtime Pay"
STANDARD_MONTHLY_HOURS = 240.0  # 30 days * 8 hrs


def inject_overtime_pay(doc, method=None):
	"""
	Salary Slip `validate` hook.
	Calculates approved, unprocessed overtime within [start_date, end_date],
	injects/updates the Overtime Pay earning row, and recalculates totals.
	"""
	if not doc.employee or not doc.start_date or not doc.end_date:
		return

	if not frappe.db.exists("Salary Component", OVERTIME_COMPONENT):
		return

	# Remove any prior Overtime Pay row so repeated Draft saves stay idempotent
	had_overtime_row = any(
		row.salary_component == OVERTIME_COMPONENT for row in (doc.earnings or [])
	)
	doc.earnings = [
		row for row in (doc.earnings or []) if row.salary_component != OVERTIME_COMPONENT
	]

	exceptions = _get_payable_exceptions(
		employee=doc.employee,
		start_date=doc.start_date,
		end_date=doc.end_date,
		salary_slip_name=doc.name,
	)

	if not exceptions:
		if had_overtime_row:
			_recalculate_totals(doc)
		return

	base_salary = _get_employee_base_salary(doc)
	if not base_salary:
		return

	hourly_rate = flt(base_salary) / STANDARD_MONTHLY_HOURS
	total_overtime_pay = round(
		sum(
			flt(exc.overtime_hours) * flt(exc.overtime_multiplier) * hourly_rate
			for exc in exceptions
		),
		2,
	)

	if total_overtime_pay <= 0:
		if had_overtime_row:
			_recalculate_totals(doc)
		return

	component = frappe.db.get_value(
		"Salary Component",
		OVERTIME_COMPONENT,
		["salary_component_abbr", "is_tax_applicable"],
		as_dict=True,
	)

	doc.append(
		"earnings",
		{
			"salary_component": OVERTIME_COMPONENT,
			"abbr": (component.salary_component_abbr if component and component.salary_component_abbr else "OT"),
			"amount": total_overtime_pay,
			"default_amount": total_overtime_pay,
			"depends_on_payment_days": 0,
			"is_tax_applicable": component.is_tax_applicable if component else 1,
		},
	)

	_recalculate_totals(doc)


def mark_exceptions_processed(doc, method=None):
	"""
	Salary Slip `on_submit` hook.
	Locks included Attendance Exceptions to prevent double payout.
	"""
	has_overtime_payout = any(
		row.salary_component == OVERTIME_COMPONENT and flt(row.amount) > 0
		for row in (doc.earnings or [])
	)
	if not has_overtime_payout:
		return

	exceptions = _get_payable_exceptions(
		employee=doc.employee,
		start_date=doc.start_date,
		end_date=doc.end_date,
		salary_slip_name=doc.name,
	)

	for exc in exceptions:
		frappe.db.set_value(
			"Attendance Exception",
			exc.name,
			{
				"payroll_processed": 1,
				"linked_salary_slip": doc.name,
			},
		)


def release_processed_exceptions(doc, method=None):
	"""
	Salary Slip `on_cancel` hook.
	Unlocks Attendance Exceptions linked to a cancelled Salary Slip.
	"""
	linked_names = frappe.get_all(
		"Attendance Exception",
		filters={"linked_salary_slip": doc.name},
		pluck="name",
	)

	for name in linked_names:
		frappe.db.set_value(
			"Attendance Exception",
			name,
			{
				"payroll_processed": 0,
				"linked_salary_slip": None,
			},
		)


def _get_payable_exceptions(employee, start_date, end_date, salary_slip_name=None):
	rows = frappe.get_all(
		"Attendance Exception",
		filters={
			"employee": employee,
			"attendance_date": ["between", [getdate(start_date), getdate(end_date)]],
			"docstatus": 1,
			"status": "Approved",
			"overtime_hours": [">", 0],
		},
		fields=[
			"name",
			"attendance_date",
			"overtime_hours",
			"overtime_multiplier",
			"payroll_processed",
			"linked_salary_slip",
		],
	)
	return [
		row
		for row in rows
		if not row.payroll_processed
		or (salary_slip_name and row.linked_salary_slip == salary_slip_name)
	]


def _get_employee_base_salary(doc):
	ssa = frappe.get_all(
		"Salary Structure Assignment",
		filters={
			"employee": doc.employee,
			"docstatus": 1,
			"from_date": ["<=", getdate(doc.end_date)],
		},
		fields=["base"],
		order_by="from_date desc",
		limit=1,
	)
	if ssa and flt(ssa[0].base) > 0:
		return flt(ssa[0].base)

	for row in doc.earnings or []:
		if row.salary_component == "Basic" and flt(row.amount) > 0:
			return flt(row.amount)

	return 0.0


def _recalculate_totals(doc):
	if hasattr(doc, "set_totals"):
		doc.set_totals()
	if hasattr(doc, "compute_year_to_date"):
		doc.compute_year_to_date()
	if hasattr(doc, "compute_month_to_date"):
		doc.compute_month_to_date()
	if hasattr(doc, "compute_component_wise_year_to_date"):
		doc.compute_component_wise_year_to_date()
