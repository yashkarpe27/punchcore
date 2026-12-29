import frappe
from erpnext.setup.doctype.employee.employee import get_holiday_list_for_employee
from frappe.utils import (
	add_days,
	flt,
	get_datetime,
	getdate,
	nowdate,
	time_diff_in_hours,
	to_timedelta,
)

MIN_OVERTIME_HOURS = 0.5


def run_daily_exception_scan():
	"""Scheduled daily entry point: scans yesterday's biometric check-ins."""
	yesterday = add_days(nowdate(), -1)
	return detect_attendance_exceptions(target_date=yesterday)


def detect_attendance_exceptions(target_date=None):
	"""
	Scans Employee Checkin logs for a given date and generates Draft
	Attendance Exception records for Missing Punch-Outs and Overtime.
	Idempotent: skips any (employee, attendance_date) that already has a
	non-cancelled exception.
	"""
	attendance_date = getdate(target_date or add_days(nowdate(), -1))
	day_start = get_datetime(f"{attendance_date} 00:00:00")
	day_end = get_datetime(f"{attendance_date} 23:59:59")

	checkins = frappe.get_all(
		"Employee Checkin",
		filters={"time": ["between", [day_start, day_end]]},
		fields=["employee", "log_type", "time"],
		order_by="employee asc, time asc",
	)

	if not checkins:
		return {"date": str(attendance_date), "created": [], "skipped": 0}

	# Group punches by employee
	grouped = {}
	for row in checkins:
		grouped.setdefault(row.employee, []).append(row)

	created = []
	skipped = 0

	for employee, logs in grouped.items():
		# Idempotency check: skip if an active Draft or Submitted exception exists
		if frappe.db.exists(
			"Attendance Exception",
			{
				"employee": employee,
				"attendance_date": attendance_date,
				"docstatus": ["!=", 2],
			},
		):
			skipped += 1
			continue

		in_logs = [r.time for r in logs if r.log_type == "IN"]
		out_logs = [r.time for r in logs if r.log_type == "OUT"]

		if not in_logs:
			continue

		first_in = min(in_logs)
		valid_outs = [t for t in out_logs if t > first_in]
		last_out = max(valid_outs) if valid_outs else None

		shift_name = _get_active_shift(employee, attendance_date)
		expected_hours = _get_shift_duration_hours(shift_name)
		is_holiday = _is_employee_holiday(employee, shift_name, attendance_date)

		exception_type = None
		actual_hours = 0.0
		overtime_hours = 0.0
		multiplier = 2.0 if is_holiday else 1.5

		# Rule 1: Missing Punch-Out
		if not last_out:
			exception_type = "Missing Punch-Out"
		else:
			actual_hours = round(flt(time_diff_in_hours(last_out, first_in)), 2)

			# Rule 2: Holiday / Weekly Off Overtime
			if is_holiday and actual_hours >= MIN_OVERTIME_HOURS:
				exception_type = "Holiday Overtime"
				overtime_hours = actual_hours
				multiplier = 2.0

			# Rule 3: Weekday Overtime beyond scheduled shift hours
			elif not is_holiday and (actual_hours - expected_hours) >= MIN_OVERTIME_HOURS:
				exception_type = "Weekday Overtime"
				overtime_hours = round(actual_hours - expected_hours, 2)
				multiplier = 1.5

		if not exception_type:
			continue

		doc = frappe.get_doc(
			{
				"doctype": "Attendance Exception",
				"employee": employee,
				"attendance_date": attendance_date,
				"shift": shift_name,
				"exception_type": exception_type,
				"status": "Pending HR Review",
				"first_in": first_in,
				"last_out": last_out,
				"actual_hours": actual_hours,
				"overtime_hours": overtime_hours,
				"overtime_multiplier": multiplier,
			}
		)
		doc.insert(ignore_permissions=True)
		created.append(doc.name)

	if not frappe.flags.in_test:
		frappe.db.commit()
	return {"date": str(attendance_date), "created": created, "skipped": skipped}


def _get_active_shift(employee, attendance_date):
	"""Resolves active submitted Shift Assignment first, then Employee default_shift."""
	assignment = frappe.db.sql(
		"""
		SELECT shift_type
		FROM `tabShift Assignment`
		WHERE employee = %s
			AND docstatus = 1
			AND status = 'Active'
			AND start_date <= %s
			AND (end_date IS NULL OR end_date >= %s)
		ORDER BY start_date DESC
		LIMIT 1
		""",
		(employee, attendance_date, attendance_date),
		as_dict=True,
	)
	if assignment:
		return assignment[0].shift_type

	return frappe.db.get_value("Employee", employee, "default_shift")


def _get_shift_duration_hours(shift_name):
	"""Calculates scheduled shift length in hours (handles overnight shifts too)."""
	if not shift_name:
		return 8.0

	shift = frappe.db.get_value("Shift Type", shift_name, ["start_time", "end_time"], as_dict=True)
	if not shift or shift.start_time is None or shift.end_time is None:
		return 8.0

	start_td = to_timedelta(shift.start_time)
	end_td = to_timedelta(shift.end_time)
	diff_seconds = (end_td - start_td).total_seconds()
	if diff_seconds <= 0:
		diff_seconds += 86400  # Overnight shift crosses midnight

	return round(diff_seconds / 3600.0, 2)


def _is_employee_holiday(employee, shift_name, attendance_date):
	"""Checks v16 Holiday List Assignment via Frappe HR API, with Shift fallback."""
	holiday_list = None
	try:
		holiday_list = get_holiday_list_for_employee(
			employee, raise_exception=False, as_on=attendance_date
		)
	except TypeError:
		holiday_list = get_holiday_list_for_employee(employee, raise_exception=False)

	if not holiday_list and shift_name:
		holiday_list = frappe.db.get_value("Shift Type", shift_name, "holiday_list")

	if not holiday_list:
		return False

	return bool(
		frappe.db.exists(
			"Holiday", {"parent": holiday_list, "holiday_date": attendance_date}
		)
	)
