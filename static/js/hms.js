/* Attach Django CSRF token automatically to all HTMX non-GET requests. */
document.addEventListener("htmx:configRequest", function (event) {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta) {
        event.detail.headers["X-CSRFToken"] = meta.getAttribute("content");
    }
});

/* CSP-safe handlers for print buttons and destructive action confirmations. */
document.addEventListener("click", function (event) {
    var printBtn = event.target.closest(".js-print-btn");
    if (printBtn) {
        event.preventDefault();
        window.print();
    }
});

document.addEventListener("submit", function (event) {
    var form = event.target;
    var msg = form.getAttribute("data-confirm-message");
    if (msg && !window.confirm(msg)) {
        event.preventDefault();
    }
});
