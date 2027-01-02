frappe.ui.form.on('Attendance', {
	refresh: function(frm){
        frm.trigger('show_working_hours');
        frm.trigger('setup_attendance_correction');
	},
    status: function(frm){
        frm.trigger('show_working_hours');
    },
    show_working_hours: function(frm){
        if (['Present', 'Work From Home'].includes(frm.doc.status)){
            frm.toggle_display('working_hours', 1);
            frm.toggle_enable('working_hours', 1);
        } else {
            frm.toggle_display('working_hours', 0);
            frm.toggle_enable('working_hours', 1);
        }
    },
    setup_attendance_correction: function(frm){
        if (frm.doc.__onload?.can_correct){
            frm.add_custom_button(__('Attendance Correction'), function(){
                show_attendance_correction_dialog(frm);
            });
        }
    }
});

function show_attendance_correction_dialog(frm){
    let d = new frappe.ui.Dialog({
        title: __('Attendance Correction'),
        fields: [
            {
                fieldname: 'day_off_ot',
                fieldtype: 'Check',
                label: __('Day Off OT'),
                default: frm.doc.day_off_ot
            },
            {
                fieldname: 'reason',
                fieldtype: 'Small Text',
                label: __('Reason for Change'),
                reqd: 1,
                default: __('Correcting Roster Mistake')
            }
        ],
        primary_action_label: __('Submit'),
        primary_action: function(values){
            frappe.call({
                method: 'one_fm.overrides.attendance.apply_attendance_correction',
                args: {
                    attendance: frm.doc.name,
                    day_off_ot: values.day_off_ot ? 1 : 0,
                    reason: values.reason
                },
                freeze: true,
                freeze_message: __('Applying correction...'),
                callback: function(r){
                    if (r.message && r.message.success){
                        d.hide();
                        frappe.show_alert({
                            message: __('Attendance corrected successfully.'),
                            indicator: 'green'
                        });
                        frm.reload_doc();
                    }
                }
            });
        }
    });
    d.show();
}
