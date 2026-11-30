/* Attach Django CSRF token automatically to all HTMX non-GET requests. */
document.addEventListener("htmx:configRequest", function (event) {
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta) {
        event.detail.headers["X-CSRFToken"] = meta.getAttribute("content");
    }
});
