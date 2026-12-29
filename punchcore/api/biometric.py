import frappe
from frappe.utils import get_datetime


@frappe.whitelist(methods=["POST"])
def ingest_punches(logs=None):
	"""
	REST API endpoint for biometric terminals / middleware.
	Validates payload format and offloads processing to Redis Queue.
	"""
	if isinstance(logs, str):
		logs = frappe.parse_json(logs)

	if not logs or not isinstance(logs, list):
		frappe.throw(
			"Invalid payload: 'logs' must be a non-empty JSON list.",
			frappe.ValidationError,
		)

	job = frappe.enqueue(
		method="punchcore.api.biometric.process_biometric_batch",
		queue="short",
		logs=logs,
		enqueue_after_commit=True,
	)

	return {
		"status": "queued",
		"records_received": len(logs),
		"job_id": job.id if job else None,
	}


def process_biometric_batch(logs):
	"""
	RQ background worker function.
	Maps attendance_device_id -> Employee, enforces idempotency,
	and inserts native Frappe HR Employee Checkin records.
	"""
	summary = {"inserted": 0, "skipped_duplicates": 0, "errors": 0}

	for entry in logs:
		try:
			device_id = str(entry.get("device_id", "")).strip()
			raw_time = entry.get("timestamp")
			log_type = str(entry.get("log_type", "")).strip().upper()

			if not device_id or not raw_time or log_type not in ("IN", "OUT"):
				raise ValueError(f"Missing or invalid fields in punch log: {entry}")

			punch_time = get_datetime(raw_time)

			employee = frappe.db.get_value(
				"Employee",
				{"attendance_device_id": device_id, "status": "Active"},
				"name",
			)
			if not employee:
				raise ValueError(
					f"No Active Employee mapped to Biometric Device ID: {device_id}"
				)

			# Idempotency: ignore duplicate retries from hardware
			if frappe.db.exists(
				"Employee Checkin", {"employee": employee, "time": punch_time}
			):
				summary["skipped_duplicates"] += 1
				continue

			checkin = frappe.get_doc(
				{
					"doctype": "Employee Checkin",
					"employee": employee,
					"time": punch_time,
					"log_type": log_type,
					"device_id": device_id,
				}
			)
			checkin.insert(ignore_permissions=True)
			summary["inserted"] += 1

		except Exception as e:
			summary["errors"] += 1
			frappe.log_error(
				title=f"Biometric Sync Error (Device ID: {entry.get('device_id')})",
				message=f"Payload: {entry}\nError: {e}\n\n{frappe.get_traceback()}",
			)

	return summary