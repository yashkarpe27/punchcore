# Copyright (c) 2026, Yash Karpe and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import flt, get_datetime, time_diff_in_hours

from punchcore.tasks.attendance import _get_shift_duration_hours, _is_employee_holiday


class AttendanceException(Document):
	def validate(self):
		self.validate_duplicate()
		self.recalculate_hours()
		self.validate_overtime_values()

	def validate_duplicate(self):
		existing = frappe.db.exists(
			"Attendance Exception",
			{
				"employee": self.employee,
				"attendance_date": self.attendance_date,
				"docstatus": ["!=", 2],
				"name": ["!=", self.name],
			},
		)
		if existing:
			frappe.throw(
				f"An active Attendance Exception ({existing}) already exists for "
				f"{self.employee} on {self.attendance_date}."
			)

	def recalculate_hours(self):
		if not self.first_in or not self.last_out:
			return

		first_in = get_datetime(self.first_in)
		last_out = get_datetime(self.last_out)

		if last_out <= first_in:
			frappe.throw("Last Out timestamp must be strictly later than First In.")

		self.actual_hours = round(flt(time_diff_in_hours(last_out, first_in)), 2)

		# Auto-compute overtime when HR fills a missing punch-out and hasn't manually overridden OT
		if self.has_value_changed("last_out") and not flt(self.overtime_hours):
			is_holiday = _is_employee_holiday(self.employee, self.shift, self.attendance_date)
			if is_holiday:
				self.overtime_hours = self.actual_hours
				self.overtime_multiplier = 2.0
			else:
				expected = _get_shift_duration_hours(self.shift)
				self.overtime_hours = max(0.0, round(self.actual_hours - expected, 2))

	def validate_overtime_values(self):
		if flt(self.overtime_hours) < 0:
			frappe.throw("Overtime Hours cannot be negative.")
		if flt(self.overtime_multiplier) <= 0:
			frappe.throw("Overtime Multiplier must be greater than 0.")

	def before_submit(self):
		if self.status == "Pending HR Review":
			frappe.throw("Set Status to 'Approved' or 'Rejected' before submitting.")

		if (
			self.exception_type == "Missing Punch-Out"
			and self.status == "Approved"
			and not self.last_out
		):
			frappe.throw(
				"Enter the corrected Last Out timestamp before approving a Missing Punch-Out."
			)

	def on_submit(self):
		# Close the loop: write the HR-verified OUT punch back into Employee Checkin
		if (
			self.exception_type == "Missing Punch-Out"
			and self.status == "Approved"
			and self.last_out
		):
			out_time = get_datetime(self.last_out)
			if not frappe.db.exists(
				"Employee Checkin", {"employee": self.employee, "time": out_time}
			):
				device_id = frappe.db.get_value(
					"Employee", self.employee, "attendance_device_id"
				)
				frappe.get_doc(
					{
						"doctype": "Employee Checkin",
						"employee": self.employee,
						"time": out_time,
						"log_type": "OUT",
						"device_id": device_id or "HR-MANUAL",
					}
				).insert(ignore_permissions=True)