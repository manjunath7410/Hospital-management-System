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

/* Unified portal selector and accessible password visibility toggle on /login/ */
document.addEventListener("click", function (event) {
    var portalBtn = event.target.closest(".js-portal-option");
    if (portalBtn) {
        event.preventDefault();
        var portalCards = document.querySelectorAll(".js-portal-option");
        portalCards.forEach(function (card) {
            card.classList.remove("is-active");
            card.setAttribute("aria-pressed", "false");
        });
        portalBtn.classList.add("is-active");
        portalBtn.setAttribute("aria-pressed", "true");

        var titleEl = document.getElementById("js-portal-banner-title");
        var textEl = document.getElementById("js-portal-banner-text");
        if (titleEl && portalBtn.dataset.portalTitle) {
            titleEl.textContent = portalBtn.dataset.portalTitle;
        }
        if (textEl && portalBtn.dataset.portalDescription) {
            textEl.textContent = portalBtn.dataset.portalDescription;
        }

        var emailInput = document.getElementById("id_email");
        if (emailInput) {
            emailInput.focus();
        }
        return;
    }

    var togglePwBtn = event.target.closest(".js-toggle-password");
    if (togglePwBtn) {
        event.preventDefault();
        var targetId = togglePwBtn.getAttribute("data-target-input") || "id_password";
        var input = document.getElementById(targetId);
        if (input) {
            var show = input.getAttribute("type") === "password";
            input.setAttribute("type", show ? "text" : "password");
            togglePwBtn.setAttribute("aria-pressed", show ? "true" : "false");
            togglePwBtn.textContent = show ? "Hide" : "Show";
        }
    }
});
