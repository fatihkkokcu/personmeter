/* Personmeter shared UI behaviour: theme, page transitions, toasts, favorites. */
(function () {
    'use strict';

    const html = document.documentElement;
    const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

    /* ---------------------------------------------------------------- theme */

    function applyThemeIcon(theme) {
        document.querySelectorAll('[data-theme-icon]').forEach((icon) => {
            icon.classList.toggle('bi-sun', theme === 'dark');
            icon.classList.toggle('bi-moon-stars', theme !== 'dark');
        });
    }

    const themeToggle = document.getElementById('themeToggle');
    if (themeToggle) {
        themeToggle.addEventListener('click', () => {
            const next = html.getAttribute('data-bs-theme') === 'dark' ? 'light' : 'dark';
            html.setAttribute('data-bs-theme', next);
            localStorage.setItem('theme', next);
            applyThemeIcon(next);
        });
    }

    applyThemeIcon(html.getAttribute('data-bs-theme'));

    /* ------------------------------------------------------ page transitions */

    function markPageReady() {
        document.body.classList.add('page-ready');
        document.body.classList.remove('page-leaving');
    }

    requestAnimationFrame(() => requestAnimationFrame(markPageReady));
    window.addEventListener('pageshow', markPageReady);

    function shouldAnimateLink(link, event) {
        if (!link || event.defaultPrevented) return false;
        if (prefersReducedMotion.matches) return false;
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return false;
        if (link.target && link.target !== '_self') return false;
        if (link.hasAttribute('download') || link.dataset.noTransition !== undefined) return false;
        if (link.hasAttribute('data-bs-toggle')) return false;

        const href = link.getAttribute('href');
        if (!href || href.startsWith('#') || href.startsWith('javascript:')) return false;
        if (link.origin !== window.location.origin) return false;
        if (link.href === window.location.href) return false;

        return true;
    }

    function startPageLeave(destination) {
        if (document.body.classList.contains('page-leaving')) return;
        document.body.classList.add('page-leaving');
        window.setTimeout(() => {
            window.location.href = destination;
        }, 130);
    }

    document.addEventListener('click', (event) => {
        const link = event.target.closest('a');
        if (!shouldAnimateLink(link, event)) return;
        event.preventDefault();
        startPageLeave(link.href);
    });

    document.addEventListener('submit', (event) => {
        if (prefersReducedMotion.matches) return;
        const form = event.target;
        if (!(form instanceof HTMLFormElement)) return;
        if ((form.method || 'get').toLowerCase() !== 'get') return;
        if (form.dataset.noTransition !== undefined) return;
        document.body.classList.add('page-leaving');
    });

    /* --------------------------------------------------------------- toasts */

    window.showToast = function showToast(message, type = 'success') {
        const container = document.querySelector('.toast-container');
        if (!container) return;

        const toast = document.createElement('div');
        toast.className = `toast align-items-center text-white bg-${type} border-0`;
        toast.setAttribute('role', 'alert');
        toast.setAttribute('aria-live', 'assertive');
        toast.setAttribute('aria-atomic', 'true');
        toast.innerHTML = `
            <div class="d-flex">
                <div class="toast-body">${message}</div>
                <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button>
            </div>
        `;

        container.appendChild(toast);
        const bsToast = new bootstrap.Toast(toast);
        bsToast.show();
        toast.addEventListener('hidden.bs.toast', () => toast.remove());
    };

    /* ------------------------------------------------------------ favorites */

    document.addEventListener('click', (event) => {
        const button = event.target.closest('.favorite-btn');
        if (!button) return;

        const personId = button.dataset.personId;
        const favoriteUrl = button.dataset.favoriteUrl;
        const csrfInput = document.querySelector('[name=csrfmiddlewaretoken]');
        if (!favoriteUrl || !csrfInput) return;

        fetch(favoriteUrl, {
            method: 'POST',
            headers: { 'X-CSRFToken': csrfInput.value },
            credentials: 'same-origin'
        })
            .then((response) => response.json())
            .then((data) => {
                document.querySelectorAll(`.favorite-btn[data-person-id="${personId}"]`).forEach((btn) => {
                    const icon = btn.querySelector('i');
                    const count = btn.querySelector('.favorite-count');
                    if (icon) {
                        icon.classList.toggle('bi-heart-fill', data.is_favorite);
                        icon.classList.toggle('bi-heart', !data.is_favorite);
                    }
                    btn.dataset.isFavorite = data.is_favorite ? 'true' : 'false';
                    if (count) count.textContent = data.total_favorites;
                });
                window.showToast(`${data.is_favorite ? 'Added to' : 'Removed from'} favorites`);
            })
            .catch(() => window.showToast('Error updating favorite status', 'danger'));
    });
})();
