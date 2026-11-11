// Shared channel list + favourites, loaded once per page load.
// Big arrays are $state.raw: replaced whole, never mutated, so no deep
// proxies (every read of 300+ channel objects stays a plain property read).
class Data {
  channels = $state.raw([]);
  groups = $state.raw([]);
  favs = $state.raw([]);
  error = $state('');
  loaded = $state(false);
}
export const D = new Data();

let started = false;
export function loadData() {
  if (started) return;
  started = true;
  fetch('/api/channels')
    .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
    .then((d) => {
      D.channels = d.channels;
      D.groups = d.groups;
      D.loaded = true;
    })
    .catch(() => (D.error = 'Could not load channels.'));
  fetch('/api/favourites')
    .then((r) => (r.ok ? r.json() : []))
    .then((f) => (D.favs = f))
    .catch(() => {});
}

export function isFav(id) {
  return D.favs.includes(id);
}

export function toggleFav(id) {
  const on = !isFav(id);
  D.favs = on ? [...D.favs, id] : D.favs.filter((x) => x !== id);
  fetch(`/api/favourites/${id}`, { method: on ? 'PUT' : 'DELETE' }).catch(() => {});
}

export const FAV = 'fav';
export function inGroup(c, group) {
  return group === null || (group === FAV ? D.favs.includes(c.id) : c.group_id === group);
}
