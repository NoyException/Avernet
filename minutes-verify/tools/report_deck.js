'use strict';
(() => {
  const body = document.body;
  const slides = [...document.querySelectorAll('.slide')];
  const links = [...document.querySelectorAll('[data-slide]')];
  const previous = document.getElementById('deck-prev');
  const next = document.getElementById('deck-next');
  const overview = document.getElementById('deck-overview');
  const status = document.getElementById('deck-status');
  const progress = document.getElementById('deck-progress-fill');
  let index = 0;
  let all = false;
  function show(value, updateHash = true) {
    index = Math.min(slides.length - 1, Math.max(0, value));
    slides.forEach((slide, i) => {
      slide.classList.toggle('active', i === index);
      slide.setAttribute('aria-hidden', String(!all && i !== index));
      slide.inert = !all && i !== index;
    });
    links.forEach((link, i) => {
      if (i === index) link.setAttribute('aria-current', 'step');
      else link.removeAttribute('aria-current');
    });
    previous.disabled = index === 0;
    next.disabled = index === slides.length - 1;
    status.textContent = `${index + 1} / ${slides.length}`;
    progress.value = index + 1;
    if (updateHash) history.replaceState(null, '', `#slide-${index + 1}`);
  }
  function fromHash() {
    const match = location.hash.match(/^#slide-(\d+)$/);
    show(match ? Number(match[1]) - 1 : 0, false);
  }
  function toggleOverview() {
    all = !all;
    body.classList.toggle('deck-overview', all);
    overview.setAttribute('aria-pressed', String(all));
    overview.textContent = all ? '逐页汇报' : '总览';
    show(index, false);
    if (!all) window.scrollTo({top: 0});
  }
  async function fullscreen() {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else if (document.documentElement.requestFullscreen) await document.documentElement.requestFullscreen();
    } catch {
      status.textContent = `${index + 1} / ${slides.length} · 请用浏览器全屏`;
    }
  }
  links.forEach(link => link.addEventListener('click', event => {
    event.preventDefault();
    if (all) toggleOverview();
    show(Number(link.dataset.slide));
    window.scrollTo({top: 0});
  }));
  previous.addEventListener('click', () => show(index - 1));
  next.addEventListener('click', () => show(index + 1));
  overview.addEventListener('click', toggleOverview);
  document.getElementById('deck-fullscreen').addEventListener('click', fullscreen);
  document.getElementById('deck-print').addEventListener('click', () => window.print());
  window.addEventListener('hashchange', fromHash);
  document.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey || /INPUT|TEXTAREA|SELECT/.test(event.target.tagName)) return;
    if (event.key.toLowerCase() === 'o') {event.preventDefault();toggleOverview();return;}
    if (event.key.toLowerCase() === 'f') {event.preventDefault();fullscreen();return;}
    if (all) return;
    if (['ArrowRight', 'PageDown', ' '].includes(event.key)) {event.preventDefault();show(index + 1);}
    if (['ArrowLeft', 'PageUp'].includes(event.key)) {event.preventDefault();show(index - 1);}
    if (event.key === 'Home') {event.preventDefault();show(0);}
    if (event.key === 'End') {event.preventDefault();show(slides.length - 1);}
  });
  fromHash();
})();
