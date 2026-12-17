<script>
  // Player toolbox (live and VOD players, TV bar too). Lazy chunk next to the track menu. One button; the
  // panel holds stream info (refreshed every 2 s only while open: no timer, no request when closed), picture
  // shape (kept per channel / for VOD, aspect.js), VOD speed and subtitle delay, sleep timer, Go live, and an
  // optional night mode (WebAudio compressor, off by default; dev93: Subtle / Balanced / Night, saved per profile). Esc / Back closes back to the button.
  // VOD: subtitles (Off + the title's text tracks, vod.ctl = VodTracks.ctl, same as the track menu) so
  // the D-pad reaches them from here too; the delay row shows while one is on.
  import { tick } from 'svelte';
  import { t, tp, locale } from './i18n.svelte.js';
  import { label, subChoices } from './tracks.js';
  import { zoom, unzoom } from './tv.js';
  import { P, T, liveState, goLive } from './player.svelte.js';
  import { DV, recNow, record, extendRec, stopRec, cancelRec, isBusy, openSeries } from './dvr.svelte.js';
  import { MODES, aspectOf, setAspect, nextMode } from './aspect.js';
  import { SLEEP, setSleep } from './sleep.svelte.js';
  import { SPEEDS, SLEEPS, ahead, infoRows, engText, statText, afrText, hdrText, webTx } from './toolbox.js';
  import { nightOk, nightOf, setNight, setAv, PRESETS } from './night.js';
  import { nightPref, saveNight, avPref, saveAv } from './nightpref.js';
  import { AV_MAX, stepAv, avKey } from './avoffset.js';
  import { AO, setAudioOnly } from './audioonly.svelte.js';

  // video(): the element; hls(): its hls.js instance or null; akey(): aspect key; vod: {info, base, used() (1.1.2.1:
  // mode playing), subs(), ctl,
  // np(): the native facade while the TV app plays (dev120), eng(): engine {n, why, arg, log}, web(why): to hls.js}
  // np(): live only (dev125): the TV app's native player facade while the sound tile plays on it (livenative.js)
  let { live = false, video, hls = () => null, np = () => null, akey, vod = null, look = 'bar' } = $props();

  let open = $state(false);
  let rows = $state.raw([]);
  let recon = $state(false);
  let dvr = $state(false);
  let aspect = $state('fit');
  let speed = $state(1);
  let delay = $state(0);
  let night = $state('off'); // dev93: preset (saved per profile)
  let av = $state(0); // dev110: A/V sync audio delay, ms (saved per profile)
  let btn;
  let panel = $state();
  let pos = $state('');
  let srv = null; // last live server stats
  let srvBusy = false;
  let srcName = '';
  let sub = $state.raw(null); // subfeed.js once loaded (VOD subtitles)
  let subs = $state.raw([]); // VOD subtitle choices (subChoices)
  // dev126: TV app native player drawing an embedded subtitle itself: 'text' = can move to server subtitles
  // (delay), 'pic' = picture subtitle (no delay), '' = n/a
  let srvSub = $state('');
  let nat = $state(false); // native player (dev120): no speed; night / A/V move the title to the web player
  let natFx = $state(false); // dev122: the app (npVer 4) runs night / A/V itself
  let hdrWarn = $state(''); // dev124: HDR row warning (transcode loses HDR, TV shows other than expected)
  let fxNa = $state(false); // dev122: ...but not on this audio (bitstream the TV cannot decode: mode.fx 'na')
  let elog = $state.raw([]); // engine choices (TV app with the native bridge)
  const sv = () => vod?.np?.() || video(); // engine the subtitles (and their delay) are on
  const fac = () => (vod ? vod.np?.() : live ? np() : null); // native facade (VOD or live) or null
  const fxOn = () => !vod || !!vod.npFx?.(); // native live = npVer 7: night / A/V in the app
  const toWeb = (w) => (vod ? vod.web(w) : fac()?.web?.(w));

  async function show() {
    open = true;
    const v = video();
    nat = !!fac();
    natFx = nat && fxOn();
    aspect = aspectOf(akey());
    speed = v?.playbackRate || 1;
    night = nightOn0(v);
    av = avPref();
    if (vod?.ctl) {
      const d = await vod.ctl.load();
      subs = subChoices(d?.subs, d?.subCur);
    }
    if (vod && vod.subs()) {
      sub = await import('./subfeed.js');
      delay = sub.subDelay(sv());
    } else sub = null;
    srvSub = vod?.srvSub?.() || '';
    if (!vod) srv = null;
    else srcVod();
    place();
    refresh();
    await tick();
    place();
    panel?.querySelector('button:not(:disabled)')?.focus();
  }
  function hide(focus = true) {
    open = false;
    if (focus) btn?.focus();
  }
  function place() {
    if (!btn) return;
    const z = zoom();
    const r = unzoom(btn.getBoundingClientRect(), z);
    const vw = innerWidth / z;
    const vh = innerHeight / z;
    const w = Math.min(340, vw - 16);
    const left = Math.max(8, Math.min(r.right - w, vw - w - 8));
    const up = r.top > vh - r.bottom;
    const max = Math.max(140, (up ? r.top : vh - r.bottom) - 16);
    pos = `left:${left}px;width:${w}px;max-height:${max}px;` + (up ? `bottom:${vh - r.top + 6}px` : `top:${r.bottom + 6}px`);
  }

  async function srcVod() {
    try {
      const sm = await import('./sources.js');
      const st = sm.peek(vod.base) || (await sm.cached(vod.base));
      const a = st?.actual ?? vod.info?.acct;
      srcName = (a != null && sm.nameOf(vod.base, a)) || '';
      if (open) refresh(false);
    } catch {}
  }
  async function server() {
    const ch = T[P.active].ch;
    if (!ch || srvBusy) return;
    srvBusy = true;
    try {
      const r = await fetch(`/api/live/${ch.id}/info`, { cache: 'no-store' });
      srv = r.ok ? await r.json() : null;
    } catch {
      srv = null;
    } finally {
      srvBusy = false;
    }
    if (open) refresh(false);
  }
  // ask: also ask the server (live) - the local numbers are cheap, read on every tick
  function refresh(ask = true) {
    const f = fac();
    const v = f || video();
    if (!v) return;
    const q = v.getVideoPlaybackQuality?.();
    const h = f ? null : hls();
    const lv = h?.levels?.[h.currentLevel] ?? h?.levels?.[0];
    const e = vod ? vod.eng?.() : f?.eng;
    fxNa = f?.mode?.fx === 'na';
    // 1.1.2: web player: the server's HDR transcode note (hdr_tx: tone-mapped / pale / DV colours) as the SDR it plays
    // 1.1.2.1: only while the web player really plays transcode (auto, a hand pick or a fallback): read every tick
    const wt = f ? null : webTx(vod?.info, vod?.used?.());
    const hd = f ? hdrText(f.mode, vod?.info?.native, t) : wt ? hdrText({ hout: 'sdr' }, wt, t) : null;
    hdrWarn = hd?.warn || '';
    elog = e?.log?.slice(-4) || [];
    rows = infoRows({
      el: { w: v.videoWidth, h: v.videoHeight, dropped: q?.droppedVideoFrames ?? 0, total: q?.totalVideoFrames ?? 0, buf: ahead(v.buffered, v.currentTime) },
      hls: lv ? { bitrate: lv.bitrate, vcodec: lv.videoCodec, acodec: lv.audioCodec } : null,
      live: live ? srv : null,
      vod: vod?.info ?? null,
      src: srcName,
      eng: engText(e, t),
      np: f?.mode,
      st: statText(f?.stats, t, tp),
      afr: afrText(f?.mode, t),
      hdr: hd?.text || '',
    });
    recon = !!(live && srv?.reconnecting);
    dvr = !!(live && liveState()?.dvr);
    if (ask && live) server();
  }
  $effect(() => {
    if (!open) return;
    const iv = setInterval(refresh, 2000);
    return () => clearInterval(iv);
  });
  // outside click / resize closes (as the track menu)
  $effect(() => {
    if (!open) return;
    const down = (e) => !panel?.contains(e.target) && !btn?.contains(e.target) && hide(false);
    const away = () => hide(false);
    addEventListener('pointerdown', down, true);
    addEventListener('resize', away);
    return () => {
      removeEventListener('pointerdown', down, true);
      removeEventListener('resize', away);
    };
  });

  function key(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      hide();
    } else if (e.key === ' ' || e.key === 'Enter') {
      // handled here: the players' own Space (play/pause) must not see it
      e.preventDefault();
      e.stopPropagation();
      if (document.activeElement instanceof HTMLButtonElement && panel.contains(document.activeElement)) document.activeElement.click();
    }
  }
  // focus leaving the panel (Tab, D-pad down to the bar) closes it
  const out = (e) => e.relatedTarget && !panel?.contains(e.relatedTarget) && e.relatedTarget !== btn && hide(false);
  function btnKey(e) {
    if (e.key === ' ' || e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      open ? hide() : show();
    }
  }

  const pickAspect = (m) => ((aspect = m), setAspect(akey(), m, video()), fac()?.aspect?.(m)); // dev132: native too (npVer 8)
  function pickSpeed(x) {
    const v = video();
    if (!v) return;
    v.preservesPitch = true; // dev93: said, not left to the browser default (0.5x speech stays natural)
    v.defaultPlaybackRate = v.playbackRate = speed = x; // default: kept over a new src (source / mode switch)
  }
  async function pickSub(id) {
    vod.ctl.pickSub(id);
    subs = subs.map((c) => ({ ...c, on: c.id === id }));
    srvSub = vod?.srvSub?.() || '';
    if (id < 0) return (sub = null);
    sub ||= await import('./subfeed.js');
    delay = sub.subDelay(sv());
  }
  const subName = (c) => (c.off ? t('tracks.off') : label(c.track, locale()) || t('tracks.track', { n: c.id + 1 }));
  const moveDelay = (by) => sub && (delay = sub.setSubDelay(sv(), delay + by));
  // the element's own preset when it has a graph, else the profile's (a start before the first tap runs untouched)
  const nightOn0 = (v) => (nightOf(v) !== 'off' ? nightOf(v) : nightPref());
  // native player: saved, and the app applies it (npVer 4, dev122); an older app: on = the web player takes over
  const pickNight = (p) => {
    const f = fac();
    if (!f) return setNight(video(), p) && ((night = p), saveNight(p));
    night = p;
    saveNight(p);
    if (fxOn()) f.night(p);
    else if (p !== 'off') toWeb('night');
  };
  // dev110: A/V sync. The slider takes Left / Right (TV D-pad too: the key stops here, focus stays), -/+ buttons
  // for the mouse, Reset. A failed graph (no WebAudio) keeps the old value.
  const pickAvMs = (ms) => {
    const f = fac();
    if (!f) return setAv(video(), ms) && ((av = ms), saveAv(ms));
    av = ms;
    saveAv(ms);
    if (fxOn()) f.avDelay(ms);
    else if (ms > 0) toWeb('av');
  };
  function avKeydown(e) {
    const n = avKey(e.key, av);
    if (n == null) return;
    e.preventDefault();
    e.stopPropagation();
    if (n !== av) pickAvMs(n);
  }
  const clock = (ms) => new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const clockS = (ms) => new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
</script>

<button
  bind:this={btn}
  class="tbtn {look}"
  aria-haspopup="dialog"
  aria-expanded={open}
  aria-label={t('tools.button')}
  title={t('tools.button')}
  onpointerdown={(e) => e.stopPropagation()}
  onclick={() => (open ? hide() : show())}
  onkeydown={btnKey}
>
  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h4M12 17h8M16 5v4M10 15v4" /></svg>
</button>

{#if open}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <div
    bind:this={panel}
    class="tbox"
    role="dialog"
    tabindex="-1"
    aria-label={t('tools.button')}
    style={pos}
    onkeydown={key}
    onfocusout={out}
    onpointerdown={(e) => e.stopPropagation()}
  >
    <section>
      <b>{t('tools.info')}</b>
      {#if rows.length}
        <dl>
          {#each rows as [k, v] (k)}<dt>{t(`tools.row.${k}`)}</dt><dd>{v}</dd>{/each}
        </dl>
      {:else}
        <p class="hint">{t('tools.noInfo')}</p>
      {/if}
      {#if elog.length}<p class="hint">{#each elog as l, k (k)}{clockS(l.at)} {engText(l, t)}<br />{/each}</p>{/if}
      {#if hdrWarn}<p class="warn">{hdrWarn}</p>{/if}
      {#if recon}<p class="warn">{t('tools.reconnecting')}</p>{/if}
    </section>

    {#if live}
      <section class="row">
        <button class="wide" disabled={!dvr} onclick={() => (goLive(), (dvr = false))}>{t(dvr ? 'tools.goLive' : 'tools.atLive')}</button>
      </section>
    {/if}
    {#if live && DV.ok && T[P.active].ch}
      <!-- dev97 DVR: Record (now to the programme end), while recording Extend +30 / Stop -->
      {@const ch = T[P.active].ch}
      {@const m = recNow(ch.id)}
      {#if !m}
        <section class="row"><button class="wide" disabled={isBusy({ ch: ch.id })} onclick={() => (record({ ch: ch.id, title: ch.name }), hide())}>{t('tools.rec')}</button></section>
      {:else if !m.rec}
        <section class="row"><button class="wide" disabled={isBusy({ id: m.id })} onclick={() => (cancelRec(m.id), hide())}>{t('tools.recCancel')}</button></section>
      {:else}
        <div class="row chips" style="--n:2">
          <button disabled={isBusy({ id: m.id })} onclick={() => extendRec(m.id, 30)}>{t('tools.recExtend')}</button>
          <button disabled={isBusy({ id: m.id })} onclick={() => (stopRec(m.id), hide())}>{t('tools.recStop')}</button>
        </div>
      {/if}
      <!-- dev103: Record series (the dialog asks the server what is on now; no programme = it says so) -->
      <section class="row"><button class="wide" onclick={() => (hide(), openSeries({ ch: ch.id, channel: ch.name }))}>{t('tools.recSeries')}</button></section>
    {/if}

    <section>
      <div class="head">
        <b>{t('tools.aspect')}</b>
        <!-- dev93: one OK press steps through every shape (TV: focus stays on this button); dev94: a small cycle
             icon on the title row, not a wide bar -->
        <button
          class="cyc"
          onclick={() => pickAspect(nextMode(aspect))}
          aria-label={t('tools.aspectNext', { mode: t(`tools.mode.${nextMode(aspect)}`) })}
          title={t('tools.aspectNext', { mode: t(`tools.mode.${nextMode(aspect)}`) })}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 12a8 8 0 0 1-14 5.3M4 12a8 8 0 0 1 14-5.3M18 3v4h-4M6 21v-4h4" /></svg>
        </button>
      </div>
      <div class="row chips" style="--n:3">
        {#each MODES as m (m)}
          <button aria-pressed={aspect === m} onclick={() => pickAspect(m)}>{t(`tools.mode.${m}`)}</button>
        {/each}
      </div>
      <p class="hint">{t(live ? 'tools.aspectCh' : 'tools.aspectVod')}</p>
    </section>

    {#if vod}
      {#if !nat}
        <section>
          <b>{t('tools.speed')}</b>
          <div class="row chips" style="--n:3">
            {#each SPEEDS as x (x)}
              <button aria-pressed={speed === x} onclick={() => pickSpeed(x)}>{x}×</button>
            {/each}
          </div>
        </section>
      {/if}
      {#if vod.ctl}
        <section>
          <b>{t('tracks.subs')}</b>
          <div class="row">
            {#each subs as c (c.id)}
              <button aria-pressed={c.on} onclick={() => pickSub(c.id)}>{subName(c)}{c.track?.forced ? ` (${t('tracks.forced')})` : ''}</button>
            {/each}
          </div>
          {#if subs.length < 2}<p class="hint">{t('tracks.noSubs')}</p>{/if}
        </section>
      {/if}
      {#if sub}
        <section>
          <b>{t('tools.subDelay')}</b>
          <div class="row">
            <button onclick={() => moveDelay(-0.25)} aria-label={t('tools.earlier')}>−0.25</button>
            <span class="val">{delay > 0 ? '+' : ''}{delay.toFixed(2)} s</span>
            <button onclick={() => moveDelay(0.25)} aria-label={t('tools.later')}>+0.25</button>
          </div>
        </section>
      {:else if srvSub}
        <!-- dev126: Media3 has no subtitle offset: shifting an embedded one = server subtitles (remux) -->
        <section>
          <b>{t('tools.subDelay')}</b>
          {#if srvSub === 'text'}
            <button class="wide" onclick={() => (hide(), vod.srvSubUse())}>{t('tools.srvSubs')}</button>
            <p class="hint">{t('tools.srvSubsHint')}</p>
          {:else}<p class="hint">{t('tools.srvSubsPic')}</p>{/if}
        </section>
      {/if}
    {/if}

    <section>
      <b>{t('tools.sleep')}</b>
      <div class="row chips" style="--n:{SLEEPS.length}">
        {#each SLEEPS as n (n)}
          <button aria-pressed={n === 0 ? !SLEEP.at : false} onclick={() => setSleep(n)}>{n ? t('tools.sleepMin', { n }) : t('tools.sleepOff')}</button>
        {/each}
      </div>
      {#if SLEEP.at}<p class="hint">{t('tools.sleepAt', { time: clock(SLEEP.at) })}</p>{/if}
    </section>

    <!-- dev110: audio only (this session): video hidden, logo / poster + title over it -->
    <section class="row">
      <button class="wide" aria-pressed={AO.on} onclick={() => setAudioOnly(!AO.on)}>{t(AO.on ? 'tools.audioOnlyOff' : 'tools.audioOnly')}</button>
    </section>

    {#if nightOk()}
      <section>
        <b>{t('tools.avSync')}</b>
        <div class="row av">
          <button onclick={() => pickAvMs(stepAv(av, -1))} aria-label={t('tools.avLess')}>−</button>
          <span
            class="val avs"
            role="slider"
            tabindex="0"
            aria-label={t('tools.avSync')}
            aria-valuemin="0"
            aria-valuemax={AV_MAX}
            aria-valuenow={av}
            aria-valuetext={t('tools.avVal', { ms: av })}
            onkeydown={avKeydown}>{av ? `+${av}` : 0} ms</span
          >
          <button onclick={() => pickAvMs(stepAv(av, 1))} aria-label={t('tools.avMore')}>+</button>
          <button onclick={() => pickAvMs(0)} aria-disabled={!av}>{t('settings.reset')}</button>
        </div>
        <p class="hint">{t('tools.avHint')}</p>
        {#if nat && !natFx}<p class="hint">{t('tools.avWeb')}</p>{/if}
        {#if natFx && fxNa && av > 0}<p class="hint">{t('tools.fxNa')}</p><button class="wide" onclick={() => toWeb('fx')}>{t('tools.fxWeb')}</button>{/if}
      </section>
      <section>
        <b>{t('tools.night')}</b>
        <div class="row chips" style="--n:{PRESETS.length}">
          {#each PRESETS as p (p)}
            <button aria-pressed={night === p} onclick={() => pickNight(p)}>{t(`tools.nightP.${p}`)}</button>
          {/each}
        </div>
        <p class="hint">{t('tools.nightHint')}</p>
        {#if nat && !natFx}<p class="hint">{t('tools.nightWeb')}</p>{/if}
        {#if natFx && fxNa && night !== 'off'}<p class="hint">{t('tools.fxNa')}</p><button class="wide" onclick={() => toWeb('fx')}>{t('tools.fxWeb')}</button>{/if}
      </section>
    {/if}
  </div>
{/if}

<style>
  .tbtn {
    display: inline-grid;
    place-items: center;
    padding: 0;
    border: 0;
    border-radius: 8px;
    font: inherit;
    cursor: pointer;
    color: #fff;
  }
  .tbtn.bar {
    padding: 5px 10px;
    background: rgba(255, 255, 255, 0.12);
  }
  .tbtn.bar:hover,
  .tbtn.bar[aria-expanded='true'] {
    background: rgba(255, 255, 255, 0.24);
  }
  .tbtn.overlay {
    width: 30px;
    height: 30px;
    background: none;
  }
  .tbtn.overlay:hover,
  .tbtn.overlay[aria-expanded='true'] {
    background: rgba(255, 255, 255, 0.15);
  }
  .tbtn:focus-visible {
    outline: 2px solid var(--accent, #4c8dff);
    outline-offset: 1px;
  }
  .tbtn svg {
    width: 18px;
    height: 18px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
  }
  .tbox {
    position: fixed;
    z-index: 200;
    overflow-y: auto;
    padding: 6px 10px 10px;
    border-radius: 10px;
    border: 1px solid var(--border, #333);
    background: var(--surface, #161616);
    color: var(--text, #fff);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5);
    font-size: 0.85rem;
  }
  section + section {
    margin-top: 6px;
    padding-top: 6px;
    border-top: 1px solid var(--divider, #2a2a2a);
  }
  b {
    display: block;
    padding: 4px 0;
    font-size: 0.75rem;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted, #aaa);
  }
  dl {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 2px 12px;
    margin: 0;
  }
  dt {
    color: var(--muted, #aaa);
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
    font-variant-numeric: tabular-nums;
  }
  .row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .row button {
    padding: 6px 10px;
    border: 0;
    border-radius: 6px;
    background: rgba(255, 255, 255, 0.1);
    color: inherit;
    font: inherit;
    cursor: pointer;
  }
  .row button.wide {
    flex: 1;
  }
  /* dev94: equal chips, one even grid per section (Picture / Speed 3 x 2, Sleep / Night one row) */
  .row.chips {
    display: grid;
    grid-template-columns: repeat(var(--n, 3), minmax(0, 1fr));
  }
  .row.chips button {
    min-height: 32px;
    padding: 6px 4px;
    text-align: center;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .cyc {
    display: inline-grid;
    place-items: center;
    width: 28px;
    height: 28px;
    padding: 0;
    border: 0;
    border-radius: 6px;
    background: rgba(255, 255, 255, 0.1);
    color: inherit;
    cursor: pointer;
  }
  .cyc:hover,
  .cyc:focus-visible {
    background: rgba(255, 255, 255, 0.2);
    outline: none;
  }
  .cyc:focus-visible {
    box-shadow: inset 0 0 0 2px var(--accent, #4c8dff);
  }
  .cyc svg {
    width: 16px;
    height: 16px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .row button:hover,
  .row button:focus-visible {
    background: rgba(255, 255, 255, 0.2);
    outline: none;
  }
  .row button:focus-visible {
    box-shadow: inset 0 0 0 2px var(--accent, #4c8dff);
  }
  .row button[aria-pressed='true'] {
    background: var(--accent, #4c8dff);
    color: #fff;
  }
  .row button:disabled {
    opacity: 0.5;
    cursor: default;
  }
  .val {
    min-width: 5em;
    text-align: center;
    font-variant-numeric: tabular-nums;
  }
  .avs {
    padding: 4px 6px;
    border-radius: 6px;
    cursor: ew-resize;
  }
  .avs:focus-visible {
    outline: 2px solid var(--accent, #4c8dff);
  }
  .hint,
  .warn {
    margin: 4px 0 0;
    font-size: 0.75rem;
    color: var(--muted, #aaa);
  }
  .warn {
    color: #f6b26b;
  }
</style>
