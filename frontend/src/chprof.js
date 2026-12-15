// Settings > Channel profile helpers (pure, tested; 1.1). Setting channelProfile = "all" or a Dispatcharr channel
// profile id (int). The <select> works in strings: "all" or the id's digits.

/** <select> value -> setting value ("all" or a positive int; anything else = "all"). */
export function cpValue(raw) {
  const s = String(raw ?? '');
  return /^[1-9][0-9]{0,11}$/.test(s) ? Number(s) : 'all';
}

/** Picker options: "All channels" first, then the profiles (server order: by name). A saved profile Dispatcharr no
 *  longer lists stays as its own entry, so the select shows the real setting (the server then shows all channels). */
export function cpOptions(list, cur, allLabel, countLabel, missingLabel) {
  const out = [{ value: 'all', label: allLabel }];
  for (const p of list || []) {
    out.push({ value: String(p.id), label: p.count == null ? p.name : `${p.name} (${countLabel(p.count)})` });
  }
  if (cur !== 'all' && !(list || []).some((p) => p.id === cur)) out.push({ value: String(cur), label: missingLabel(cur) });
  return out;
}
