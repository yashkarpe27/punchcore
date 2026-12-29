frappe.ui.form.on("Attendance Exception", {
	refresh(frm) {
		// Make Last Out visually mandatory for Missing Punch-Out drafts
		frm.toggle_reqd(
			"last_out",
			frm.doc.exception_type === "Missing Punch-Out" && frm.doc.status === "Approved"
		);

		// Quick HR action buttons on saved Drafts
		if (frm.doc.docstatus === 0 && !frm.is_new()) {
			frm.add_custom_button(__("Approve & Submit"), () => {
				frm.set_value("status", "Approved").then(() => frm.save("Submit"));
			}, __("HR Actions"));

			frm.add_custom_button(__("Reject & Submit"), () => {
				frm.set_value("status", "Rejected").then(() => frm.save("Submit"));
			}, __("HR Actions"));
		}
	},

	status(frm) {
		frm.toggle_reqd(
			"last_out",
			frm.doc.exception_type === "Missing Punch-Out" && frm.doc.status === "Approved"
		);
	},
});
