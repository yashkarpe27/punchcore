import frappe
from frappe import _
from frappe.utils import flt, getdate

from punchcore.overrides.payroll import STANDARD_MONTHLY_HOURS


def execute(filters=None):
	filters = frappe._dict(filters or {})
	currency = frappe.defaults.get_global_default("currency") or "INR"

	columns = get_columns(currency)
	data = get_data(filters)
	chart = get_chart_data(data)
	report_summary = get_report_summary(data, currency)

	return columns, data, None, chart, report_summary


def get_columns(currency):
	return [
		{
			"fieldname": "name",
			"label": _("Exception ID"),
			"fieldtype": "Link",
			"options": "Attendance Exception",
			"width": 170,
		},
		{
			"fieldname": "attendance_date",
			"label": _("Date"),
			"fieldtype": "Date",
			"width": 105,
		},
		{
			"fieldname": "employee",
			"label": _("Employee"),
			"fieldtype": "Link",
			"options": "Employee",
			"width": 130,
		},
		{
			"fieldname": "employee_name",
			"label": _("Employee Name"),
			"fieldtype": "Data",
			"width": 145,
		},
		{
			"fieldname": "exception_type",
			"label": _("Exception Type"),
			"fieldtype": "Data",
			"width": 145,
		},
		{
			"fieldname": "status",
			"label": _("Status"),
			"fieldtype": "Data",
			"width": 140,
		},
		{
			"fieldname": "actual_hours",
			"label": _("Actual Hrs"),
			"fieldtype": "Float",
			"precision": 2,
			"width": 95,
		},
		{
			"fieldname": "overtime_hours",
			"label": _("OT Hrs"),
			"fieldtype": "Float",
			"precision": 2,
			"width": 85,
		},
		{
			"fieldname": "overtime_multiplier",
			"label": _("Multiplier"),
			"fieldtype": "Float",
			"precision": 1,
			"width": 90,
		},
		{
			"fieldname": "overtime_amount",
			"label": _("OT Payout ({0})").format(currency),
			"fieldtype": "Currency",
			"options": "currency",
			"width": 135,
		},
		{
			"fieldname": "payroll_processed",
			"label": _("Processed"),
			"fieldtype": "Check",
			"width": 90,
		},
		{
			"fieldname": "linked_salary_slip",
			"label": _("Salary Slip"),
			"fieldtype": "Link",
			"options": "Salary Slip",
			"width": 185,
		},
	]


def get_data(filters):
	query_filters = {"docstatus": ["!=", 2]}

	from_date = filters.get("from_date")
	to_date = filters.get("to_date")
	if from_date and to_date:
		query_filters["attendance_date"] = ["between", [getdate(from_date), getdate(to_date)]]
	elif from_date:
		query_filters["attendance_date"] = [">=", getdate(from_date)]
	elif to_date:
		query_filters["attendance_date"] = ["<=", getdate(to_date)]

	for field in ("employee", "exception_type", "status"):
		if filters.get(field):
			query_filters[field] = filters.get(field)

	if filters.get("payroll_status") == "Processed":
		query_filters["payroll_processed"] = 1
	elif filters.get("payroll_status") == "Unprocessed":
		query_filters["payroll_processed"] = 0

	rows = frappe.get_all(
		"Attendance Exception",
		filters=query_filters,
		fields=[
			"name",
			"attendance_date",
			"employee",
			"employee_name",
			"exception_type",
			"status",
			"actual_hours",
			"overtime_hours",
			"overtime_multiplier",
			"payroll_processed",
			"linked_salary_slip",
		],
		order_by="attendance_date desc, employee asc",
	)

	base_cache = {}
	for row in rows:
		ot_hours = flt(row.overtime_hours)
		if ot_hours > 0 and row.status != "Rejected":
			cache_key = (row.employee, row.attendance_date)
			if cache_key not in base_cache:
				base_cache[cache_key] = _get_base_salary_as_on(row.employee, row.attendance_date)

			hourly_rate = flt(base_cache[cache_key]) / STANDARD_MONTHLY_HOURS
			row["overtime_amount"] = round(
				ot_hours * flt(row.overtime_multiplier) * hourly_rate, 2
			)
		else:
			row["overtime_amount"] = 0.0

	return rows


def _get_base_salary_as_on(employee, attendance_date):
	ssa = frappe.get_all(
		"Salary Structure Assignment",
		filters={
			"employee": employee,
			"docstatus": 1,
			"from_date": ["<=", getdate(attendance_date)],
		},
		fields=["base"],
		order_by="from_date desc",
		limit=1,
	)
	return flt(ssa[0].base) if ssa else 0.0


def get_chart_data(data):
	categories = ["Holiday Overtime", "Weekday Overtime", "Missing Punch-Out"]
	counts = {cat: 0 for cat in categories}
	ot_hours = {cat: 0.0 for cat in categories}

	for row in data:
		cat = row.get("exception_type")
		if cat in counts:
			counts[cat] += 1
			ot_hours[cat] = round(ot_hours[cat] + flt(row.get("overtime_hours")), 2)

	return {
		"data": {
			"labels": categories,
			"datasets": [
				{"name": _("Exception Count"), "values": [counts[c] for c in categories]},
				{"name": _("Overtime Hours"), "values": [ot_hours[c] for c in categories]},
			],
		},
		"type": "bar",
		"colors": ["#5e64ff", "#29cd42"],
	}


def get_report_summary(data, currency):
	total_exceptions = len(data)
	pending_count = sum(1 for row in data if row.get("status") == "Pending HR Review")
	approved_ot_hours = round(
		sum(
			flt(row.get("overtime_hours"))
			for row in data
			if row.get("status") == "Approved"
		),
		2,
	)
	total_payout = round(
		sum(
			flt(row.get("overtime_amount"))
			for row in data
			if row.get("status") == "Approved"
		),
		2,
	)

	return [
		{
			"value": total_exceptions,
			"label": _("Total Exceptions"),
			"datatype": "Int",
			"indicator": "Blue",
		},
		{
			"value": pending_count,
			"label": _("Pending HR Review"),
			"datatype": "Int",
			"indicator": "Orange" if pending_count else "Green",
		},
		{
			"value": approved_ot_hours,
			"label": _("Approved OT Hours"),
			"datatype": "Float",
			"indicator": "Green",
		},
		{
			"value": total_payout,
			"label": _("Approved OT Payout"),
			"datatype": "Currency",
			"currency": currency,
			"indicator": "Green",
		},
	]
