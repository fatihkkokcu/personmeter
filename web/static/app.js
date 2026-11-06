// Personmeter UI behaviour: theme toggle and mobile navigation.
// The theme is applied before first paint by an inline script in the layout; this file only
// handles user interaction, so it is loaded with `defer` and never blocks rendering.
(function () {
    'use strict';

    const root = document.documentElement;

    document.addEventListener('click', (event) => {
        const themeToggle = event.target.closest('[data-theme-toggle]');
        if (themeToggle) {
            const next = root.dataset.theme === 'dark' ? 'light' : 'dark';
            root.dataset.theme = next;
            try { localStorage.setItem('theme', next); } catch (_) { /* private mode */ }
            return;
        }

        const navToggle = event.target.closest('[data-nav-toggle]');
        if (navToggle) {
            const header = navToggle.closest('[data-nav]');
            const open = header.toggleAttribute('data-nav-open');
            navToggle.setAttribute('aria-expanded', String(open));
        }
    });
})();
