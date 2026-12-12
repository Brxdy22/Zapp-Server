// dev141: TV launcher cards open zapp://live/<ch>/full -> web #/live/<ch>/full (App.svelte route): the channel id, or
// null for any other hash (#/live/<ch> keeps its old meaning: the guide on that channel).
const FULL = /^#\/?live\/(\d{1,9})\/full\/?$/;

export function liveFull(hash) {
  const m = FULL.exec(String(hash || '').split('?')[0]);
  const id = m ? Number(m[1]) : 0;
  return id > 0 ? id : null;
}
