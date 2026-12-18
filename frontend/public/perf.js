// Phase 2 perf marks, only with ?perf=1 (vite.config.js zappPerf: a one-line guard in index.html loads this
// file; without the flag nothing is fetched or run). Console only, nothing is sent anywhere.
// Marks (ms since navigation start, also performance.mark 'zapp-<name>'): start (guard ran), home-paint (first
// TV Home card on screen), first-focus (first focused element), guide-paint (TV: Guide's zappguidepaint event;
// web: first guide row).
(function () {
  var P = window.performance;
  var seen = {};
  function mark(n, at) {
    if (seen[n]) return;
    seen[n] = 1;
    var t = at == null ? P.now() : at;
    try {
      P.mark('zapp-' + n, { startTime: t });
    } catch (e) {}
    console.log('[zapp perf] ' + n + ' ' + Math.round(t) + ' ms');
  }
  // after the frame that shows it
  function painted(n) {
    requestAnimationFrame(function () {
      setTimeout(function () {
        mark(n);
      });
    });
  }
  mark('start', window.__zperf);
  addEventListener(
    'focusin',
    function f() {
      removeEventListener('focusin', f, true);
      mark('first-focus');
    },
    true
  );
  addEventListener('zappguidepaint', function () {
    painted('guide-paint');
  });
  var want = { 'home-paint': '.tvhome .card', 'guide-paint': '.guide .row' };
  function look() {
    var left = 0;
    for (var n in want) {
      if (!want[n]) continue;
      if (document.querySelector(want[n])) {
        want[n] = null;
        if (!seen[n]) painted(n);
      } else left++;
    }
    if (!left && o) o.disconnect();
  }
  var o = window.MutationObserver ? new MutationObserver(look) : null;
  if (o) o.observe(document.documentElement, { childList: true, subtree: true });
  look();
})();
