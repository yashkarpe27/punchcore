frappe.query_reports["Attendance Exception Summary"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.month_start(),
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.month_end(),
		},
		{
			fieldname: "employee",
			label: __("Employee"),
			fieldtype: "Link",
			options: "Employee",
		},
		{
			fieldname: "exception_type",
			label: __("Exception Type"),
			fieldtype: "Select",
			options: "\nMissing Punch-Out\nHoliday Overtime\nWeekday Overtime",
		},
		{
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: "\nPending HR Review\nApproved\nRejected",
		},
		{
			fieldname: "payroll_status",
			label: __("Payroll Status"),
			fieldtype: "Select",
			options: "\nProcessed\nUnprocessed",
		},
	],

	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);

		if (column.fieldname === "status" && data) {
			const color_map = {
				"Approved": "green",
				"Pending HR Review": "orange",
				"Rejected": "red",
			};
			const color = color_map[data.status] || "gray";
			return `<span class="indicator-pill ${color}">${data.status}</span>`;
		}

		return value;
	},
};
