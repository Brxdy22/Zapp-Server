// Refetch of the pages a list already shows after an index build (dev77: deep-scrolled grid / View all), instead
// of page 0 only (which shrank the list and jumped the scroll). Pure, tested. Re-exported by vod.svelte.js so it
// sits in the main bundle (Movies and Shelf share it without one more chunk request).
/** Pages first..last again (get(page) -> answer), at most conc at once; the answers in page order. One failure
 *  rejects the whole refresh (the caller keeps what it shows). */
export async function refetchPages(first, last, get, conc = 4) {
  const pages = [];
  for (let p = first; p <= last; p++) pages.push(p);
  const out = new Array(pages.length);
  let i = 0;
  async function worker() {
    while (i < pages.length) {
      const k = i++;
      out[k] = await get(pages[k]);
    }
  }
  await Promise.all(Array.from({ length: Math.min(conc, pages.length) }, worker));
  return out;
}

/** Cards of several page answers in order, without repeats (keyOf). */
export function mergePages(answers, keyOf) {
  const seen = new Set();
  const items = [];
  for (const a of answers)
    for (const c of a?.items || []) {
      if (c?.id == null) continue;
      const k = keyOf(c);
      if (seen.has(k)) continue;
      seen.add(k);
      items.push(c);
    }
  return items;
}
