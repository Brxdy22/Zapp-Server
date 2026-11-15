// Infinite scroll trigger: onNear() when the end sentinel comes within margin of the viewport.
// IntersectionObserver reports changes only. A page that lands while the sentinel stays in
// range (short first page, tall window, the in-range report came while a page was loading)
// never reports again: the grid sticks at page 1 and cannot even scroll. rearm() after each
// page re-observes, and a fresh observe always delivers one report of the current state.
// No layout reads, no scroll listener: one observer per grid.
export function endWatch(el, onNear, { margin = '800px', IO = globalThis.IntersectionObserver } = {}) {
  let io = new IO((es) => es[es.length - 1].isIntersecting && onNear(), { rootMargin: margin });
  io.observe(el);
  return {
    rearm() {
      if (!io) return;
      io.unobserve(el);
      io.observe(el);
    },
    stop() {
      io?.disconnect();
      io = null;
    },
  };
}
