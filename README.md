# PunchCore — Biometric Attendance, Exception Engine & Payroll Automation for Frappe HR

PunchCore is a custom **Frappe Framework v16 / ERPNext / Frappe HR** application that automates the end-to-end pipeline from raw biometric terminal check-ins to HR exception governance and `Salary Slip` overtime payouts—without modifying core HRMS source files.

---

## Architecture Overview

```mermaid
flowchart LR
    A["Biometric Terminal / Middleware"] -->|"POST + Token Auth"| B["punchcore.api.biometric.ingest_punches"]
    B -->|"frappe.enqueue (short queue)"| C["Redis / RQ Worker"]
    C -->|"Idempotent Insert"| D["Employee Checkin"]
    C -->|"Unmapped / Invalid Payload"| E["Error Log"]
    D -->|"Daily Scheduler (hooks.py)"| F["Exception Detection Engine"]
    F -->|"Creates Drafts"| G["Attendance Exception"]
    G -->|"HR Approves Missing OUT"| D
    G -->|"Approved & Unprocessed"| H["Salary Slip doc_events"]
    H -->|"validate: Inject Overtime Pay"| I["Salary Slip"]
    H -->|"on_submit: Lock / on_cancel: Unlock"| G
```

---

## Core Engineering Highlights

| Module | Path | Key Design Decisions |
|---|---|---|
| **Async Biometric API** | `punchcore/api/biometric.py` | Token-authenticated `POST` endpoint offloads bursts to Redis (`enqueue_after_commit=True`), maps `attendance_device_id` to active `Employee` records, prevents duplicate retries, and isolates bad records in `Error Log`. |
| **Exception Engine & Cron** | `punchcore/tasks/attendance.py` | Daily scheduled job evaluates check-ins against active `Shift Assignment` and Frappe HR v16 `Holiday List Assignment` to flag **Missing Punch-Out**, **Holiday Overtime (`2.0x`)**, and **Weekday Overtime (`1.5x`)** idempotently. |
| **HR Governance Workflow** | `punchcore/punchcore/doctype/attendance_exception/` | Submittable DocType with server-side validation, quick HR action buttons, automatic hour recalculation, and `on_submit` writeback of verified `OUT` punches into `Employee Checkin`. |
| **Non-Invasive Payroll Hooks** | `punchcore/overrides/payroll.py` | Uses `doc_events` on `Salary Slip` to calculate `hourly_rate = base / 240`, inject `Overtime Pay` on `validate`, lock paid exceptions on `on_submit` (double-pay protection), and unlock on `on_cancel`. |
| **Analytics & Test Suite** | `punchcore/punchcore/report/` & `test_attendance_exception.py` | Script Report with KPI summary cards, bar chart, and payroll filters—backed by 4 savepoint-isolated `IntegrationTestCase` tests. |

---

## Screenshots

### Attendance Exception Summary (Script Report)
![Attendance Exception Summary](docs/images/exception-summary-report.png)

### Dynamic Overtime Injection on Salary Slip
![Salary Slip Overtime Injection](docs/images/salary-slip-overtime.png)

---

## Installation & Setup (Frappe v16)

**Prerequisites:** Frappe `version-16`, ERPNext `version-16`, and Frappe HR (`hrms` `version-16`) installed on your bench.

```bash
bench get-app [https://github.com/yashkarpe27/punchcore.git](https://github.com/yashkarpe27/punchcore.git) --branch version-16
bench --site <your-site> install-app punchcore
bench --site <your-site> migrate
bench --site <your-site> clear-cache
```

### Required Master Data
1. Map `Attendance Device ID` on active `Employee` records and assign a `Shift Type` + `Holiday List`.
2. Create an earning `Salary Component` named **`Overtime Pay`** (uncheck **Depends on Payment Days** and map a Salary expense account).
3. Submit a `Salary Structure` and `Salary Structure Assignment` with a monthly `Base` amount.

---

## Usage Examples

### 1. Ingest Biometric Punches via REST API
Generate API keys for an authorized user in Desk (`User → API Access`), then push a punch batch:

```bash
curl -X POST "http://<your-site>:8001/api/method/punchcore.api.biometric.ingest_punches" \
  -H "Authorization: token <API_KEY>:<API_SECRET>" \
  -H "Content-Type: application/json" \
  -d '{
    "logs": [
      {"device_id": "101", "timestamp": "2026-12-15 10:00:00", "log_type": "IN"},
      {"device_id": "101", "timestamp": "2026-12-15 15:00:00", "log_type": "OUT"},
      {"device_id": "101", "timestamp": "2026-12-16 09:00:00", "log_type": "IN"},
      {"device_id": "101", "timestamp": "2026-12-16 20:30:00", "log_type": "OUT"},
      {"device_id": "102", "timestamp": "2026-12-16 09:05:00", "log_type": "IN"}
    ]
  }'
```

### 2. Trigger the Exception Scanner Manually
```bash
bench --site <your-site> execute punchcore.tasks.attendance.detect_attendance_exceptions --kwargs '{"target_date": "2026-12-16"}'
```

### 3. Run the Integration Test Suite
```bash
bench --site <your-site> set-config allow_tests 1
bench --site <your-site> run-tests --module punchcore.punchcore.doctype.attendance_exception.test_attendance_exception
```

---

## License
MIT
