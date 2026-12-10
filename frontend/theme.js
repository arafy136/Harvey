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
