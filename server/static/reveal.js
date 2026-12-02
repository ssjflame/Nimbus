/* Smooth reveals without max-height guesses: every filter panel (.fb-panel) and every episode's file line (.ep-file)
   is wrapped in a one-cell grid whose row animates 0fr → 1fr (uifix.css). Wrapping happens once per element,
   whenever one is added to the page. Selectors that look for .fb-panel / .ep-file keep working (they're unchanged). */
(() => {
  const WRAP = [[".fb-panel", "m-reveal m-panel"], [".ep-file", "m-reveal m-ep"]];
  function wrap(root) {
    for (const [sel, cls] of WRAP) {
      const found = root.matches?.(sel) ? [root] : [...(root.querySelectorAll?.(sel) || [])];
      for (const el of found) {
        if (el.parentElement?.classList.contains("m-reveal")) continue;
        const w = document.createElement("div"); w.className = cls;
        el.before(w); w.appendChild(el);
      }
    }
  }
  const start = () => {
    wrap(document.body);
    new MutationObserver((ms) => { for (const m of ms) for (const n of m.addedNodes) if (n.nodeType === 1 && !n.classList?.contains("m-reveal")) wrap(n); })
      .observe(document.body, { childList: true, subtree: true });
  };
  if (document.body) start(); else addEventListener("DOMContentLoaded", start);
})();
