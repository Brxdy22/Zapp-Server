<script>
  // Settings tab (lazy chunk). Player + Layout/UI values live in settings.svelte.js (applied at once,
  // saved on the server in the background). Data/Server buttons call /api/settings/action/<name>;
  // destructive ones ask in the page first. TMDB status polls only while a job runs and the tab is visible.
  import { S, UI, setSetting } from './settings.svelte.js';
  import { fitTiles } from './player.svelte.js';
  import AuthSettings from './AuthSettings.svelte';
  import StateIO from './StateIO.svelte';
  import C3Settings from './C3Settings.svelte';
  import { who } from './session.js';
  import { shows } from './access.js';
  import { sfx, P as PR } from './profiles.svelte.js';
  import { putPref } from './prefput.js';
  import { t, locale, locales, setLocale, lazy } from './i18n.svelte.js';
  import { LANGS, langName, langOptions } from './tracks.js';
  import { JUMPS as SKIP_JUMPS, jumpOf } from './skipmarks.js';
  import { TV, CHKEYS, chMode, fireTV, TVTEXT } from './tv.js';
  import { textPref, saveText } from './webtext.js';
  import { S as SY, syncClick, setSyncMode } from './data.svelte.js';

  // TV mode only (html.tv, tv.js): key probe + scale, both kept in this browser's localStorage (tvnav.js)
  const ZOOMS = ['', '0.6', '0.7', '0.75', '0.8', '0.9', '1', '1.25', '1.5', '2']; // '' = auto (width / 1280)
  const lsGet = (k) => {
    try {
      return localStorage.getItem(k) || '';
    } catch {
      return '';
    }
  };
  let tvKeys = $state(TV && lsGet('zapp.tvkeys') === '1');
  let tvZoom = $state(TV ? lsGet('zapp.tvzoom') : '');
  let tvTxt = $state(TV ? lsGet('zapp.tvtext') || 'm' : 'm');
  let webTxt = $state(TV ? 'm' : textPref()); // dev110: web text size (per profile)
  function pickText(v) {
    tvTxt = v;
    window.zappTV?.text(v === 'm' ? '' : v);
  }
  function flipKeys() {
    tvKeys = !tvKeys;
    window.zappTV?.keys(tvKeys);
  }
  function pickZoom(v) {
    tvZoom = v;
    window.zappTV?.zoom(v);
  }
  // Channel change keys (tv.js chMode): this TV only; the Fire TV default is D-pad too (no CH keys on its remote)
  const fire = TV && fireTV(navigator.userAgent);
  let chKeys = $state(TV ? chMode(lsGet(CHKEYS), navigator.userAgent) : 'ch');
  function pickCh(v) {
    chKeys = v;
    try {
      localStorage.setItem(CHKEYS, v);
    } catch {}
  }

  const TILES = [1, 2, 4];
  const LAT = ['low', 'normal', 'safe']; // labels: settings.player.lat.<v> / <v>Hint
  const STEPS = [10, 15, 20, 30];
  const THEMES = ['dark', 'light']; // labels: settings.layout.theme_<v>
  // Dispatcharr sync (server change watch, dwatch.py): auto | minutes | off. Paired TVs may change it too.
  const DSYNC = ['auto', '1', '5', '15', '60', 'off']; // labels: settings.dsync.m_<v>
  let dsMsg = $state('');
  let partsOpen = $state(false); // sync details panel (dev77): its chunk + one call only once opened
  async function pickSync(v) {
    dsMsg = '';
    if (!(await setSyncMode(v))) dsMsg = t('settings.dsync.refused');
  }
  const hm = (s) => new Date(s * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

  function tiles(n) {
    setSetting('maxTiles', n);
    fitTiles();
  }

  // ---------- in-page confirm + action state ----------
  let arm = $state(null); // action waiting for its confirm click
  let armT = 0;
  let busy = $state(null);
  let msg = $state({}); // action -> result line
  let failed = $state({}); // action -> last run failed
  function ask(name) {
    arm = name;
    clearTimeout(armT);
    armT = setTimeout(() => (arm = null), 8000);
  }
  function cancel() {
    arm = null;
    clearTimeout(armT);
  }
  $effect(() => () => clearTimeout(armT));

  const lsDrop = (test) => {
    try {
      for (let i = localStorage.length - 1; i >= 0; i--) {
        const k = localStorage.key(i);
        if (k && test(k)) localStorage.removeItem(k);
      }
    } catch {}
  };

  async function post(name) {
    const r = await fetch(`/api/settings/action/${name}`, { method: 'POST' });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  }

  const RUN = {
    reindex: async () => {
      const d = await post('reindex');
      poll();
      return t(d.started ? 'settings.data.reindexStarted' : 'settings.data.reindexRunning');
    },
    'tmdb-refill': async () => {
      const d = await post('tmdb-refill');
      poll();
      if (!d.on) return t('settings.data.tmdbOff');
      return t(d.started ? 'settings.data.tmdbStarted' : 'settings.data.tmdbQueued');
    },
    'clear-posters': async () => t('settings.data.postersDone', { count: (await post('clear-posters')).files }),
    'clear-continue': async () => {
      const d = await post('clear-continue');
      lsDrop((k) => (sfx ? k.startsWith(`zapp.lastep${sfx}.`) : /^zapp\.lastep\.\d+$/.test(k))); // this profile's
      return t('settings.data.continueDone', { count: d.rows });
    },
    'clear-history': async () => t('settings.data.historyDone', { count: (await post('clear-history')).rows }),
    boxes: async () => {
      lsDrop((k) => ['zapp.dashboard', 'zapp.dashcat'].some((p) => {
        const pre = p + sfx + '.';
        return k.startsWith(pre) && !/^p\d+\./.test(k.slice(pre.length)); // this profile's keys only
      }));
      const rs = await Promise.all(
        ['/api/dashboard/layout', '/api/dashboard/layout?tab=catalog'].map((u) => fetch(u, { method: 'DELETE' }))
      );
      if (rs.some((r) => !r.ok)) throw new Error(t('settings.layout.boxesFail'));
      return t('settings.layout.boxesDone');
    },
    float: async () => {
      try {
        localStorage.removeItem('zapp.float');
      } catch {}
      UI.floatReset++;
      return t('settings.layout.floatDone');
    },
  };
  async function run(name) {
    cancel();
    if (busy) return;
    busy = name;
    msg[name] = '';
    failed[name] = false;
    try {
      msg[name] = await RUN[name]();
    } catch (e) {
      failed[name] = true;
      msg[name] = t('common.failed', { error: e.message || e });
    } finally {
      busy = null;
    }
  }

  // ---------- index / TMDB status ----------
  let fill = $state({ movie: null, series: null });
  let pollT = 0;
  let alive = true;
  async function load() {
    try {
      const [m, s] = await Promise.all(
        ['movie', 'series'].map((k) => fetch(`/api/vod/fill?kind=${k}`).then((r) => (r.ok ? r.json() : null)))
      );
      if (alive) fill = { movie: m, series: s };
    } catch {}
  }
  async function poll() {
    clearTimeout(pollT);
    await load();
    if (!alive) return;
    const running = fill.movie?.running || fill.series?.running;
    if (running && !document.hidden) pollT = setTimeout(poll, 4000);
  }
  $effect(() => {
    if (!shows(who, 'data')) return; // 1.1.4-dev1: the TMDB line is in the admin Data rows only (never on a TV)
    const t = setTimeout(poll, 0); // after first paint of the page
    const vis = () => !document.hidden && poll();
    document.addEventListener('visibilitychange', vis);
    return () => {
      alive = false;
      clearTimeout(t);
      clearTimeout(pollT);
      document.removeEventListener('visibilitychange', vis);
    };
  });
  // ---------- section index ----------
  const GROUPS = ['play', 'content', 'look', 'services', 'tvs', 'people', 'system'];
  // `services`, `tvs` (and on a TV `content`, `people`) can be empty (non-admin, TV, kid): no index button and no group then, so jump() never
  // lands on an empty group. Same conditions as the cards in it (Trakt, online subtitles, providers, EPG offset, channel profile)
  const svcOn = $derived(
    (!PR.k.kids[PR.active] && (PR.trakt || (shows(who, 'trakt') && !TV))) ||
      shows(who, 'providers') ||
      (!TV && (shows(who, 'osubs') || shows(who, 'epgoff') || shows(who, 'chprof'))),
  );
  // 1.1-dev11 TVs and updates (Devices, TV app, ADB helper in one tabbed card): admins, web only, never kids
  const tvsOn = $derived(!TV && !PR.k.kids[PR.active] && shows(who, 'devices'));
  // 1.1.4-dev1 TV barebones: content editors (launcher rows, hidden, collections, smart rows, sports) and People
  // (profiles editor, Account) are web only; a TV switches profiles from the rail (ProfileSwitch). No empty group.
  const contentOn = !TV;
  const peopleOn = $derived(!TV || shows(who, 'profiles'));
  const groups = $derived(
    GROUPS.filter((g) => (g !== 'services' || svcOn) && (g !== 'tvs' || tvsOn) && (g !== 'content' || contentOn) && (g !== 'people' || peopleOn)),
  );
  let setEl = $state(null);
  // a jump: one scroll, no scroll listener. TV: focus the group's first control (D-pad goes on from there)
  function jump(g) {
    const el = setEl?.querySelector(`[data-grp="${g}"]`);
    if (!el) return;
    if (TV) {
      const f = [...el.querySelectorAll('button:not([disabled]), select:not([disabled]), input:not([disabled]), a[href]')].find(
        (x) => x.tabIndex >= 0 && x.getClientRects().length,
      );
      if (f && window.zappTV?.focus) return window.zappTV.focus(f);
    }
    el.scrollIntoView({ block: 'start', behavior: 'instant' });
    el.querySelector('.gh')?.focus({ preventScroll: true });
  }

  const fillLine = (f) =>
    !f
      ? t('common.loading')
      : !f.ready
        ? t('settings.data.fillNotBuilt')
        : t('settings.data.fillLine', f) + (f.running ? t('settings.data.fillRate', f) : '');
</script>

{#snippet seg(list, cur, pick, label)}
  <div class="seg" role="group" aria-label={label}>
    {#each list as v (v)}
      <button class:on={cur === v} aria-pressed={cur === v} onclick={() => pick(v)}>{v}</button>
    {/each}
  </div>
{/snippet}

{#snippet toggle(on, flip, label)}
  <button class="tog" class:on role="switch" aria-checked={on} aria-label={label} onclick={flip}>
    <span></span>
  </button>
{/snippet}

{#snippet act(name, label, danger, confirmText)}
  <div class="act">
    {#if arm === name}
      <span class="sure">{confirmText}</span>
      <button class="btn danger" onclick={() => run(name)}>{t('common.yesDo', { action: label.toLocaleLowerCase(locale()) })}</button>
      <button class="btn" onclick={cancel}>{t('common.cancel')}</button>
    {:else}
      <button class="btn" class:danger disabled={!!busy} onclick={() => (danger ? ask(name) : run(name))}>
        {busy === name ? t('common.working') : label}
      </button>
    {/if}
    {#if msg[name]}<span class="msg" class:bad={failed[name]}>{msg[name]}</span>{/if}
  </div>
{/snippet}

<!-- data-nav-lines: TV D-pad Up/Down line by line (tvnav.js). Sections in 7 groups (id set-<g>); an index jumps to a
     group (left column on wide web screens, a sticky row of pills on narrow web, a row on TV); web: 1 or 2 balanced
     columns per group by the room there is (CSS multicol, no JS) -->
<div class="set" data-nav-lines data-nav-list bind:this={setEl}>
  <h1>{t('settings.title')}</h1>
  <nav class="sidx" aria-label={t('settings.groups.aria')}>
    {#each groups as g (g)}<button type="button" onclick={() => jump(g)}>{t(`settings.groups.${g}`)}{#if g === 'system' && SY.rep > 0 && !TV}<b class="cnt">{SY.rep}</b>{/if}</button>{/each}
  </nav>
  <div class="gbody">
    <div class="grp" data-grp="play" id="set-play">
      <h2 class="gh" tabindex="-1">{t('settings.groups.play')}</h2>
      <div class="cols">
      <section>
        <h2>{t('settings.player.title')}</h2>
        <div class="row">
          <div class="lbl"><b>{t('settings.player.maxTiles')}</b><small>{t('settings.player.maxTilesHint')}</small></div>
          {@render seg(TILES, S.maxTiles, tiles, t('settings.player.maxTiles'))}
        </div>
        <div class="row">
          <div class="lbl">
            <b>{t('settings.player.latency')}</b><small
              >{t(`settings.player.lat.${S.liveLatency}Hint`)} {t('settings.player.latencyNext')}</small
            >
          </div>
          <div class="seg" role="group" aria-label={t('settings.player.latency')}>
            {#each LAT as v (v)}
              <button class:on={S.liveLatency === v} aria-pressed={S.liveLatency === v} onclick={() => setSetting('liveLatency', v)}
                >{t(`settings.player.lat.${v}`)}</button
              >
            {/each}
          </div>
        </div>
        <div class="row">
          <div class="lbl"><b>{t('settings.player.skip')}</b><small>{t('settings.player.skipHint')}</small></div>
          {@render seg(STEPS, S.skipStep, (v) => setSetting('skipStep', v), t('settings.player.skipAria'))}
        </div>
        <div class="row">
          <div class="lbl"><b>{t('settings.player.autoNext')}</b><small>{t('settings.player.autoNextHint')}</small></div>
          {@render toggle(S.autoNext, () => setSetting('autoNext', !S.autoNext), t('settings.player.autoNext'))}
        </div>
        {#each ['trailers', 'trailersTv'] as k (k)}
          <div class="row">
            <div class="lbl"><b>{t(`settings.player.${k}`)}</b><small>{t(`settings.player.${k}Hint`)}</small></div>
            {@render toggle(S[k], () => setSetting(k, !S[k]), t(`settings.player.${k}`))}
          </div>
        {/each}
      </section>
      <!-- 1.1: skip buttons and audio / subtitles as their own cards, so the 2 web columns balance -->
      <section>
        <h2>{t('settings.player.skipTitle')}</h2>
        <!-- dev112: per profile (prefs skipBtn / skipAuto) -->
        <div class="row">
          <div class="lbl"><b>{t('settings.player.skipBtn')}</b><small>{t('settings.player.skipBtnHint')}</small></div>
          {@render toggle(PR.prefs?.skipBtn !== false, () => putPref('skipBtn', PR.prefs?.skipBtn === false), t('settings.player.skipBtn'))}
        </div>
        {#if PR.prefs?.skipBtn !== false}
          <div class="row">
            <div class="lbl"><b>{t('settings.player.skipAuto')}</b><small>{t('settings.player.skipAutoHint')}</small></div>
            {@render toggle(PR.prefs?.skipAuto === true, () => putPref('skipAuto', PR.prefs?.skipAuto !== true), t('settings.player.skipAuto'))}
          </div>
          <!-- 1.1.3: plain Skip intro jump (prefs skipJump, missing = 60 s) -->
          <div class="row">
            <div class="lbl"><b>{t('settings.player.skipJump')}</b><small>{t('settings.player.skipJumpHint')}</small></div>
            {@render seg(SKIP_JUMPS, jumpOf(PR.prefs?.skipJump), (v) => putPref('skipJump', v), t('settings.player.skipJumpAria'))}
          </div>
        {/if}
        <div class="row">
          <div class="lbl"><small>{t('settings.player.introdbCredit')}</small></div>
        </div>
      </section>
      <section>
        <h2>{t('tracks.button')}</h2>
        {#each [['audioLang', 'audio', [['', 'audioAuto']]], ['subLang', 'subs', [['', 'subsOff'], ['on', 'subsAny']]]] as [k, n, fixed] (k)}
          <div class="row">
            <div class="lbl"><b>{t(`tracks.settings.${n}`)}</b><small>{t(`tracks.settings.${n}Hint`)}</small></div>
            <select aria-label={t(`tracks.settings.${n}`)} value={S[k]} onchange={(e) => setSetting(k, e.currentTarget.value)}>
              {#each fixed as [v, l] (v)}<option value={v}>{t(`tracks.settings.${l}`)}</option>{/each}
              {#if S[k] && S[k] !== 'on' && !LANGS.includes(S[k])}<option value={S[k]}>{langName(S[k], locale())}</option>{/if}
              {#each langOptions(locale()) as o (o.code)}<option value={o.code}>{o.name}</option>{/each}
            </select>
          </div>
        {/each}
        <!-- dev126: subtitle look (substyle.js; TV app native subtitles from APK npVer 8) -->
        <div class="row">
          <div class="lbl"><b>{t('tracks.settings.subSize')}</b><small>{t('tracks.settings.subSizeHint')}</small></div>
          <select aria-label={t('tracks.settings.subSize')} value={S.subSize} onchange={(e) => setSetting('subSize', e.currentTarget.value)}>
            {#each ['s', 'm', 'l', 'xl'] as v (v)}<option value={v}>{t(`tracks.settings.size_${v}`)}</option>{/each}
          </select>
        </div>
        <div class="row">
          <div class="lbl"><b>{t('tracks.settings.subBg')}</b><small>{t('tracks.settings.subBgHint')}</small></div>
          {@render toggle(S.subBg, () => setSetting('subBg', !S.subBg), t('tracks.settings.subBg'))}
        </div>
      </section>
      </div>
    </div>
    {#if contentOn}
    <div class="grp" data-grp="content" id="set-content">
      <h2 class="gh" tabindex="-1">{t('settings.groups.content')}</h2>
      <div class="cols">
      <!-- dev141: Android TV launcher rows of this profile (lazy chunk; groups / collections of the profile's own list) -->
      {#await lazy(import('./TvRowsSettings.svelte'), 'tvrows') then M}<M.default />{/await}
      {#await import('./HiddenSettings.svelte') then M}<M.default />{/await}
      {#await lazy(import('./ChanCollSettings.svelte'), 'chancoll') then M}<M.default />{/await}
      <!-- dev111: saved smart home rows of this profile -->
      {#await lazy(import('./SmartSettings.svelte'), 'smart', 'vodfilter') then M}<M.default />{/await}
      <!-- dev140: follow teams for game alerts (lazy; never kids: no Follow UI, no alerts) -->
      {#if !PR.k.kids[PR.active]}{#await lazy(import('./SportsSettings.svelte'), 'sports') then M}<M.default />{/await}{/if}
      </div>
    </div>
    {/if}
    <div class="grp" data-grp="look" id="set-look">
      <h2 class="gh" tabindex="-1">{t('settings.groups.look')}</h2>
      <div class="cols">
      <section>
        <h2>{t('settings.layout.title')}</h2>
        <div class="row">
          <div class="lbl"><b>{t('settings.layout.theme')}</b><small>{t('settings.layout.themeHint')}</small></div>
          <div class="seg" role="group" aria-label={t('settings.layout.theme')}>
            {#each THEMES as v (v)}
              <button class:on={S.theme === v} aria-pressed={S.theme === v} onclick={() => setSetting('theme', v)}
                >{t(`settings.layout.theme_${v}`)}</button
              >
            {/each}
          </div>
        </div>
        <div class="row">
          <div class="lbl"><b>{t('settings.language.title')}</b><small>{t('settings.language.hint')}</small></div>
          <select aria-label={t('settings.language.title')} value={locale()} onchange={(e) => setLocale(e.currentTarget.value)}>
            {#each locales as l (l.code)}<option value={l.code}>{l.name}</option>{/each}
          </select>
        </div>
        <div class="row">
          <div class="lbl"><b>{t('settings.layout.wide')}</b><small>{t('settings.layout.wideHint')}</small></div>
          {@render toggle(S.guideWide, () => setSetting('guideWide', !S.guideWide), t('settings.layout.wide'))}
        </div>
        <div class="row">
          <div class="lbl"><b>{t('settings.layout.boxes')}</b><small>{t('settings.layout.boxesHint')}</small></div>
          {@render act('boxes', t('settings.reset'), true, t('settings.layout.boxesConfirm'))}
        </div>
        <div class="row">
          <div class="lbl"><b>{t('settings.layout.float')}</b><small>{t('settings.layout.floatHint')}</small></div>
          {@render act('float', t('settings.reset'), false, '')}
        </div>
        {#if !TV}
          <!-- dev110: web text size, same four steps as the TV (textscale.js), saved for this profile -->
          <div class="row">
            <div class="lbl"><b>{t('settings.layout.tvText')}</b><small>{t('settings.layout.webTextHint')}</small></div>
            <select aria-label={t('settings.layout.tvText')} value={webTxt} onchange={(e) => saveText((webTxt = e.currentTarget.value))}>
              {#each Object.keys(TVTEXT) as v (v)}<option value={v}>{t(`settings.layout.tvText_${v}`)}</option>{/each}
            </select>
          </div>
        {/if}
        {#if TV}
          <div class="row">
            <div class="lbl"><b>{t('settings.layout.tvText')}</b><small>{t('settings.layout.tvTextHint')}</small></div>
            <select aria-label={t('settings.layout.tvText')} value={tvTxt} onchange={(e) => pickText(e.currentTarget.value)}>
              {#each Object.keys(TVTEXT) as v (v)}<option value={v}>{t(`settings.layout.tvText_${v}`)}</option>{/each}
            </select>
          </div>
          <div class="row">
            <div class="lbl"><b>{t('settings.layout.tvZoom')}</b><small>{t('settings.layout.tvZoomHint')}</small></div>
            <select aria-label={t('settings.layout.tvZoom')} value={tvZoom} onchange={(e) => pickZoom(e.currentTarget.value)}>
              {#each ZOOMS as z (z)}<option value={z}>{z ? `${z}x` : t('settings.layout.tvZoomAuto')}</option>{/each}
            </select>
          </div>
          <div class="row">
            <div class="lbl"><b>{t('settings.layout.chKeys')}</b><small>{t('settings.layout.chKeysHint')}{fire ? ' ' + t('settings.layout.chKeysFire') : ''}</small></div>
            <div class="seg" role="group" aria-label={t('settings.layout.chKeys')}>
              {#each ['ch', 'dpad'] as v (v)}
                <button class:on={chKeys === v} aria-pressed={chKeys === v} onclick={() => pickCh(v)}>{t(`settings.layout.chKeys_${v}`)}</button>
              {/each}
            </div>
          </div>
          <div class="row">
            <div class="lbl"><b>{t('settings.layout.tvKeys')}</b><small>{t('settings.layout.tvKeysHint')}</small></div>
            {@render toggle(tvKeys, flipKeys, t('settings.layout.tvKeys'))}
          </div>
        {/if}
      </section>
      <C3Settings />
      </div>
    </div>
    {#if svcOn}
    <div class="grp" data-grp="services" id="set-services">
      <h2 class="gh" tabindex="-1">{t('settings.groups.services')}</h2>
      <div class="cols">
      <!-- dev116: Trakt link of this profile (web + TV, app key set) + the app key (admins, web only); never kids -->
      {#if !PR.k.kids[PR.active] && (PR.trakt || (shows(who, 'trakt') && !TV))}
        {#await lazy(import('./TraktSettings.svelte'), 'trakt') then M}<M.default admin={shows(who, 'trakt') && !TV} />{/await}
      {/if}
      <!-- dev114: online subtitles API key (admins, web only; the key is write-only) -->
      {#if shows(who, 'osubs')}{#if !TV}{#await lazy(import('./OSubsKey.svelte'), 'osubs') then M}<M.default />{/await}{/if}{/if}
      {#if shows(who, 'providers')}{#await import('./ProviderOrder.svelte') then M}<M.default />{/await}{/if}
      <!-- dev91: EPG time offset per source (web only: TVs may not change settings) -->
      {#if shows(who, 'epgoff')}{#if !TV}{#await lazy(import('./EpgOffset.svelte'), 'epgoff') then M}<M.default />{/await}{/if}{/if}
      <!-- 1.1: limit Zapp to one Dispatcharr channel profile (admins, web only; lazy chunk) -->
      {#if shows(who, 'chprof')}{#if !TV}{#await lazy(import('./ChanProfile.svelte'), 'chprof') then M}<M.default />{/await}{/if}{/if}
      </div>
    </div>
    {/if}
    {#if tvsOn}
    <div class="grp" data-grp="tvs" id="set-tvs">
      <h2 class="gh" tabindex="-1">{t('settings.groups.tvs')}</h2>
      <div class="cols">
      <!-- 1.1-dev11: one tabbed card (TvsSection, lazy chunk). Each tab's pane is a snippet here (gates unchanged);
           a pane's chunk loads only when its tab is first opened -->
      {#snippet tvsDev()}
      {#if shows(who, 'devices')}{#await import('./Devices.svelte') then M}<M.default />{/await}{/if}
      {/snippet}
      {#snippet tvsApp()}
      <!-- 1.1-dev4: the TV APK this server offers to paired TVs (admins, web only, never kids; lazy chunk) -->
      {#if shows(who, 'tvapp') && !TV && !PR.k.kids[PR.active]}{#await lazy(import('./TvAppSettings.svelte'), 'tvapp') then M}<M.default />{/await}{/if}
      {/snippet}
      {#snippet tvsHelper()}
      <!-- 1.1-dev9: ADB helper token / status / deadline (admins, web only, never kids; lazy chunk) -->
      {#if shows(who, 'helper') && !TV && !PR.k.kids[PR.active]}{#await lazy(import('./HelperSettings.svelte'), 'helper', 'devices') then M}<M.default />{/await}{/if}
      {/snippet}
      {#await import('./TvsSection.svelte') then M}<M.default dev={tvsDev} app={tvsApp} helper={tvsHelper} />{/await}
      </div>
    </div>
    {/if}
    {#if peopleOn}
    <div class="grp" data-grp="people" id="set-people">
      <h2 class="gh" tabindex="-1">{t('settings.groups.people')}</h2>
      <div class="cols">
      {#if shows(who, 'profiles')}{#await import('./ProfilesSettings.svelte') then M}<M.default />{/await}{/if}
      <!-- 1.1.4-dev1: no Account box on a TV (its device token is the login: no session to show or sign out) -->
      {#if !TV}<AuthSettings />{/if}
      </div>
    </div>
    {/if}
    <div class="grp" data-grp="system" id="set-system">
      <h2 class="gh" tabindex="-1">{t('settings.groups.system')}</h2>
      <div class="cols">
      <!-- dev139: "Report a problem" queue (admins, web only; lazy chunk, its fix pickers lazy inside it) -->
      {#if shows(who, 'reports') && !TV}{#await lazy(import('./Reports.svelte'), 'report') then M}<M.default />{/await}{/if}
      {#if shows(who, 'health') && !TV}{#await lazy(import('./AccountHealth.svelte'), 'health') then M}<M.default />{/await}{/if}
      {#if shows(who, 'dsync')}
        <section>
          <h2>{t('settings.dsync.title')}</h2>
          <div class="row">
            <div class="lbl"><b>{t('settings.dsync.mode')}</b><small>{t('settings.dsync.modeHint')}</small></div>
            <div class="seg" role="group" aria-label={t('settings.dsync.mode')}>
              {#each DSYNC as v (v)}
                <button class:on={SY.dw.mode === v} aria-pressed={SY.dw.mode === v} onclick={() => pickSync(v)}>{t(`settings.dsync.m_${v}`)}</button>
              {/each}
            </div>
          </div>
          <div class="row">
            <div class="lbl">
              <b>{t('settings.dsync.now')}</b><small
                >{SY.dw.mode === 'off' ? t('settings.dsync.stateOff') : SY.dw.state === 'error' ? t('settings.dsync.stateErr', { error: SY.dw.error })
                  : SY.dw.ok ? t('settings.dsync.stateOk', { time: hm(SY.dw.ok) }) : t('settings.dsync.stateIdle')}{SY.dw.changed
                  ? ` · ${t('settings.dsync.lastChange', { time: hm(SY.dw.changed) })}` : ''}</small
              >
            </div>
            <button class="btn" disabled={SY.busy} onclick={syncClick}>{t('settings.dsync.now')}</button>
          </div>
          <div class="row">
            <div class="lbl"><b>{t('settings.dsync.details')}</b><small>{t('settings.dsync.detailsHint')}</small></div>
            <button class="btn" aria-expanded={partsOpen} onclick={() => (partsOpen = !partsOpen)}
              >{t(partsOpen ? 'settings.dsync.hide' : 'settings.dsync.show')}</button>
            {#if partsOpen}{#await import('./SyncParts.svelte') then M}<M.default />{/await}{/if}
          </div>
          {#if dsMsg}<p class="msg bad">{dsMsg}</p>{/if}
        </section>
      {/if}
      <section>
        <h2>{t('settings.data.title')}</h2>
        {#if shows(who, 'data')}
        <div class="row">
          <div class="lbl">
            <b>{t('settings.data.reindex')}</b><small>{t('settings.data.reindexHint')}</small>
          </div>
          {@render act('reindex', t('settings.rebuild'), false, '')}
        </div>
        <div class="row">
          <div class="lbl">
            <b>{t('settings.data.tmdb')}</b>
            <small>{t('settings.data.tmdbLine', { movie: fillLine(fill.movie), series: fillLine(fill.series) })}</small>
          </div>
          {@render act('tmdb-refill', t('settings.refill'), false, '')}
        </div>
        <div class="row">
          <div class="lbl"><b>{t('settings.data.posters')}</b><small>{t('settings.data.postersHint')}</small></div>
          {@render act('clear-posters', t('settings.clear'), true, t('settings.data.postersConfirm'))}
        </div>
        {/if}
        <!-- own active profile only: every signed-in user (server: auth._OPEN_ACTIONS) -->
        <div class="row">
          <div class="lbl">
            <b>{t('settings.data.continue')}</b><small>{t('settings.data.continueHint')}</small>
          </div>
          {@render act('clear-continue', t('settings.clear'), true, t('settings.data.continueConfirm'))}
        </div>
        <div class="row">
          <div class="lbl"><b>{t('settings.data.history')}</b><small>{t('settings.data.historyHint')}</small></div>
          {@render act('clear-history', t('settings.clear'), true, t('settings.data.historyConfirm'))}
        </div>
      </section>
      <!-- not on TV: no file picker, and the WebView does not save downloads -->
      {#if shows(who, 'backup')}{#if !TV}<StateIO />{/if}{/if}
      </div>
    </div>
  </div>
</div>

<style>
  .set {
    height: 100%;
    overflow-y: auto;
    padding: 4px 8px 32px;
    box-sizing: border-box;
    max-width: 860px;
  }
  /* section index: a row of buttons on top (narrow web, TV) */
  .sidx {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin: 0 0 14px;
  }
  .sidx button {
    font: inherit;
    font-size: 0.85rem;
    padding: 5px 12px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--text);
    cursor: pointer;
  }
  .sidx button:hover {
    background: var(--hover);
  }
  /* narrow web: the pill row stays on top while the page scrolls (one row, swipe sideways). CSS only, no scroll
     listener. TV keeps the plain row (D-pad lines) */
  @media (max-width: 1279.98px) {
    :global(html:not(.tv)) .sidx {
      position: sticky;
      top: 0;
      z-index: 2;
      flex-wrap: nowrap;
      overflow-x: auto;
      scrollbar-width: none;
      margin: 0 -8px 14px;
      padding: 6px 8px;
      background: var(--bg);
    }
    :global(html:not(.tv)) .sidx button {
      flex: none;
    }
    :global(html:not(.tv)) .grp {
      scroll-margin-top: 52px;
    }
  }
  .cnt {
    margin-left: 6px;
    padding: 0 6px;
    border-radius: 8px;
    background: var(--accent);
    color: #fff;
    font-size: 0.72rem;
  }
  .gh {
    margin: 22px 0 10px;
    font-size: 1.05rem;
    letter-spacing: 0;
    text-transform: none;
    color: var(--text);
    outline: none;
    scroll-margin-top: 8px;
  }
  .grp:first-child .gh {
    margin-top: 0;
  }
  /* web: each group's cards fill 1 or 2 columns, whatever fits (column-width: 2 once each column gets 440px, at any
     window width), balanced by height. A group with one card spans the full width (no blank half). TV stays one
     column (html.tv: D-pad lines). Lazy cards get the same gap as the inline ones */
  :global(html:not(.tv)) .set {
    max-width: 1680px;
  }
  :global(html:not(.tv)) .cols {
    columns: 440px 2;
    column-gap: 18px;
  }
  :global(html:not(.tv)) .cols:not(:has(> :global(:nth-child(2)))) {
    columns: auto;
  }
  :global(html:not(.tv)) .cols > :global(section) {
    break-inside: avoid;
    margin-bottom: 18px;
  }
  /* wide web screens: the index is a left column (sticky inside the page scroller) */
  @media (min-width: 1280px) {
    :global(html:not(.tv)) .set {
      display: grid;
      grid-template-columns: 160px minmax(0, 1fr);
      column-gap: 24px;
      align-items: start;
    }
    :global(html:not(.tv)) .set > h1 {
      grid-column: 1 / -1;
    }
    :global(html:not(.tv)) .sidx {
      position: sticky;
      top: 0;
      flex-direction: column;
      flex-wrap: nowrap;
    }
    :global(html:not(.tv)) .sidx button {
      text-align: left;
      border-radius: 8px;
    }
  }
  h1 {
    margin: 0 0 14px;
    font-size: 1.5rem;
  }
  section {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 4px 16px;
    margin-bottom: 18px;
  }
  h2 {
    margin: 12px 0 4px;
    font-size: 0.8rem;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px 16px;
    padding: 12px 0;
    border-top: 1px solid var(--divider);
  }
  h2 + .row {
    border-top: 0;
  }
  .lbl {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
    flex: 1 1 260px;
  }
  small {
    color: var(--muted);
    font-size: 0.8rem;
  }
  .seg {
    display: inline-flex;
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
  }
  .seg button {
    background: none;
    border: 0;
    border-left: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 12px;
    min-width: 40px;
    cursor: pointer;
  }
  .seg button:first-child {
    border-left: 0;
  }
  .seg button:hover {
    background: var(--hover);
  }
  .seg button.on {
    background: var(--accent);
    color: var(--on-accent);
    font-weight: 600;
  }
  .tog {
    width: 44px;
    height: 24px;
    border-radius: 12px;
    border: 1px solid var(--border);
    background: var(--block);
    padding: 0;
    position: relative;
    cursor: pointer;
    flex: none;
  }
  .tog span {
    position: absolute;
    top: 2px;
    left: 2px;
    width: 18px;
    height: 18px;
    border-radius: 50%;
    background: var(--muted);
    transition: transform 0.12s;
  }
  .tog.on {
    background: var(--accent);
    border-color: var(--accent);
  }
  .tog.on span {
    transform: translateX(20px);
    background: var(--on-accent);
  }
  .act {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 6px 8px;
    max-width: 100%;
  }
  select {
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--block);
    color: var(--text);
    max-width: 100%;
  }
  .btn {
    background: var(--block);
    border: 1px solid var(--border);
    color: var(--text);
    font: inherit;
    font-size: 0.85rem;
    padding: 6px 14px;
    border-radius: 8px;
    cursor: pointer;
  }
  .btn:hover:not(:disabled) {
    background: var(--block-hover);
  }
  .btn:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .btn.danger {
    color: #ff8a80;
  }
  .sure {
    font-size: 0.85rem;
    color: var(--text);
  }
  .msg {
    flex-basis: 100%;
    text-align: right;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .msg.bad {
    color: #ff8a80;
  }
  /* light theme (Settings > Layout > Theme): html.light */
  :global(html.light) .btn.danger,
  :global(html.light) .msg.bad {
    color: #bf2727;
  }

</style>
