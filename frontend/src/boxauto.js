// dev111 (F3): "auto" layout boxes (Catalog 'smart' = the saved smart rows) also show in a saved custom layout that
// predates them, unless the user removed the box (this browser remembers that: removed list). Pure, tested in
// smartrows.test.js. Inserted after the first anchor present (Continue watching, else the billboard), else first.
export function withAuto(order, auto, removed = [], anchors = ['continue', 'hero']) {
  if (!Array.isArray(order) || !auto?.length) return order;
  let o = order;
  for (const id of auto) {
    if (o.includes(id) || removed.includes(id)) continue;
    const a = anchors.find((x) => o.includes(x));
    const i = a ? o.indexOf(a) + 1 : 0;
    o = [...o.slice(0, i), id, ...o.slice(i)];
  }
  return o;
}
