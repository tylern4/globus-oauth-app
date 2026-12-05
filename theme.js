/**
 * The light/dark theme for the demo page.
 *
 * By default the page follows the system setting. The toggle button picks
 * light or dark explicitly and remembers the choice in localStorage. This
 * script loads in <head> so the theme is applied before the first paint --
 * no flash of the wrong theme on load.
 */

const STORAGE_KEY = "theme";
const root = document.documentElement;

// Apply a stored choice before painting; otherwise leave <html> alone and
// let the CSS media query follow the system.
const stored = localStorage.getItem(STORAGE_KEY);
if (stored === "light" || stored === "dark") {
  root.dataset.theme = stored;
}

/** Whether the system is set to dark. */
function systemPrefersDark() {
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

/** Whether the page is currently rendered dark. */
function isDark() {
  if (root.dataset.theme === "dark") return true;
  if (root.dataset.theme === "light") return false;
  return systemPrefersDark();
}

/** Keep the toggle in sync: it shows the theme you would switch to. */
function updateToggle() {
  const button = document.getElementById("theme-toggle");
  if (!button) return;
  button.dataset.mode = isDark() ? "dark" : "light";
  button.setAttribute("aria-pressed", String(isDark()));
}

document.addEventListener("DOMContentLoaded", () => {
  updateToggle();

  const button = document.getElementById("theme-toggle");
  button?.addEventListener("click", () => {
    const next = isDark() ? "light" : "dark";
    root.dataset.theme = next;
    localStorage.setItem(STORAGE_KEY, next);
    updateToggle();
  });

  // Follow live system changes while the visitor has not picked a side.
  window
    .matchMedia("(prefers-color-scheme: dark)")
    .addEventListener("change", () => {
      if (root.dataset.theme !== "light" && root.dataset.theme !== "dark") {
        updateToggle();
      }
    });
});
