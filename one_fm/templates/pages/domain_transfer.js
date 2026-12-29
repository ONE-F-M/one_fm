frappe.ready(function() {

    var curr_url = window.location.href
    if (curr_url.startsWith('http://one-fm')) {
        window.location.replace('/home');
    } else {
        window.location.replace('/login');
    }

});
