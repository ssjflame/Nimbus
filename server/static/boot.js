/* First paint without a blank page (index.html's #bootSplash + #bootCss).
   Until real content is on screen, the page shows only the theme's background and the Nimbus wordmark; everything
   else stays hidden (html.booting), so there is never an empty skeleton of the layout or a white flash.
   NimbusSplash.lift() fades it: app.js calls it when the saved profile's Home has been drawn (from the kept copy of
   the library when there is one) or the profile picker is up, account.js when a welcome / sign-in screen opens, and the
   opening animation lifts it at once because it is itself branded. At the latest it lifts after 3 s.
   Inside the Nimbus apps it also posts {action:"ready"} so the app can show its window / drop its own launch cover. */
(function () {
  "use strict";
  var root = document.documentElement, lifted = false;
  root.classList.add("booting");
  function tellApp() {
    try {
      var h = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.nimbus;
      if (h) h.postMessage({ action: "ready" });
    } catch (e) { /* a plain browser */ }
  }
  function lift(instant) {
    if (lifted) return;
    lifted = true;
    var go = function () {
      root.classList.remove("booting");
      var el = document.getElementById("bootSplash");
      if (el) {
        if (instant) el.style.transition = "none";
        el.classList.add("lift");
        setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, instant ? 0 : 320);
      }
      tellApp();
    };
    // two frames, so what was just drawn underneath is painted before the splash fades
    if (instant || !window.requestAnimationFrame) go();
    else requestAnimationFrame(function () { requestAnimationFrame(go); });
  }
  window.NimbusSplash = { lift: lift, isLifted: function () { return lifted; } };
  setTimeout(function () { lift(); }, 3000);
})();
