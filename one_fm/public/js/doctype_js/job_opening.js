frappe.ui.form.on('Job Opening', {
  refresh(frm) {
    frm.set_query('agency', 'one_fm_active_willing_agency', function(doc) {
      return {
        filters: {
          'active': true
        }
      }
    });
    frm.set_query('one_fm_erf', function(doc) {
      return {
        filters: {
          'status': 'Accepted'
        }
      }
    });
  },
  publish: function(frm) {
    if(!frm.doc.publish && frm.doc.allow_easy_apply){
      frm.set_value('allow_easy_apply', false);
    }
  }
});
