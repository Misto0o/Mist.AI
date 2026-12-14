/* MistAI docs: navbar, back-to-top, FAQ, smooth scroll, code copy. */

document.addEventListener('DOMContentLoaded', function () {
    var reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    if (window.AOS) {
        AOS.init({ duration: 600, offset: 80, once: true, easing: 'ease-out', disable: reduceMotion });
    }

    initNavbar();
    initBackToTop();
    initFAQ();
    initCodeCopy();
    initSmoothScroll(reduceMotion);
});

function initNavbar() {
    var burger = document.querySelector('.navbar-burger');
    var menu = document.getElementById('navbarBasic');
    if (!burger || !menu) return;

    function setOpen(open) {
        burger.classList.toggle('is-active', open);
        menu.classList.toggle('is-active', open);
        burger.setAttribute('aria-expanded', String(open));
    }

    burger.addEventListener('click', function () {
        setOpen(!menu.classList.contains('is-active'));
    });

    menu.querySelectorAll('.navbar-item').forEach(function (link) {
        link.addEventListener('click', function () { setOpen(false); });
    });

    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && menu.classList.contains('is-active')) {
            setOpen(false);
            burger.focus();
        }
    });
}

function initBackToTop() {
    var button = document.getElementById('backToTop');
    if (!button) return;

    window.addEventListener('scroll', function () {
        button.classList.toggle('visible', window.pageYOffset > 300);
    }, { passive: true });

    button.addEventListener('click', function () {
        window.scrollTo({ top: 0, behavior: 'smooth' });
    });
}

function initFAQ() {
    var questions = document.querySelectorAll('.faq-question');

    function setExpanded(btn, open) {
        var answer = document.getElementById(btn.getAttribute('aria-controls'));
        btn.setAttribute('aria-expanded', String(open));
        if (answer) answer.hidden = !open;
    }

    questions.forEach(function (btn) {
        btn.addEventListener('click', function () {
            setExpanded(btn, btn.getAttribute('aria-expanded') !== 'true');
        });
    });

    // Show every answer when printing.
    window.addEventListener('beforeprint', function () {
        questions.forEach(function (btn) { setExpanded(btn, true); });
    });
    window.addEventListener('afterprint', function () {
        questions.forEach(function (btn) { setExpanded(btn, false); });
    });
}

function initCodeCopy() {
    document.querySelectorAll('.code-wrap').forEach(function (wrap) {
        var code = wrap.querySelector('code');
        if (!code) return;

        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'copy-btn';
        btn.textContent = 'Copy';
        btn.setAttribute('aria-label', 'Copy code to clipboard');
        wrap.appendChild(btn);

        btn.addEventListener('click', function () {
            copyText(code.textContent).then(function (ok) {
                btn.textContent = ok ? 'Copied' : 'Failed';
                setTimeout(function () { btn.textContent = 'Copy'; }, 1800);
            });
        });
    });
}

function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
        return navigator.clipboard.writeText(text).then(
            function () { return true; },
            function () { return false; }
        );
    }
    var area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(area);
    return Promise.resolve(ok);
}

function initSmoothScroll(reduceMotion) {
    document.querySelectorAll('a[href^="#"]').forEach(function (link) {
        link.addEventListener('click', function (e) {
            var href = link.getAttribute('href');
            if (href === '#') return;
            var target = document.querySelector(href);
            if (!target) return;

            e.preventDefault();
            target.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
            history.pushState(null, '', href);
        });
    });
}
