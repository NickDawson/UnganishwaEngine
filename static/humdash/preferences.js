try {
    document.documentElement.classList.toggle('dark', localStorage.getItem('unganishwa-admin-theme') === 'dark');
} catch {}

document.addEventListener('DOMContentLoaded', () => {
    const theme = document.querySelector('[data-theme-toggle]');
    theme?.setAttribute('aria-pressed', String(document.documentElement.classList.contains('dark')));
    theme?.addEventListener('click', () => {
        const dark = document.documentElement.classList.toggle('dark');
        theme.setAttribute('aria-pressed', String(dark));
        try {
            localStorage.setItem('unganishwa-admin-theme', dark ? 'dark' : 'light');
        } catch {}
    });

    const sidebar = document.querySelector('#sidebar');
    const menu = document.querySelector('[data-nav-toggle]');
    const close = document.querySelector('[data-nav-close]');
    const backdrop = document.querySelector('[data-nav-backdrop]');
    const main = document.querySelector('.admin-main');
    if (sidebar && menu && close && backdrop && main) {
        const settings = sidebar.querySelector('.admin-settings');
        const revealActive = () => sidebar.querySelector('[aria-current="page"]')?.scrollIntoView({block: 'nearest'});
        if (settings) {
            try {
                if (sessionStorage.getItem('admin-settings-open') === 'yes') settings.open = true;
            } catch {}
            settings.addEventListener('toggle', () => {
                try { sessionStorage.setItem('admin-settings-open', settings.open ? 'yes' : 'no'); } catch {}
                if (settings.open) settings.scrollIntoView({block: 'nearest'});
            });
        }
        revealActive();
        const mobile = matchMedia('(max-width: 1023px)');
        const setMenu = (open, moveFocus = true) => {
            sidebar.toggleAttribute('data-open', open);
            backdrop.hidden = !open;
            main.inert = open;
            menu.setAttribute('aria-expanded', String(open));
            if (open) {
                revealActive();
                sidebar.setAttribute('role', 'dialog');
                sidebar.setAttribute('aria-modal', 'true');
            } else {
                sidebar.removeAttribute('role');
                sidebar.removeAttribute('aria-modal');
            }
            if (moveFocus) (open ? close : menu).focus();
        };
        menu.addEventListener('click', () => setMenu(true));
        close.addEventListener('click', () => setMenu(false));
        backdrop.addEventListener('click', () => setMenu(false));
        mobile.addEventListener('change', () => {
            if (sidebar.hasAttribute('data-open')) {
                const focusWasInSidebar = sidebar.contains(document.activeElement);
                setMenu(false, false);
                if (focusWasInSidebar) sidebar.querySelector('.admin-brand').focus();
            }
        });
        document.addEventListener('keydown', (event) => {
            if (!sidebar.hasAttribute('data-open')) return;
            if (event.key === 'Escape') {
                event.preventDefault();
                setMenu(false);
            }
            if (event.key === 'Tab') {
                const items = [...sidebar.querySelectorAll('a[href], summary, button:not([disabled])')]
                    .filter(item => item.getClientRects().length);
                const first = items[0];
                const last = items[items.length - 1];
                if (event.shiftKey && document.activeElement === first) {
                    event.preventDefault();
                    last.focus();
                } else if (!event.shiftKey && document.activeElement === last) {
                    event.preventDefault();
                    first.focus();
                }
            }
        });
    }

    const reveal = document.querySelector('[data-password-toggle]');
    reveal?.addEventListener('click', () => {
        const password = document.getElementById(reveal.getAttribute('aria-controls'));
        const visible = password.type === 'password';
        password.type = visible ? 'text' : 'password';
        reveal.setAttribute('aria-label', visible ? 'Hide password' : 'Show password');
        reveal.setAttribute('aria-pressed', String(visible));
    });

    const video = document.querySelector('[data-auth-video]');
    if (video) {
        const motion = matchMedia('(prefers-reduced-motion: reduce)');
        const syncVideo = () => motion.matches ? video.pause() : video.play().catch(() => {});
        motion.addEventListener('change', syncVideo);
        syncVideo();
    }
});

document.addEventListener('DOMContentLoaded', () => {
    const collapse = document.querySelector('[data-nav-collapse]');
    collapse?.addEventListener('click', () => {
        const collapsed = document.querySelector('.admin-shell').toggleAttribute('data-nav-collapsed');
        collapse.setAttribute('aria-expanded', String(!collapsed));
        collapse.setAttribute('aria-label', collapsed ? 'Expand navigation' : 'Collapse navigation');
    });

    const search = document.querySelector('#admin-search');
    if (search) {
        document.addEventListener('keydown', (event) => {
            if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
                event.preventDefault();
                search.focus();
            }
        });
    }

    const fullscreen = document.querySelector('[data-fullscreen]');
    if (fullscreen && document.fullscreenEnabled) {
        fullscreen.hidden = false;
        fullscreen.addEventListener('click', async () => {
            try {
                if (document.fullscreenElement) await document.exitFullscreen();
                else await document.documentElement.requestFullscreen();
            } catch {
                fullscreen.hidden = true;
            }
        });
        document.addEventListener('fullscreenchange', () => {
            fullscreen.setAttribute('aria-label', document.fullscreenElement ? 'Exit fullscreen' : 'Enter fullscreen');
        });
    }

    const menus = [...document.querySelectorAll('details.admin-account')];
    menus.forEach((menu) => menu.addEventListener('toggle', () => {
        if (menu.open) menus.filter((other) => other !== menu).forEach((other) => { other.open = false; });
    }));
    document.addEventListener('click', (event) => {
        menus.filter((menu) => !menu.contains(event.target)).forEach((menu) => { menu.open = false; });
    });
});
