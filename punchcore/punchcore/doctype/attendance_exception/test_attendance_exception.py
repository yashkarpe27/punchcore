import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt

from punchcore.api.biometric import process_biometric_batch
from punchcore.tasks.attendance import detect_attendance_exceptions

IGNORE_TEST_RECORD_DEPENDENCIES = ["Employee", "Shift Type", "Salary Slip"]

class TestAttendanceException(IntegrationTestCase):
	"""End-to-end integration tests for PunchCore's biometric, exception, and payroll pipeline."""

	# October 2026 dates (isolated from December demo records):
	# 2026-10-04 = Sunday (Holiday), 2026-10-05 = Monday, 2026-10-06 = Tuesday
	HOLIDAY_DATE = "2026-10-04"
	WEEKDAY_OT_DATE = "2026-10-05"
	MISSING_OUT_DATE = "2026-10-06"
	DEVICE_ID = "TEST-901"

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("punchcore_test")
		self.addCleanup(frappe.db.rollback, save_point="punchcore_test")
		
		self.company = (
			frappe.defaults.get_global_default("company")
			or frappe.db.get_value("Company", {}, "name")
		)
		self.shift_type = "General Shift"
		self.salary_structure = "Standard Monthly Structure"

		# Create isolated test Employee
		self.employee = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "PunchCore",
				"last_name": "TestEmp",
				"gender": "Male",
				"date_of_birth": "1995-01-15",
				"date_of_joining": "2026-01-01",
				"company": self.company,
				"status": "Active",
				"attendance_device_id": self.DEVICE_ID,
				"default_shift": self.shift_type,
			}
		).insert(ignore_permissions=True)

		# Active Shift Assignment
		frappe.get_doc(
			{
				"doctype": "Shift Assignment",
				"employee": self.employee.name,
				"company": self.company,
				"shift_type": self.shift_type,
				"start_date": "2026-10-01",
				"status": "Active",
			}
		).insert(ignore_permissions=True).submit()

		# Active Salary Structure Assignment (Base 48,000 => 200/hr at 240 hrs)
		frappe.get_doc(
			{
				"doctype": "Salary Structure Assignment",
				"employee": self.employee.name,
				"company": self.company,
				"salary_structure": self.salary_structure,
				"from_date": "2026-10-01",
				"base": 48000,
			}
		).insert(ignore_permissions=True).submit()

	def test_01_biometric_ingestion_idempotency_and_error_isolation(self):
		payload = [
			{"device_id": self.DEVICE_ID, "timestamp": f"{self.WEEKDAY_OT_DATE} 09:00:00", "log_type": "IN"},
			{"device_id": self.DEVICE_ID, "timestamp": f"{self.WEEKDAY_OT_DATE} 18:00:00", "log_type": "OUT"},
			{"device_id": "UNMAPPED-9999", "timestamp": f"{self.WEEKDAY_OT_DATE} 09:10:00", "log_type": "IN"},
		]

		first_run = process_biometric_batch(payload)
		self.assertEqual(first_run["inserted"], 2)
		self.assertEqual(first_run["skipped_duplicates"], 0)
		self.assertEqual(first_run["errors"], 1)

		# Re-sending the exact same batch must skip duplicates instead of double-inserting
		second_run = process_biometric_batch(payload[:2])
		self.assertEqual(second_run["inserted"], 0)
		self.assertEqual(second_run["skipped_duplicates"], 2)
		self.assertEqual(second_run["errors"], 0)

	def test_02_exception_detection_rules_and_idempotency(self):
		process_biometric_batch(
			[
				# Holiday Overtime: 5.0 hrs @ 2.0x
				{"device_id": self.DEVICE_ID, "timestamp": f"{self.HOLIDAY_DATE} 10:00:00", "log_type": "IN"},
				{"device_id": self.DEVICE_ID, "timestamp": f"{self.HOLIDAY_DATE} 15:00:00", "log_type": "OUT"},
				# Weekday Overtime: 11.5 hrs vs 9.0 hr shift => 2.5 hrs @ 1.5x
				{"device_id": self.DEVICE_ID, "timestamp": f"{self.WEEKDAY_OT_DATE} 09:00:00", "log_type": "IN"},
				{"device_id": self.DEVICE_ID, "timestamp": f"{self.WEEKDAY_OT_DATE} 20:30:00", "log_type": "OUT"},
				# Missing Punch-Out: IN only
				{"device_id": self.DEVICE_ID, "timestamp": f"{self.MISSING_OUT_DATE} 09:05:00", "log_type": "IN"},
			]
		)

		res_holiday = detect_attendance_exceptions(self.HOLIDAY_DATE)
		res_weekday = detect_attendance_exceptions(self.WEEKDAY_OT_DATE)
		res_missing = detect_attendance_exceptions(self.MISSING_OUT_DATE)

		self.assertEqual(len(res_holiday["created"]), 1)
		self.assertEqual(len(res_weekday["created"]), 1)
		self.assertEqual(len(res_missing["created"]), 1)

		holiday_doc = frappe.get_doc("Attendance Exception", res_holiday["created"][0])
		self.assertEqual(holiday_doc.exception_type, "Holiday Overtime")
		self.assertEqual(flt(holiday_doc.overtime_hours), 5.0)
		self.assertEqual(flt(holiday_doc.overtime_multiplier), 2.0)

		weekday_doc = frappe.get_doc("Attendance Exception", res_weekday["created"][0])
		self.assertEqual(weekday_doc.exception_type, "Weekday Overtime")
		self.assertEqual(flt(weekday_doc.overtime_hours), 2.5)
		self.assertEqual(flt(weekday_doc.overtime_multiplier), 1.5)

		missing_doc = frappe.get_doc("Attendance Exception", res_missing["created"][0])
		self.assertEqual(missing_doc.exception_type, "Missing Punch-Out")
		self.assertEqual(flt(missing_doc.overtime_hours), 0.0)

		# Scanner idempotency check
		res_repeat = detect_attendance_exceptions(self.WEEKDAY_OT_DATE)
		self.assertEqual(res_repeat["created"], [])
		self.assertGreaterEqual(res_repeat["skipped"], 1)

	def test_03_missing_punch_out_validation_and_checkin_writeback(self):
		process_biometric_batch(
			[{"device_id": self.DEVICE_ID, "timestamp": f"{self.MISSING_OUT_DATE} 09:05:00", "log_type": "IN"}]
		)
		res = detect_attendance_exceptions(self.MISSING_OUT_DATE)
		exc = frappe.get_doc("Attendance Exception", res["created"][0])

		# Approving without filling last_out must fail validation
		exc.status = "Approved"
		self.assertRaises(frappe.ValidationError, exc.submit)

		# Filling last_out and submitting must calculate hours and write back OUT checkin
		corrected_out = f"{self.MISSING_OUT_DATE} 18:05:00"
		exc.reload()
		exc.last_out = corrected_out
		exc.status = "Approved"
		exc.save()
		exc.submit()

		self.assertEqual(flt(exc.actual_hours), 9.0)
		self.assertTrue(
			frappe.db.exists(
				"Employee Checkin",
				{"employee": self.employee.name, "time": corrected_out, "log_type": "OUT"},
			)
		)

	def test_04_salary_slip_overtime_injection_lock_and_cancel_unlock(self):
		process_biometric_batch(
			[
				{"device_id": self.DEVICE_ID, "timestamp": f"{self.HOLIDAY_DATE} 10:00:00", "log_type": "IN"},
				{"device_id": self.DEVICE_ID, "timestamp": f"{self.HOLIDAY_DATE} 15:00:00", "log_type": "OUT"},
				{"device_id": self.DEVICE_ID, "timestamp": f"{self.WEEKDAY_OT_DATE} 09:00:00", "log_type": "IN"},
				{"device_id": self.DEVICE_ID, "timestamp": f"{self.WEEKDAY_OT_DATE} 20:30:00", "log_type": "OUT"},
			]
		)

		exc_names = (
			detect_attendance_exceptions(self.HOLIDAY_DATE)["created"]
			+ detect_attendance_exceptions(self.WEEKDAY_OT_DATE)["created"]
		)
		for name in exc_names:
			doc = frappe.get_doc("Attendance Exception", name)
			doc.status = "Approved"
			doc.save()
			doc.submit()

		# 1. Generate October 2026 Salary Slip and verify Overtime Pay injection
		slip = frappe.get_doc(
			{
				"doctype": "Salary Slip",
				"employee": self.employee.name,
				"company": self.company,
				"salary_structure": self.salary_structure,
				"payroll_frequency": "Monthly",
				"posting_date": "2026-10-31",
				"start_date": "2026-10-01",
				"end_date": "2026-10-31",
			}
		)
		slip.insert(ignore_permissions=True)

		ot_rows = [row for row in slip.earnings if row.salary_component == "Overtime Pay"]
		self.assertEqual(len(ot_rows), 1)
		self.assertEqual(flt(ot_rows[0].amount), 2750.0)
		self.assertEqual(flt(slip.gross_pay), 50750.0)

		# 2. Submit Salary Slip and verify double-pay lock on Attendance Exceptions
		slip.submit()
		for name in exc_names:
			exc_state = frappe.db.get_value(
				"Attendance Exception",
				name,
				["payroll_processed", "linked_salary_slip"],
				as_dict=True,
			)
			self.assertEqual(exc_state.payroll_processed, 1)
			self.assertEqual(exc_state.linked_salary_slip, slip.name)

		# 3. Cancel Salary Slip and verify exceptions unlock for future payroll runs
		slip.cancel()
		for name in exc_names:
			exc_state = frappe.db.get_value(
				"Attendance Exception",
				name,
				["payroll_processed", "linked_salary_slip"],
				as_dict=True,
			)
			self.assertEqual(exc_state.payroll_processed, 0)
			self.assertFalse(exc_state.linked_salary_slip)