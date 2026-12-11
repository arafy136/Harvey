// Motion budget shared by every animation: they run only while Harvey's window is in front, and pause
// while Harvey is listening or thinking, so speech recognition and the local AI get the whole CPU.
window.harveyMotion = window.harveyMotion || (() => {
  const listeners = new Set();
  const IDLE_MS = 45000;            // no mouse or keys for this long: animations rest until the next touch
  const state = { busy: false, idle: false, lastInput: Date.now() };
  const notify = () => listeners.forEach((fn) => { try { fn(); } catch { /* keep the others */ } });
  window.addEventListener("focus", notify);
  window.addEventListener("blur", notify);
  document.addEventListener("visibilitychange", notify);
  const touched = () => {
    state.lastInput = Date.now();
    if (state.idle) { state.idle = false; notify(); }
  };
  for (const type of ["pointermove", "pointerdown", "keydown", "wheel", "touchstart"]) {
    window.addEventListener(type, touched, { passive: true, capture: true });
  }
  setInterval(() => {
    if (!state.idle && Date.now() - state.lastInput > IDLE_MS) { state.idle = true; notify(); }
  }, 5000);
  const active = () => !document.hidden && document.hasFocus() && !state.busy && !state.idle;
  listeners.add(() => document.documentElement.classList.toggle("motion-paused", !active()));
  document.addEventListener("DOMContentLoaded", notify);
  return {
    active,
    setBusy(value) { if (state.busy !== Boolean(value)) { state.busy = Boolean(value); notify(); } },
    onChange(fn) { listeners.add(fn); },
  };
})();

(() => {
  const storageKey = 'harvey.theme';
  let current = 'light';
  let changed = false;
  let requested = false;
  try { if (localStorage.getItem(storageKey) === 'dark') current = 'dark'; } catch { /* storage is optional */ }
  function render() {
    document.documentElement.dataset.theme = current;
    document.documentElement.style.colorScheme = current;
    document.querySelectorAll('.theme-toggle').forEach((button) => {
      const dark = current === 'dark';
      button.textContent = dark ? '☀ Light mode' : '☾ Night mode';
      button.setAttribute('aria-pressed', String(dark));
      button.setAttribute('aria-label', dark ? 'Switch to light mode' : 'Switch to night mode');
    });
  }
  function loadDesktopTheme() {
    const api = window.pywebview?.api;
    if (requested || typeof api?.get_theme !== 'function') return;
    requested = true;
    Promise.resolve(api.get_theme()).then((value) => {
      if (!changed && (value === 'dark' || value === 'light')) { current = value; render(); }
    }).catch(() => {});
  }
  window.addEventListener('pywebviewready', loadDesktopTheme);
  loadDesktopTheme();
  render();
  document.addEventListener('DOMContentLoaded', () => {
    render();
    document.querySelectorAll('.theme-toggle').forEach((button) => button.addEventListener('click', () => {
      changed = true;
      current = current === 'dark' ? 'light' : 'dark';
      const api = window.pywebview?.api;
      if (typeof api?.set_theme === 'function') Promise.resolve(api.set_theme(current)).catch(() => {});
      try { localStorage.setItem(storageKey, current); } catch { /* keep the current window usable */ }
      render();
    }));
  });
})();
