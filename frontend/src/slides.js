// Billboard slide builders shared by the Spotlight (DashCatalog) and the streaming service boxes
// (SvcBillboard). Input: a popular / service hero item ({kind, id, name, year, rating, genres, overview,
// poster, backdrop, tag}, backend playback.slide). Reads the played marks (resumeAt / lastEp) so, called
// inside a $derived, a slide's Resume button follows playback.
import { playHash, lastEp, resumeAt, clock as hms } from './vod.svelte.js';
import { t } from './i18n.svelte.js';

export const kindName = (k) => t(k === 'movie' ? 'catalog.slide.movie' : k === 'series' ? 'catalog.slide.series' : 'catalog.slide.episode');
export const fromStart = (kind, id) => ({ label: t('catalog.slide.fromStart'), kind, id, start: true, href: playHash(kind, id) });
export const infoOf = (c) =>
  c.kind === 'movie' ? `#/vod/movie/${c.id}` : c.kind === 'series' ? `#/vod/series/${c.id}` : c.sid ? `#/vod/series/${c.sid}` : null;
// billboard meta line: Movie • Drama • Comedy • 2024 • ★ 7.4
export const metaOf = (c) =>
  [kindName(c.kind === 'episode' ? 'series' : c.kind), ...(c.genres || []).slice(0, 2), c.year, c.rating ? `★ ${c.rating}` : ''].filter(Boolean);

// titles with a backdrop first (they make the better billboard), order kept otherwise
export const artFirst = (xs) => [...xs.filter((c) => c.backdrop), ...xs.filter((c) => !c.backdrop)];

// one title slide: Play / Resume (movie), Resume next episode / Episodes (series), Play from start beside a Resume
export function titleSlide(c, eyebrow, chips = [], pre = 'p') {
  let primary,
    alt = null;
  if (c.kind === 'movie') {
    const at = resumeAt('movie', c.id);
    primary = { label: at ? t('catalog.slide.resumeAt', { time: hms(at) }) : t('catalog.slide.play'), kind: 'movie', id: c.id, href: playHash('movie', c.id) };
    if (at) alt = fromStart('movie', c.id);
  } else {
    const le = lastEp(c.id);
    const at = le?.e && !le.done ? resumeAt('episode', le.e) : 0;
    primary = le?.e && !le.done
      ? { label: at ? t('catalog.slide.resumeAt', { time: hms(at) }) : t('catalog.slide.resume'), kind: 'episode', id: le.e, href: playHash('episode', le.e) }
      : { label: t('catalog.slide.episodes'), href: `#/vod/series/${c.id}` };
    if (at) alt = fromStart('episode', le.e);
  }
  return {
    key: `${pre}:${c.kind}:${c.id}`,
    eyebrow,
    name: c.name,
    meta: metaOf(c),
    overview: c.overview,
    backdrop: c.backdrop,
    poster: c.poster,
    prog: null,
    chips: chips.filter(Boolean),
    primary,
    alt,
    info: infoOf(c),
  };
}

// same slides on a recompute with unchanged data -> the same array, so a billboard keeps its slide and timer
export function stable() {
  let prev = [],
    sig = '';
  return (out) => {
    const s = JSON.stringify(out);
    if (s === sig) return prev;
    sig = s;
    return (prev = out);
  };
}
