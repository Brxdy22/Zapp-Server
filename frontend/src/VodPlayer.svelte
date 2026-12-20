<script>
  // Movie / episode player (own lazy chunk), mounted by App while one is on.
  // full: page-size overlay on the play route; else a floating mini player
  // (drag, resize, seek on hover) that keeps playing on every other page.
  // The <video> is never remounted between the two. Closing the tab releases
  // the stream (pagehide). Modes: direct = <video src> on the byte proxy
  // (Range), remux/transcode = HLS VOD via hls.js. Volume/mute shared with
  // the live player (zapp.volume). Episodes: Next episode button, auto-advance
  // (Settings: autoplay next) with a short countdown at the end, last episode per series.
  // Resume: the position goes to POST /api/vod/resume every REPORT ms while playing and on pause, end
  // and close (one tiny request, never on the stream path); an in-progress title (info.resume from
  // /info) starts at its saved spot (hls.js startPosition, or one seek for direct play), unless the
  // title page asked "Play from start" (FS); a mode switch keeps the current spot.
  import { untrack } from 'svelte';
  import { innerWidth, innerHeight } from 'svelte/reactivity/window';
  import { TV, zoom, NOPOSTER, rectScale } from './tv.js';
  import { afterPaint, rectLive } from './livegate.js';
  import { vodBuf } from './tvbuf.js';
  import { keepsLevel } from './tvvol.js';
  import { openActs, muted } from './watch.svelte.js';
  import { P, save, exit as exitLive } from './player.svelte.js';
  import { V, FS, SRC, seed, play as expandTo, playHash, setLastEp } from './vod.svelte.js';
  import { S, UI, setSetting } from './settings.svelte.js';
  import { mediaAction, seekDir, holdTarget } from './vodkeys.js';
  import { fsAct } from './vodfs.js'; // dev102: full screen always on the stage (Zapp controls)
  import { castKind, CAST, castWatch, castPick, castAlt } from './cast.svelte.js'; // dev113 Cast / AirPlay
  import { vodMedia } from './media.svelte.js'; // media keys / lock screen + P key picture in picture
  import { pipOk, PIP, togglePip } from './pip.svelte.js';
  import { t as tt, lazy } from './i18n.svelte.js';
  import { VodTracks } from './vodtracks.svelte.js';
  import { applyAspect, aspectOf, cycleAspect, aspectOsd } from './aspect.js';
  import { nightStart, nightPref, avPref } from './nightpref.js';
  import { AO, aoRegister, aoStart } from './audioonly.svelte.js';
  import { aoImg } from './audioonly.js';
  import Loader from './Loader.svelte';
  import { createRetry, kindOf, upOf, STALL_MS, STEADY_MS, START_MS } from './vodretry.js';
  import { followPlay } from './moved.js';
  import { P as PR } from './profiles.svelte.js';
  import { putPref } from './prefput.js';
  import { srvWeb, ptAfr } from './tvcfg.js'; // 1.1.4-dev1 server-pushed TV config: engine web
  import { ffSend } from './ffmetric.js'; // 1.2.1-dev1 first-frame metric (paired TV only)
  import { plan as skipPlan, showing, autoSkip, creditsUp, target as skipTarget, learn, learnKey, btnKey, toNext, carryDone, GRACE, ADJUST_MS } from './skipmarks.js';

  let { id, kind = 'movie', full = true } = $props();
  // svelte-ignore state_referenced_locally (App remounts the player per title)
  const ep = kind === 'episode';
  // svelte-ignore state_referenced_locally
  const rec = kind === 'rec'; // dev99 DVR recording: /api/dvr/<id> (finished = remux like a movie, in progress = live HLS)
  // svelte-ignore state_referenced_locally
  const base = rec ? `/api/dvr/${id}` : `/api/vod/${ep ? 'episodes' : 'movies'}/${id}`;
  // Viewer id: this player's own server session, so two players of one title (web + TV) never clash
  const vid = Math.random().toString(36).slice(2, 10);

  const STEPS = [10, 15, 20, 30];
  const step = $derived(S.skipStep); // Settings tab value, shared with the live seek bar

  let vel; // the <video> element
  // the engine: vel, or (dev119) the native facade (nativeplay.js) while the TV app's Media3 player plays
  let video;
  let nv = null; // native facade while it plays
  let npm = null; // nativeplay.js once loaded (TV app with the np bridge + its Native (beta) switch only)
  let webOnly = false; // native failed before a first frame (or left full screen): this title stays on hls.js
  // dev126: the viewer picked server subtitles (to shift an embedded one): native plays the HLS remux (the
  // server writes the text track as WebVTT, audio copied when the TV takes it) instead of direct, for this title
  let srvSub = false;
  // TV app with the np bridge (a web browser stops at TV: one const)
  const npApp = () => TV && !rec && typeof window.ZappApp?.np === 'function';
  // dev120: engine of this play + why web (toolbox "Player" row + its short log; TV app with the bridge only)
  let eng = $state.raw(null); // {n: native, why, arg}
  const engLog = []; // last 6 {at, n, why, arg}
  function engSet(n, why = '', arg = '') {
    if (eng && eng.n === n && eng.why === why && eng.arg === arg) return;
    eng = { n, why, arg: String(arg || '') };
    engLog.push({ at: Date.now(), ...eng });
    if (engLog.length > 6) engLog.shift();
    console.info('zapp engine', n ? 'native' : 'web', why, arg);
  }
  let info = $state(null);
  let mode = $state('auto'); // requested
  let used = $state(''); // mode actually playing
  let status = $state(tt('vod.probing'));
  let alt = $state(null); // dev149: {account, name} another source offered after a picked one failed (asks, never switches alone)
  let error = $state(''); // plain-language message (translated when it happens)
  let errDetail = $state(''); // technical detail, small print under it
  let paused = $state(true);
  let cur = $state(0);
  let dur = $state(0);
  let buffering = $state(false);
  let startMs = $state(0);
  let drag = $state(null);
  let idle = $state(false);
  let hls = null;
  $effect(() => aoRegister(() => hls)); // dev110: the audio-only toggle reaches this hls.js (unregisters on unmount)
  // svelte-ignore state_referenced_locally
  const tr = new VodTracks(base, vid); // audio / subtitle choice (tracks menu)
  const tctl = tr.ctl(() => pickMode(mode), () => used); // track menu + toolbox subtitles
  let osOpen = $state(false); // dev114: online subtitle search dialog (lazy SubSearch.svelte)
  tctl.openSearch = () => (osOpen = true);
  function osClose() {
    osOpen = false;
    // focus back on the tracks button (never <body>); TV with the controls gone: the stage
    queueMicrotask(() => (root?.querySelector('.ctl .tbtn') || stageEl)?.focus({ preventScroll: true }));
  }
  let t0 = 0;
  let token = 0;
  let ended = $state(false);
  let cd = $state(0); // auto-advance countdown (s)
  let cdT = 0;
  const auto = $derived(S.autoNext);
  const REPORT = 15000;
  let resumeAt = 0; // seconds; applied once on the first start
  let resumed = $state(0); // > 0: started from a saved spot (Start over shown for a while)
  let resumedT = 0;
  let quiet = false; // resumeAt is a mode switch's spot: no Start over prompt
  let srcOpen = $state(false); // Source picker (SourcePick.svelte, lazy)
  let srcTries = 0; // automatic source fallbacks for this title
  let srcOn = $state(false); // picker mounted (stays through a source switch's new probe)
  let want = $state.raw(null); // {account, name} just picked: told when another source plays instead
  let switching = false; // a pick is being posted: the old stream's errors are not source failures
  let note = $state(''); // short notice (source switch / fallback)
  // Auto retry (vodretry.js): a failure tries again by itself (old session released first, same spot, same
  // mode + tracks); the error shows only after the cap. Idle on the happy path (no timers while it plays).
  const rt = createRetry();
  let retryT = 0;
  let retryI = 0; // loop round countdown (1 s, only while a round waits)
  let stallT = 0;
  let startT = 0; // dev78: start watchdog (no first frame in START_MS: never an endless "Starting")
  let retrying = false; // a retry runs: "Retrying…" until it plays
  let failTok = -1; // token of the stream whose failure is being handled (one at a time)
  let lastPos = 0; // last real playing spot (s): the retry's start point
  let steadyAt = 0; // playing smoothly since (ms): counts reset after STEADY_MS
  let noteT = 0;
  function showNote(m) {
    note = m;
    clearTimeout(noteT);
    noteT = setTimeout(() => (note = ''), 6000);
  }
  let lastRep = 0;
  let lastSent = -1;
  // svelte-ignore state_referenced_locally
  const rkind = rec ? 'rec' : ep ? 'episode' : 'movie';
  // svelte-ignore state_referenced_locally
  const fsKey = `${rkind}:${id}`;
  // "Play from start" asked for this title (FS, set by the title pages): consumed once
  const fromStart = () => FS.key === fsKey && ((FS.key = ''), true);
  // dev116: ev (play | pause | stop) rides on the same report; the server scrobbles it for a profile linked to
  // Trakt (no extra request here, nothing for recordings)
  let lastEv = '';
  function report(beacon = false, end = false, stop = false) {
    if (!video || !startMs) return; // nothing played yet (or a resume seek still pending)
    // 1.1.2: taken out of Continue watching while open here: no reports (a newer one would put it back) until a
    // new play starts (watch.svelte.js MUTE)
    if (!rec && muted(rkind === 'movie' ? `movie:${+id}` : info?.series ? `series:${+info.series}` : `episode:${+id}`)) return;
    const d = total();
    const p = end ? d : video.currentTime;
    const ev = end || stop ? 'stop' : video.paused ? 'pause' : 'play';
    if (!(d > 0) || !(p > 0) || (Math.abs(p - lastSent) < 1 && ev === lastEv)) return;
    lastSent = p;
    lastEv = ev;
    lastRep = performance.now();
    const body = JSON.stringify(rec ? { pos: Math.round(p), dur: Math.round(d) } : { kind: rkind, id: +id, sid: info?.series ?? null, pos: Math.round(p), dur: Math.round(d), ev });
    const to = rec ? `${base}/resume` : '/api/vod/resume';
    if (beacon && navigator.sendBeacon?.(to, body)) return;
    fetch(to, { method: 'POST', body, keepalive: true, headers: { 'Content-Type': 'application/json' } }).catch(() => {});
  }
  // dev112 skip intro / recap / credits (skipmarks.js): plan built once per title from info.marks (+ the
  // learned intro of the series + season, or a plain Skip intro on episodes); timeupdate only compares <= 7
  // ranges and writes state when the shown mark changes. Off: Settings > Skip buttons (prefs skipBtn).
  // 1.1.3: episodes ask .../marks once after /info (IntroDB marks, server-local data; the play never waits for it),
  // once more ~2.5 s later when the server is still loading the series ids (pending); the plan is rebuilt, used
  // buttons stay used. IntroDB credits show a Next episode / Skip credits button (no countdown unless auto-skip).
  const skipOn = $derived(PR.prefs?.skipBtn !== false);
  let skipP = [];
  let skipDone = new Set();
  let skipI = $state(-1); // mark whose button shows (-1 none)
  let credits = $state(false); // credits started: the Up Next countdown runs before the end
  let credAt = 0;
  let pend = null; // {key, s, e, until}: a learned intro waiting ADJUST_MS for a correcting seek
  let pendT = 0;
  let marksT = 0;
  const skipOpts = (marks, none) => ({ marks, none, ep, key: ep ? learnKey(info?.series, info?.season) : '', learned: PR.prefs?.skipLearn, jump: PR.prefs?.skipJump });
  function skipInit(my) {
    clearTimeout(marksT);
    skipDone = new Set();
    skipI = -1;
    credits = false;
    skipP = rec || !info ? [] : skipPlan(skipOpts(info.marks));
    if (ep && !rec && info && my != null) loadMarks(my, 0);
  }
  async function loadMarks(my, n) {
    try {
      const r = await fetch(`${base}/marks`);
      const d = r.ok ? await r.json() : null;
      if (my !== token || !info || !d || !Array.isArray(d.marks)) return;
      const np = skipPlan(skipOpts(d.marks, d.none));
      skipDone = carryDone(skipP, skipDone, np);
      skipP = np;
      skipI = -1;
      if (d.pending && n < 1) marksT = setTimeout(() => my === token && loadMarks(my, n + 1), 2500);
    } catch {
      /* offline / old server: chapters + learned + plain jump as before */
    }
  }
  function skipTick(t) {
    if (!skipP.length) return;
    if (credits && t < credAt - GRACE) ((credits = false), stopCd()); // sought back out of the credits
    if (!skipOn) return skipI !== -1 && (skipI = -1);
    const aOn = PR.prefs?.skipAuto === true;
    const a = autoSkip(skipP, t, skipDone, aOn);
    if (a >= 0) {
      skipDone.add(a);
      skipI = -1;
      seek(skipP[a].to);
      return;
    }
    let i = showing(skipP, t, skipDone);
    const m = i >= 0 ? skipP[i] : null;
    if (m?.type === 'credits' && ep && info?.next && auto && (m.src !== 'introdb' || aOn)) {
      i = -1; // Up Next on: no Skip credits button, the countdown starts with the (chapter) credits
      if (creditsUp(m, t, info.next, auto, aOn) && !credits) {
        skipDone.add(skipP.indexOf(m));
        credits = true;
        credAt = m.start;
        clearInterval(cdT);
        cd = 8;
        cdT = setInterval(() => --cd <= 0 && goNext(), 1000);
      }
    }
    if (i !== skipI) skipI = i;
  }
  function doSkip() {
    const i = skipI;
    if (i < 0 || !video) return;
    const m = skipP[i];
    const t = video.currentTime;
    skipDone.add(i);
    skipI = -1;
    if (ep && toNext(m, info?.next)) return goNext(); // 1.1.3 credits: Next episode
    const to = skipTarget(m, t);
    const key = ep && m.type === 'intro' && m.src !== 'chapter' ? learnKey(info?.series, info?.season) : '';
    if (key) {
      commitLearn();
      // learned = the LENGTH from the press (an IntroDB intro: from its start); the next plain skip jumps that far
      pend = { key, s: m.src === 'introdb' ? Math.max(t, m.start) : t, e: to, until: performance.now() + ADJUST_MS };
      pendT = setTimeout(commitLearn, ADJUST_MS);
    }
    seek(to);
  }
  function onSeeked() {
    if (!pend || performance.now() > pend.until) return;
    pend.e = video.currentTime; // 1.1.3: any seek (back too) is a correction; before the press = no intro (learn() drops it)
  }
  function commitLearn() {
    clearTimeout(pendT);
    const p = pend;
    pend = null;
    const n = p && learn(PR.prefs?.skipLearn, p.key, p.s, p.e);
    if (n) putPref('skipLearn', n);
  }
  $effect(() => () => (clearTimeout(marksT), commitLearn()));
  // Engine events (the <video> element's, and the same handlers on the native facade)
  const onPlay = () => ((paused = false), (ended = false), stopCd(), wake());
  const onPause = () => ((paused = true), (idle = false), clearTimeout(stallT), video.ended || report());
  function onPlaying() {
    buffering = false;
    status = '';
    retrying = false;
    clearTimeout(stallT);
    clearTimeout(startT);
    steadyAt = performance.now();
    if (!startMs) {
      startMs = Math.round(performance.now() - t0);
      // 1.2.1-dev1: web engine first frame (native: nativeplay.js sends from the app's stats), fire-and-forget
      if (video !== nv) ffSend({ eng: 'web', kind: 'vod', ff: startMs });
    }
    if (srcOn) checkActual();
  }
  const onWaiting = () => ((buffering = true), (steadyAt = 0), armStall());
  const onDur = () => isFinite(video.duration) && video.duration > 0 && (dur = video.duration);
  function onTime() {
    cur = video.currentTime;
    skipTick(cur);
    if (cur > 0) lastPos = cur;
    if (steadyAt && rt.tries && performance.now() - steadyAt > STEADY_MS) rt.reset();
    if (!video.paused && performance.now() - lastRep > REPORT) report();
  }
  // the same handlers on the native facade (its error goes to npErr)
  const npEv = { play: onPlay, pause: onPause, playing: onPlaying, waiting: onWaiting, timeupdate: onTime, loadedmetadata: onMeta, durationchange: onDur, error: () => npErr(), ended: onEnded, seeked: onSeeked, tracks: () => tr.nd && npm.syncTracks(tr, nv, info?.tracks, nv.tracks) };
  function onMeta() {
    if (!resumeAt) return;
    if (Math.abs(video.currentTime - resumeAt) > 5) video.currentTime = resumeAt; // direct play / native HLS
    if (!quiet) resumed = resumeAt;
    resumeAt = 0;
    quiet = false;
    if (!resumed) return;
    clearTimeout(resumedT);
    resumedT = setTimeout(() => (resumed = 0), 12000);
  }
  function startOver() {
    resumed = 0;
    clearTimeout(resumedT);
    seek(0);
  }
  function toggleAuto() {
    setSetting('autoNext', !auto);
    if (!S.autoNext) stopCd();
  }
  function stopCd() {
    clearInterval(cdT);
    cd = 0;
  }
  function onEnded() {
    ended = true;
    report(false, true);
    if (!ep || !info?.series) return;
    setLastEp(info.series, id, true);
    if (info.next && auto) {
      cd = 8;
      cdT = setInterval(() => --cd <= 0 && goNext(), 1000);
    }
  }
  // Next episode: same player spot (full page or mini), old stream released by the remount
  function goNext() {
    stopCd();
    const n = info?.next;
    if (!n) return;
    if (info.series) setLastEp(info.series, id, true);
    if (full) location.replace(playHash('episode', n.id));
    else {
      V.kind = 'episode';
      V.id = n.id;
    }
  }

  const release = (beacon) => {
    const url = `${base}/release?v=${vid}`;
    if (beacon && navigator.sendBeacon?.(url)) return Promise.resolve();
    return fetch(url, { method: 'POST', keepalive: true }).catch(() => {});
  };

  function teardown() {
    token++;
    used = ''; // a late error event of the old stream is ignored (onError)
    clearTimeout(retryT);
    clearInterval(retryI);
    clearTimeout(stallT);
    clearTimeout(startT);
    steadyAt = 0;
    tr.detach();
    tr.native(); // web lists again (native direct may have listed bitmap / Exo tracks)
    hls?.destroy();
    hls = null;
    unwatch();
    if (nv) nv.stop(); // the app's player stops + releases, the page background comes back
    nv = null;
    video = vel;
    if (video) {
      video.removeAttribute('src');
      video.load();
    }
  }

  async function start(m = mode) {
    teardown();
    const my = token;
    error = errDetail = '';
    used = '';
    startMs = 0;
    status = tt(retrying ? 'vod.retrying' : info ? 'vod.starting' : 'vod.probing');
    t0 = performance.now();
    startT = setTimeout(() => {
      if (my === token && !startMs && video && !video.paused) video === nv ? toWeb(true, 'err', 'start') : fail('net', tt('vod.err.start'), 'no first frame');
    }, START_MS);
    try {
      // dev119: native possible here: /info carries the device caps (the server's native plan comes back)
      let cap = '';
      if (TV && rec && typeof window.ZappApp?.np === 'function') engSet(false, 'rec'); // dev122: said, not silent
      if (npApp() && !webOnly) {
        // 1.1.4-dev1: srv = the server's TV config says web player for this TV (tvcfg.js)
        const why = !full ? 'full' : m !== 'auto' ? 'mode' : srvWeb() ? 'srv' : window.ZappApp.npEnabled?.() !== true ? 'off' : '';
        if (why) engSet(false, why, m);
        else if (!(cap = (npm ??= await import('./nativeplay.js')).npCap())) engSet(false, 'cap');
      }
      if (my !== token) return;
      if (!info) {
        const r = await fetch(`${base}/info?v=${vid}${cap ? `&cap=${encodeURIComponent(cap)}` : ''}`);
        const d = await r.json().catch(() => ({}));
        if (r.status === 503 && d.reason === 'busy') return my === token && fail('busy');
        if (rec && d.reason && d.reason !== 'busy') throw Object.assign(new Error(d.error || `HTTP ${r.status}`), { status: 409, msg: recWhy(d.reason) });
        // dev76: Dispatcharr made the title again under a new id (server vod_remap): play that one instead
        if (r.status === 404 && my === token && followPlay(kind, id, d.moved, V)) return;
        if (!r.ok) throw Object.assign(new Error(d.error || `HTTP ${r.status}`), { status: r.status, up: upOf(d) });
        if (my !== token) return;
        info = d;
        dur = d.duration || 0;
        skipInit(my);
        if (d.resume?.pos > 0 && !fromStart() && !quiet) resumeAt = Math.max(0, d.resume.pos - 3);
        lastRep = performance.now();
        if (ep && d.series) setLastEp(d.series, id, false);
        srcOn = !rec; // a recording has no provider sources
        if (want) {
          if (d.acct != null && d.acct !== want.account) showNote(tt('providers.notUsed', { name: want.name || `#${want.account}` }));
          want = null;
        }
      }
      tr.init(info);
      if (cap) {
        const why = npm.engineWhy({ info, full, sub: tr.sub, night: nightPref(), av: avPref(), ao: AO.on, ver: npm.npVer() });
        if (!why) return startNative(cap);
        engSet(false, why, info.native?.reason);
      }
      const use = tr.mode(m === 'auto' ? info.auto : m);
      used = use;
      if (!retrying) status = tt('vod.starting');
      video.volume = TV ? 1 : P.volume; // TV: always 1.0 unmuted, the TV sets the volume (tvvol.js)
      video.muted = TV ? false : P.muted;
      applyAspect(video, aspectOf('vod')); // picture shape (toolbox), one for all VOD
      nightStart(video); // dev93: the profile's night preset (Off: one compare, nothing loaded)
      // t: the resume spot, so the server's warm start opens upstream there (one open per start, not 0 then the spot)
      const src = `${base}/play?mode=${use}&v=${vid}${tr.q()}${use !== 'direct' && resumeAt > 0 ? `&t=${Math.floor(resumeAt)}` : ''}`;
      if (use === 'direct') {
        video.src = src;
      } else {
        const Hls = (await import('hls.js/light')).default;
        if (my !== token) return;
        if (Hls.isSupported()) {
          const h = (hls = new Hls({
            startPosition: resumeAt > 0 ? resumeAt : use === 'live' ? 0 : -1, // an in-progress recording: from its start
            ...vodBuf(TV), // dev107: TV keeps less (tvbuf.js), the web as before
            // a seek far away restarts ffmpeg upstream: slow first segment
            fragLoadPolicy: {
              default: {
                maxTimeToFirstByteMs: 60000,
                maxLoadTimeMs: 90000,
                timeoutRetry: { maxNumRetry: 2, retryDelayMs: 0, maxRetryDelayMs: 0 },
                errorRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
              },
            },
            manifestLoadPolicy: {
              default: {
                maxTimeToFirstByteMs: 90000,
                maxLoadTimeMs: 90000,
                timeoutRetry: { maxNumRetry: 1, retryDelayMs: 0, maxRetryDelayMs: 0 },
                errorRetry: { maxNumRetry: 1, retryDelayMs: 1000, maxRetryDelayMs: 4000 },
              },
            },
          }));
          h.on(Hls.Events.ERROR, (_, d) => {
            console.warn('vod hls', d.type, d.details, d.response?.code ?? '', d.fatal ? 'fatal' : '');
            if (!d.fatal || h !== hls) return;
            if (d.type === Hls.ErrorTypes.MEDIA_ERROR) return h.recoverMediaError();
            if (d.response?.code === 503) return onBusy(); // no free slot at the source
            if (d.response?.code === 409) return srcMoved(); // dev131: the server moved it to a faster source
            if (d.response?.code === 429) return fail('load'); // too many movies converting on the server
            const net = d.type === Hls.ErrorTypes.NETWORK_ERROR;
            fail(kindOf({ status: d.response?.code, net, started: startMs > 0 }), tt(net ? 'vod.err.network' : 'vod.err.generic'),
              `${d.type}: ${d.details}${d.response?.code ? ` (HTTP ${d.response.code})` : ''}`,
              d.response?.code === 502 ? upOf(jsonOf(d.networkDetails)) : {});
          });
          h.on(Hls.Events.MANIFEST_PARSED, () => aoStart(h)); // dev110 audio only: lowest / audio level if any
          if (castKind === 'air') h.on(Hls.Events.MEDIA_ATTACHING, () => castAlt(video, src)); // dev113: AirPlay source
          h.loadSource(src);
          h.attachMedia(video);
        } else video.src = src; // Safari native HLS
      }
      tr.attach(video, use);
      video.play().catch((e) => {
        if (e?.name === 'NotAllowedError') {
          video.muted = true;
          video.play().catch(() => {});
        }
      });
    } catch (e) {
      if (my === token) fail(kindOf({ status: e.status, net: e.name === 'TypeError' }), e.msg || tt('vod.err.start'), e.message, e.up);
    }
  }

  // dev119: the TV app's Media3 player plays (full screen movie / episode), the page keeps every control.
  // The app gets a path only (never a URL or token: it adds its own device token for its own server). With cap the
  // server's auto = its native plan (direct / remux / transcode); used = that plan (audio pick: remux, as on the web).
  // dev120 (npVer 2): direct = the app switches audio / embedded subtitles itself (no a=, no remux), remux /
  // transcode = audio by server restart; sidecar / online subtitles drawn by the page over the picture (tr.attach).
  function startNative(cap) {
    const plan = info.native.mode;
    const ver = npm.npVer();
    const f = (nv = video = new npm.NativeVideo());
    const ss = srvSub && plan === 'direct'; // dev126: direct plan, server subtitles asked: remux
    tr.native(f, ver, plan === 'direct' && !ss);
    const use = ss ? 'remux' : tr.mode(plan);
    used = use;
    if (!retrying) status = tt('vod.starting');
    for (const t in npEv) f.addEventListener(t, npEv[t]);
    engSet(true, '', `${use}${info.native.reason && info.native.reason !== 'ok' ? ` (${info.native.reason})` : ''}`);
    const path = `${base}/play?mode=${ss ? 'remux' : 'auto'}&v=${vid}${tr.q()}&cap=${encodeURIComponent(cap)}${use !== 'direct' && resumeAt > 0 ? `&t=${Math.floor(resumeAt)}` : ''}`;
    const rep = { kind: rkind, id: +id, sid: info.series ?? null };
    // dev122 (npVer 4): night preset + A/V delay go along and run in the app (older apps never get here with them on)
    const fx = npm.fxNative(ver) ? { night: nightPref(), av: avPref() } : null;
    // dev123 (npVer 5): probe fps for the app's frame-rate match (older apps: no field)
    const fps = npm.afrNative(ver) ? (info.native.fps ?? null) : undefined;
    // dev126 (npVer 8; styled by npVer 10 = APK 1.5): caption style for the app's SubtitleView (older apps: no field)
    const sub = npm.subNative(ver) ? { size: S.subSize, bg: S.subBg } : undefined;
    // dev132 (npVer 8, APK 0.9.4): the VOD picture shape, drawn by the app (older apps: no field)
    const aspect = npm.aspNative(ver) ? aspectOf('vod') : undefined;
    if (f.open({ path, kind, fmt: npm.fmtOf(use), startMs: resumeAt > 0 ? resumeAt * 1000 : 0, title: name, ...tr.npOpen(), rep, vOff: AO.on && ver >= 2, fx, fps, sub, aspect, ...ptAfr(npm.cfgNative(ver)) })) {
      tr.attach(f, use);
      f.play();
    }
  }
  // Native error (the app has stopped its player): 503 / 429 / 502 as today (source busy, server load, provider
  // down: not engine errors); native off or refused here, or any other error before a first frame: the same title
  // goes to hls.js at the same spot ("Web player used"); after a first frame the usual retry loop. The app counts
  // engine failures itself (3 in 24 h: npEnabled() false).
  function npErr() {
    const e = nv?.error;
    if (!e || video !== nv) return;
    const h = e.http || 0;
    if (h === 503) return onBusy();
    if (h === 409) return srcMoved();
    if (h === 429) return fail('load');
    if (e.code === 'disabled' || e.code === 'origin' || (h !== 502 && (e.first || !startMs))) return toWeb(true, e.code === 'disabled' ? 'off' : 'err', e.code + (h ? ` ${h}` : ''));
    const net = e.code === 'network' || e.code === 'source';
    fail(kindOf({ status: h, net, started: startMs > 0 }), tt(h || net ? 'vod.err.network' : 'vod.err.generic'), `native ${e.code}${h ? ` (HTTP ${h})` : ''} ${e.name}`,
      h === 502 ? upOf(jsonOf({ responseText: e.body })) : {});
  }
  // dev126: native direct drawing an embedded subtitle: 'text' (server subtitles can shift it) | 'pic' | ''
  function srvSubOf() {
    const s = nv && video === nv && tr.nd && tr.sub >= 0 ? tr.subs[tr.sub] : null;
    return !s || s.online ? '' : s.text ? 'text' : 'pic';
  }
  function srvSubUse() {
    if (srvSubOf() !== 'text') return;
    srvSub = true; // engine log then shows "remux" for this start
    pickMode(mode);
  }
  // Native off for this title: hls.js reopens at the same spot (toast: "Web player used")
  function toWeb(toast, why = 'err', arg = '') {
    if (!nv) return;
    engSet(false, why, arg);
    const p = nv.currentTime;
    webOnly = true;
    if (p > 5 && Math.abs(p - resumeAt) > 1) (resumeAt = p), (quiet = true); // an unplayed saved spot stays as it was
    teardown();
    if (toast) showNote(tt('vod.npWeb'));
    const my = token;
    release(false).then(() => my === token && start(mode));
  }
  // dev144 (npVer 9, like the live player): the native picture follows the page: full screen, or the box of the
  // <video> in the mini player. Nothing stops, no black. Older app (npVer 1-8): native is full screen only, so
  // leaving it (Back -> mini) moves the title to hls.js at the same spot.
  let ro = null;
  const unwatch = () => (ro?.disconnect(), (ro = null));
  function place() {
    if (!nv || !vel || !rectLive(window.ZappApp)) return;
    if (full) return unwatch(), nv.view(null);
    nv.view(vel.getBoundingClientRect(), rectScale(), innerWidth, innerHeight, TV ? 9 : 6);
    if (!ro && typeof ResizeObserver === 'function') (ro = new ResizeObserver(() => afterPaint(place))).observe(vel);
  }
  $effect(() => {
    full;
    untrack(() => {
      if (!nv) return;
      if (rectLive(window.ZappApp)) afterPaint(place);
      else if (!full) toWeb(false, 'full');
    });
  });
  // dev120: audio only on native = the app's video track off (npVer 2); an older APK: the web engine (npVer 1 rule)
  $effect(() => {
    const on = AO.on;
    untrack(() => nv && (npm.npVer() >= 2 ? nv.videoOff(on) : on && toWeb(true, 'ao')));
  });

  function onError() {
    if (!video?.error || !used || (used !== 'direct' && hls)) return;
    const code = video.error.code;
    fail(kindOf({ code, started: startMs > 0 }), tt(used === 'direct' ? 'vod.err.direct' : 'vod.err.generic'), tt('vod.err.code', { code }));
  }

  // A playback failure: quick retries, then the endless loop (vodretry.js); only a hard error shows. kind: net | busy | load | hard.
  // opt: upOf(server 502) = a provider 5xx: every wait is at least the server's hold (Retry-After)
  async function fail(kind, msg = '', detail = '', opt = {}) {
    if (switching || failTok === token) return;
    const my = (failTok = token);
    // dev131: direct play cannot read the server's 409 (moved): a network failure asks which source plays now
    if (kind === 'net' && used === 'direct' && !rec && info?.acct != null) {
      const sm = (sm0 ??= await import('./sources.js'));
      const st = await sm.cached(base, true).catch(() => null);
      if (my !== token) return;
      if (st && st.pick == null && st.current != null && st.current !== info.acct) return srcMoved();
    }
    let d = rt.next(kind, opt);
    let pk = '';
    if (d.act === 'source') {
      status = tt('vod.retrying');
      buffering = false;
      pk = await pickedFail(); // dev132: a hand pick is never left silently: its own error
      if (my !== token) return;
      if (!pk && (await srcFail())) return rt.moved(); // the server marked it, the next source plays (reSource)
      if (my !== token) return;
      if (!pk) d = rt.next('nosrc', opt);
    }
    if (!pk && d.act === 'retry') return later(d.delay);
    if (!pk && d.act === 'round') return round(d.delay, d.n);
    retrying = false; // hard error: say it at once, no loop
    alt = pk ? otherSrc() : null;
    status = '';
    buffering = false;
    error = pk ? tt('vod.err.pick', { name: pk }) : d.up ? tt('vod.err.provider', { status: d.up }) : d.nosrc ? tt('vod.err.nosrc') : msg || tt('vod.err.generic');
    errDetail = detail;
  }
  // JSON body of a failed hls.js load (its XHR; segments load as arraybuffer, where responseText throws)
  const jsonOf = (x) => {
    try {
      const b = x?.response;
      return JSON.parse(b instanceof ArrayBuffer ? new TextDecoder().decode(b) : x?.responseText || '');
    } catch {
      return null;
    }
  };
  // Retry in ms: the old session is released now (no slot held through the wait), then the same mode and
  // tracks reopen at the last spot (a fresh upstream)
  function later(ms) {
    const p = video && video.currentTime > 5 ? video.currentTime : lastPos;
    if (p > 5) (resumeAt = p), (quiet = true);
    teardown();
    if (rec) (info = null), tr.reset(), (mode = 'auto');
    const my = token;
    const rel = release(false);
    retrying = true;
    error = errDetail = '';
    buffering = false;
    status = tt('vod.retrying');
    retryT = setTimeout(() => rel.then(() => my === token && start(mode)), ms);
  }
  // The loop (quick tries used up): wait ms with a countdown, then a new round over every source (the server
  // clears the title's failed marks; nothing else of it stops), same spot. Ends when it plays, or on Back /
  // another title / Retry / a mode or source pick (teardown clears the timers).
  function round(ms, n) {
    const p = video && video.currentTime > 5 ? video.currentTime : lastPos;
    if (p > 5) (resumeAt = p), (quiet = true);
    teardown();
    const my = token;
    const rel = release(false); // the old session goes first: no slot held through the wait
    retrying = true;
    error = errDetail = '';
    buffering = false;
    let left = Math.round(ms / 1000);
    const say = () => (status = tt('vod.retryIn', { n: left, round: n }));
    say();
    retryI = setInterval(() => --left > 0 && say(), 1000);
    retryT = setTimeout(async () => {
      clearInterval(retryI);
      status = tt('vod.retrying');
      await rel;
      if (my !== token) return;
      if (!rec) {
        const sm = (sm0 ??= await import('./sources.js'));
        await sm.again(base);
        if (my !== token) return;
      }
      srcTries = 0; // every source again this round
      rt.moved();
      reSource();
    }, ms);
  }
  // Waiting long after it played (not seeking, not paused): a stall, retried like a network drop
  function armStall() {
    clearTimeout(stallT);
    if (!startMs) return; // the first start has its own load timeouts
    stallT = setTimeout(() => {
      if (!video || !used || video.paused || !buffering) return;
      if (video.seeking) return armStall();
      fail('net', tt('vod.err.network'), 'stall');
    }, STALL_MS);
  }

  // Shared volume memory with the live player
  function onVolume() {
    if (!keepsLevel(TV)) return; // TV: nothing kept, the web's saved level stays
    P.volume = video.volume;
    P.muted = video.muted;
    save('zapp.volume', { volume: video.volume, muted: video.muted });
  }

  const fmt = (s) => {
    s = Math.max(0, Math.floor(s || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const x = String(s % 60).padStart(2, '0');
    return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}`;
  };

  const total = () => (isFinite(video?.duration) && video.duration > 0 ? video.duration : dur);
  // dev99 recordings: refusal reason -> message; in progress: jump to the live edge (hls.js event playlist tail)
  const recWhy = (r) => tt(`vod.rec.err.${['notyet', 'failed', 'nofile', 'gone', 'kids'].includes(r) ? r : 'nofile'}`);
  const recLive = $derived(rec && !!info?.live && !info?.ended);
  function goLive() {
    const e = hls?.liveSyncPosition;
    seek(e != null && isFinite(e) ? e : total() - 6);
    video?.play().catch(() => {});
  }
  function seek(t) {
    if (!video) return;
    video.currentTime = Math.max(0, Math.min(total() - 1, t));
  }
  const skip = (s) => seek(video.currentTime + s);
  function nextStep() {
    setSetting('skipStep', STEPS[(STEPS.indexOf(step) + 1) % STEPS.length]);
  }
  const toggle = () => (video.paused ? video.play().catch(() => {}) : video.pause());
  // Full screen = the stage (video + Zapp controls). leaving: our own exit is on its way (fsAct below)
  let leaving = false;
  function exitFs() {
    if (!document.fullscreenElement) return;
    leaving = true;
    document.exitFullscreen?.().catch(() => {});
  }
  const fullscreen = () => (document.fullscreenElement ? exitFs() : stageEl?.requestFullscreen?.().catch(() => {}));
  // dev102: the browser's own Full Screen (Firefox right-click > Full Screen, native controls' button) takes the
  // bare <video>: no Zapp control can show there, a mouse move woke nothing visible. Move it to the stage at once
  // (nested request; Firefox allows it); refused (Chromium: no user gesture left): the native controls stand in
  // until it ends. Our exit pops one level back onto that video: leave it too. One listener, fullscreen changes only.
  $effect(() => {
    if (TV) return;
    const on = () => {
      const a = fsAct(document.fullscreenElement, stageEl, video, leaving);
      if (a === 'reset') {
        leaving = false;
        if (video?.controls) video.controls = false;
      } else if (a === 'exit') document.exitFullscreen?.().catch(() => {});
      else if (a === 'stage') stageEl?.requestFullscreen?.().catch(() => video && (video.controls = true));
    };
    document.addEventListener('fullscreenchange', on);
    return () => document.removeEventListener('fullscreenchange', on);
  });

  // Full -> mini: leave the play route (back to the page Play came from)
  function collapse() {
    exitFs();
    if (!full) return;
    if (V.back) {
      V.back = false;
      history.back();
    } else location.replace(rec ? '#/recordings' : ep ? (info?.series ? `#/vod/series/${info.series}` : '#/series') : `#/vod/movie/${id}`);
  }
  const expand = () => expandTo(kind, id);
  // Exit: stop the movie (unmount tears down + releases the stream)
  function leave() {
    collapse();
    V.id = null;
  }

  async function pickMode(m) {
    mode = m;
    rt.reset(); // the user's own pick / Retry: fresh tries
    retrying = false;
    // keep the spot across a mode switch (else a saved spot not applied yet stays pending)
    if (video && video.currentTime > 5) (resumeAt = video.currentTime), (quiet = true);
    teardown();
    await release(false); // new mode = fresh upstream, old one gone first
    start(m);
  }

  // Retry after an error: same mode, same spot (pickMode keeps the position and opens a fresh upstream)
  const retry = () => pickMode(mode);

  // Another source (provider) for this title: fresh probe (its own codecs), same spot, auto mode
  function reSource() {
    if (video && video.currentTime > 5) (resumeAt = video.currentTime), (quiet = true);
    teardown();
    info = null;
    tr.reset(); // new source = new probe = new track lists
    mode = 'auto';
    start('auto');
  }
  // Picked in the Source menu (or on the title page): the old stream stops BEFORE the pick is posted
  // (else its cut-off connection reads as a failed source), then the new source probes and plays at the
  // same spot. Throws when the server refused (the picker shows it; the old source plays on).
  async function switchTo(s) {
    const sm = await import('./sources.js');
    if (video && video.currentTime > 5) (resumeAt = video.currentTime), (quiet = true);
    switching = true;
    rt.reset();
    retrying = false;
    teardown();
    status = tt('providers.switching');
    try {
      await sm.pick(base, s.account);
    } catch (e) {
      switching = false;
      start(info ? mode : 'auto');
      throw e;
    }
    switching = false;
    want = s.account == null ? null : { account: s.account, name: s.name || sm.nameOf(base, s.account) };
    srcTries = 0;
    reSource();
  }
  // The playing source failed upstream: the server skips it and picks the next one (if any)
  // Source busy (server 503 reason busy: provider connection limit): a hand-picked source waits a little and
  // tries again (no silent move to another one); Auto / Settings order moves on first. Never an error: the loop.
  let sm0 = null; // sources.js once loaded (names for messages)
  async function onBusy() {
    if (rec) return fail('busy');
    const sm = (sm0 = await import('./sources.js'));
    const st = sm.peek(base) || (await sm.cached(base).catch(() => null));
    if (st?.pick != null) return fail('busy'); // hand-picked: a little later, then the loop
    if (!(await srcFail())) fail('busy'); // no other source to try: later, then the loop
  }
  // Which source really plays (Dispatcharr's own fallback or a plugin can move a pick): asked once a start
  // plays; a mismatch shows "Source busy, playing <name>".
  let actualAsked = -1;
  async function checkActual() {
    if (actualAsked === token || !info) return;
    const my = (actualAsked = token);
    await new Promise((f) => setTimeout(f, 5000)); // the server reads Dispatcharr's VOD stats ~1.5-5 s in
    if (my !== token) return;
    const sm = (sm0 = await import('./sources.js'));
    const st = await sm.cached(base, true).catch(() => null);
    if (my !== token || st?.actual == null) return;
    showNote(tt('providers.actual', { name: sm.nameOf(base, st.actual) || `#${st.actual}` }));
  }

  // dev132: the source that failed is the hand-picked one: its name (the error says so, no move); '' otherwise
  async function pickedFail() {
    if (rec || switching) return '';
    const sm = (sm0 ??= await import('./sources.js'));
    const st = sm.peek(base) || (await sm.cached(base).catch(() => null));
    if (st?.pick == null || (info?.acct != null && info.acct !== st.pick)) return '';
    return sm.nameOf(base, st.pick) || `#${st.pick}`;
  }
  // dev149: first other source not marked failed (names cached by pickedFail); null = none
  function otherSrc() {
    const st = sm0?.peek(base);
    const s = st?.sources?.find((x) => x.account !== st.pick && !x.failed);
    return s ? { account: s.account, name: s.name || `#${s.account}` } : null;
  }
  async function tryAlt() {
    const a = alt;
    alt = null;
    if (!a) return;
    await sm0.pick(base, a.account).catch(() => null);
    retry();
  }
  // true: handled (switching, or a stale report); false: no other source to try
  async function srcFail() {
    if (switching) return true;
    if (rec) return false;
    if (srcTries >= 3 || !info) return false;
    const my = token;
    const acct = info.acct;
    srcTries++;
    const sm = await import('./sources.js');
    if (my !== token) return true; // switched meanwhile: stale
    const left = await sm.failed(base, acct);
    if (my !== token) return true;
    if (!left) return false;
    showNote(tt('providers.failedNext', { name: sm.nameOf(base, acct) || `#${acct}` }));
    want = null;
    reSource();
    return true;
  }
  // dev131: the server moved this title (Auto) off a slow source: fresh probe of the new one, same spot, a note
  function srcMoved() {
    if (switching || rec) return;
    showNote(tt('providers.faster'));
    rt.moved();
    want = null;
    reSource();
  }
  // A pick on the title page while this title plays
  $effect(() => {
    SRC.n;
    untrack(() => {
      const done = SRC.done;
      if (!done || SRC.key !== fsKey) return;
      SRC.done = null;
      switchTo({ account: SRC.acct }).then(() => done(), (e) => done(e || new Error('failed')));
    });
  });

  // Seek bar drag
  let track;
  const at = (e) => {
    const r = track.getBoundingClientRect();
    return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * total();
  };
  function down(e) {
    track.setPointerCapture(e.pointerId);
    drag = at(e);
  }
  const move = (e) => drag != null && (drag = at(e));
  function up(e) {
    if (drag == null) return;
    seek(at(e));
    drag = null;
  }

  // Controls hide after 2.5 s without pointer movement while playing (TV: 5 s without a key)
  let idleT = 0;
  function wake() {
    idle = false;
    clearTimeout(idleT);
    idleT = setTimeout(() => (idle = !video?.paused && !root?.querySelector('.osdlg') && !(TV && root?.querySelector('[role="menu"], .tbox'))), TV ? 5000 : 2500);
  }
  // TV: controls stay while a track / source menu is open; focus coming back onto them (the menu closed) is a
  // fresh 5 s. One listener on the player box.
  $effect(() => {
    const el = root;
    if (!TV || !el) return;
    const on = () => full && !idle && wake();
    el.addEventListener('focusin', on);
    return () => el.removeEventListener('focusin', on);
  });

  // ---- TV (full page): the stage holds focus while the controls are hidden. OK = play / pause (bar shows
  // briefly), Up / Down bring them up (focus on play), Left / Right skip (held = fast seek), Back leaves (mini player). With the controls up the D-pad moves
  // between them (tvnav.js, .vp is a data-nav-trap), OK presses, Back hides them. Mini player: OK expands.
  let stageEl;
  const ctlFocus = () => queueMicrotask(() => root?.querySelector('.ctl button')?.focus({ preventScroll: true }));
  // Held Left / Right / FF / Rew (TV full page): the first press skips one step, repeats only move the bar's
  // time (drag) faster and faster (vodkeys.js holdDist); one seek on the key up (or 600 ms without a repeat).
  let hold = null,
    holdT = 0;
  function holdKey(e, dir) {
    if (!video) return;
    if (!e.repeat || !hold || hold.dir !== dir) {
      holdEnd();
      skip(dir * step);
      hold = { dir, key: e.key, base: video.currentTime, t0: e.timeStamp };
      return;
    }
    drag = holdTarget(hold.base, dir, e.timeStamp - hold.t0, total());
    clearTimeout(holdT);
    holdT = setTimeout(holdEnd, 600);
  }
  function holdEnd() {
    clearTimeout(holdT);
    if (!hold) return;
    const to = drag;
    hold = null;
    drag = null;
    if (to != null) seek(to);
  }
  const keyUp = (e) => hold && e.key === hold.key && holdEnd();
  // Remote media keys (any mode): Play/Pause, Play, Pause, FF / Rew (= skip, held = fast seek), Next episode
  function media(a, e) {
    if (!video) return false;
    if (a === 'next') return info?.next && !e.repeat ? (goNext(), true) : !!info?.next;
    if (a === 'fwd' || a === 'back') {
      const dir = a === 'fwd' ? 1 : -1;
      if (TV && full) holdKey(e, dir);
      else skip(dir * step);
    } else if (!e.repeat) {
      if (a === 'toggle') toggle();
      else if (a === 'play' && video.paused) toggle();
      else if (a === 'pause' && !video.paused) video.pause();
    }
    if (full) wake();
    return true;
  }
  function tvKey(e, t) {
    const k = e.key;
    const ma = mediaAction(e);
    if (ma) return media(ma, e);
    if (!full) {
      if (k === 'Enter' && t === stageEl) return (expand(), true);
      return false;
    }
    const inCtl = !idle && t !== stageEl && !!root?.contains(t) && t !== root;
    if (k === 'Escape') {
      if (!inCtl) return (collapse(), true);
      idle = true;
      clearTimeout(idleT);
      stageEl?.focus({ preventScroll: true });
      return true;
    }
    wake();
    if (inCtl) return false;
    const dir = seekDir(e);
    if (dir) return (holdKey(e, dir), true);
    // OK with the controls hidden: play / pause, the bar shows (wake above) and focus stays on the stage
    // dev112: a marked range's skip button holds OK; the plain / learned jump (1.1.3) does not (OK stays play / pause in an
    // episode's first 3 min): Up focuses it, OK presses it, Back hides the controls as always
    const sm = skipI >= 0 ? skipP[skipI] : null;
    if (k === 'Enter' && !e.repeat && sm && sm.to != null) return (doSkip(), true);
    if (k === 'ArrowUp' && sm && sm.to == null) {
      queueMicrotask(() => root?.querySelector('.skipb')?.focus({ preventScroll: true }));
      return true;
    }
    if (k === 'Enter' && !e.repeat && credits && info?.next) return (goNext(), true);
    if (k === 'Enter') return (e.repeat || toggle(), true);
    if (k === 'ArrowUp' || k === 'ArrowDown') return (ctlFocus(), true);
    return false;
  }
  // TV: the full page player takes focus; controls hidden again = focus back on the stage
  $effect(() => {
    if (TV && full) queueMicrotask(() => stageEl?.focus({ preventScroll: true }));
  });
  $effect(() => {
    if (!TV || !full || !idle) return;
    const a = document.activeElement;
    if (a && a !== stageEl && root?.contains(a)) untrack(() => stageEl?.focus({ preventScroll: true }));
  });

  function key(e) {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
    const t = e.target;
    if (t.isContentEditable || t.closest?.('input, textarea, select')) return;
    if (TV) {
      if (tvKey(e, t)) e.preventDefault();
      return;
    }
    const k = e.key;
    const ma = mediaAction(e);
    if (ma) {
      if (media(ma, e)) e.preventDefault();
      return;
    }
    if (!full) {
      // mini player: only play/pause and mute; arrows/space keep scrolling the page
      const free = t === document.body || t === document.documentElement || root?.contains(t);
      if (k === 'k' || (k === ' ' && free && t.tagName !== 'BUTTON')) toggle();
      else if (k === 'm') video.muted = !video.muted;
      else return;
      e.preventDefault();
      return;
    }
    if (k === 'Enter' && skipI >= 0 && t.tagName !== 'BUTTON') doSkip(); // dev112
    else if (k === ' ' || k === 'k') toggle();
    else if (k === 'ArrowLeft' || k === 'j') skip(-step);
    else if (k === 'ArrowRight' || k === 'l') skip(step);
    else if (k === 'f') fullscreen();
    else if (k === 'm') video.muted = !video.muted;
    else if (k === 'a') {
      const m = cycleAspect('vod', vel); // dev93; dev132: the native player too (npVer 8)
      nv?.aspect(m);
      aspectOsd(vel, `${tt('tools.aspect')}: ${tt(`tools.mode.${m}`)}`);
    }
    else if (k === 'Escape' && !document.fullscreenElement) collapse();
    else if (k === 'N' && info?.next) goNext();
    else if (k === 'P' && srcOn) srcOpen = !srcOpen;
    else return;
    e.preventDefault();
    wake();
  }

  $effect(() => {
    untrack(() => {
      if (P.ch) exitLive(); // one stream at a time: live tiles free their slots
      start('auto');
    });
    // keeps playing in a background tab; closing the tab frees the stream
    const hide = () => {
      report(true, false, true);
      release(true);
    };
    // hidden (tab switch, TV home / app exit: pagehide may never come): save the spot now (beacon), keep playing
    const vis = () => document.hidden && !ended && report(true);
    addEventListener('pagehide', hide);
    document.addEventListener('visibilitychange', vis);
    addEventListener('keydown', key);
    addEventListener('keyup', keyUp);
    return () => {
      removeEventListener('keyup', keyUp);
      clearTimeout(holdT);
      removeEventListener('pagehide', hide);
      document.removeEventListener('visibilitychange', vis);
      removeEventListener('keydown', key);
      clearTimeout(idleT);
      clearTimeout(resumedT);
      clearTimeout(noteT);
      clearInterval(cdT);
      if (!ended) report(false, false, true);
      teardown();
      release(false);
    };
  });

  // "Play from start" while this title is already on (mini player expanded): back to 0
  $effect(() => {
    FS.n;
    untrack(() => {
      if (!info || !fromStart()) return; // not loaded yet: start() reads the request
      const pending = resumeAt > 0 && hls; // hls.js still heading for the saved spot: restart at 0
      resumeAt = 0;
      resumed = 0;
      clearTimeout(resumedT);
      if (pending) return start(mode);
      seek(0);
      video?.play().catch(() => {});
    });
  });

  // A live channel started elsewhere: one stream at a time, the movie stops
  $effect(() => {
    if (P.ch) untrack(() => V.id === id && (V.id = null));
  });

  const pct = $derived(dur ? ((drag ?? cur) / dur) * 100 : 0);
  const shortFmt = $derived((info?.format || '').split(',')[0]);
  const name = $derived(info?.name ?? seed.get(rec ? `rec:${id}` : `movie:${id}`)?.name ?? '');
  const nextText = $derived(info?.next ? `${info.next.label}${info.next.title ? ` · ${info.next.title}` : ''}` : '');

  // ---------- mini player geometry (same box and saved spot as the live one) ----------
  const HEAD = 36;
  const MIN_W = 240;
  let root;
  let geo = $state(loadGeo());
  // Settings tab: reset floating position -> back to the default corner
  $effect(() => {
    if (UI.floatReset) geo = null;
  });
  function loadGeo() {
    try {
      const g = JSON.parse(localStorage.getItem('zapp.float'));
      if (g && typeof g.x === 'number') return g;
    } catch {}
    return null;
  }
  function clamp(g) {
    const vw = (innerWidth.current ?? window.innerWidth) / zoom(); // TV scale: style px
    const vh = (innerHeight.current ?? window.innerHeight) / zoom();
    const w = Math.min(Math.max(MIN_W, g.w), vw - 16);
    const h = (w * 9) / 16 + HEAD;
    return { w, x: Math.min(Math.max(8, g.x), vw - w - 8), y: Math.min(Math.max(8, g.y), vh - h - 8) };
  }
  const pos = $derived.by(() => {
    if (full) return null;
    if (geo) return clamp(geo);
    const w = 360;
    const vw = (innerWidth.current ?? window.innerWidth) / zoom(); // TV scale: style px
    const vh = (innerHeight.current ?? window.innerHeight) / zoom();
    return clamp({ w, x: vw - w - 16, y: vh - (w * 9) / 16 - HEAD - 16 });
  });
  function moveBox(e, how) {
    if (e.button !== 0) return;
    e.preventDefault();
    const el = e.currentTarget;
    const pid = e.pointerId;
    try {
      el.setPointerCapture(pid);
    } catch {}
    const st = { ...pos, px: e.clientX, py: e.clientY };
    let last = null;
    let raf = 0; // at most one geometry update per frame
    const flush = () => {
      raf = 0;
      if (!last) return;
      const dx = (last.clientX - st.px) / zoom();
      const dy = (last.clientY - st.py) / zoom();
      last = null;
      geo = clamp(how === 'move' ? { ...st, x: st.x + dx, y: st.y + dy } : { ...st, w: st.w + dx });
    };
    const mv = (m) => {
      if (m.pointerId !== pid) return;
      last = m;
      if (!raf) raf = requestAnimationFrame(flush);
    };
    const end = (m) => {
      if (m.pointerId !== pid) return;
      removeEventListener('pointermove', mv);
      removeEventListener('pointerup', end);
      removeEventListener('pointercancel', end);
      cancelAnimationFrame(raf);
      flush();
      save('zapp.float', geo);
    };
    addEventListener('pointermove', mv);
    addEventListener('pointerup', end);
    addEventListener('pointercancel', end);
  }
  function headKey(e) {
    if (e.target !== e.currentTarget || e.ctrlKey || e.metaKey || e.altKey) return;
    const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!d) return;
    e.preventDefault();
    const n = 24;
    geo = clamp(e.shiftKey ? { ...pos, w: pos.w + (d[0] || -d[1]) * n } : { ...pos, x: pos.x + d[0] * n, y: pos.y + d[1] * n });
    save('zapp.float', geo);
  }
  const stop = (e) => e.stopPropagation();
  // TV mini player: hold OK = the live tile's menu (full screen, stop)
  function miniActs(e) {
    if (!TV || full) return;
    openActs(e.currentTarget, [
      { label: tt('guide.actFull'), run: expand },
      { label: tt('guide.actStop'), run: leave },
    ]);
  }
</script>

<div
  bind:this={root}
  class="vp"
  class:full
  class:mini={!full}
  class:idle={full && idle}
  style={pos && !TV ? `left:${pos.x}px;top:${pos.y}px;width:${pos.w}px` : ''}
  data-nav-trap={TV && full ? '' : undefined}
  onpointermove={full ? wake : undefined}
  role="presentation"
>
  {#if !full && !TV}
    <div
      class="head"
      onpointerdown={(e) => moveBox(e, 'move')}
      onkeydown={headKey}
      role="toolbar"
      tabindex="0"
      aria-label={tt('player.mini')}
    >
      <span class="title">{name}</span>
      <button onpointerdown={stop} onclick={toggle} aria-label={tt(paused ? 'player.play' : 'player.pause')}>
        <svg viewBox="0 0 24 24"><path d={paused ? 'M7 5l12 7-12 7z' : 'M7 5h4v14H7zM13 5h4v14h-4z'} /></svg>
      </button>
      <button onpointerdown={stop} onclick={() => (video.muted = !video.muted)} aria-label={tt(P.muted ? 'player.unmute' : 'player.mute')}>
        <svg viewBox="0 0 24 24"><path d={P.muted || P.volume === 0 ? 'M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6' : 'M4 9h4l5-4v14l-5-4H4zM17 8a5 5 0 0 1 0 8'} /></svg>
      </button>
      <input
        class="vol"
        type="range"
        min="0"
        max="1"
        step="0.05"
        value={P.muted ? 0 : P.volume}
        oninput={(e) => {
          video.volume = +e.currentTarget.value;
          if (video.volume > 0) video.muted = false;
        }}
        onpointerdown={stop}
        aria-label={tt('player.volume')}
      />
      <button onpointerdown={stop} onclick={expand} aria-label={tt('vod.expand')} title={tt('vod.expand')}>
        <svg viewBox="0 0 24 24"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" /></svg>
      </button>
      <button onpointerdown={stop} onclick={leave} aria-label={tt('vod.exitAria')} title={tt('vod.exitTitle')}>
        <svg viewBox="0 0 24 24"><path d="M12 3v8M7.5 6.2a7 7 0 1 0 9 0" /></svg>
      </button>
    </div>
  {/if}

  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
  <!-- TV mini player = the live side spot (dev56): one focus stop, short OK ('tvok') = full page, hold OK = menu -->
  <div
    class="stage"
    bind:this={stageEl}
    tabindex={TV ? 0 : undefined}
    data-hold={TV && !full ? 'ok' : undefined}
    ontvok={() => !full && expand()}
    ontvhold={miniActs}
  >
    <!-- svelte-ignore a11y_media_has_caption -->
    <video
      bind:this={vel}
      poster={NOPOSTER}
      class:aohide={AO.on}
      use:vodMedia={name}
      use:castWatch
      playsinline
      onclick={toggle}
      ondblclick={full ? fullscreen : expand}
      onplay={onPlay}
      onpause={onPause}
      onplaying={onPlaying}
      onwaiting={onWaiting}
      ontimeupdate={onTime}
      onloadedmetadata={onMeta}
      ondurationchange={onDur}
      onvolumechange={onVolume}
      onerror={onError}
      onended={onEnded}
      onseeked={onSeeked}
    ></video>

    {#if AO.on}
      <!-- dev110: audio only: poster + title + progress, the sound plays on -->
      {#await import('./AudioOnly.svelte') then M}<M.default
          img={aoImg(info?.poster ?? seed.get(rec ? `rec:${id}` : `movie:${id}`)?.poster)}
          title={name}
          info={() => (video ? { pos: video.currentTime, dur: dur || video.duration } : null)}
          onclick={toggle}
        />{/await}
    {/if}
    {#if status && !startMs && !error && !AO.on}
      <!-- dev129: start screen until the first frame (both engines) -->
      <Loader img={aoImg(info?.poster ?? seed.get(rec ? `rec:${id}` : `movie:${id}`)?.poster)} title={name} text={status} />
    {:else if status || buffering}
      <div class="center">{status || tt('vod.buffering')}</div>
    {/if}
    {#if note}<div class="note" role="status">{note}</div>{/if}
    {#if full && skipI >= 0 && !error && !ended}
      <!-- dev112: TV: OK on the stage presses it (tvKey), Back still leaves; hides at the range end -->
      <button class="skipb" class:tvf={TV && idle && skipP[skipI]?.to != null} onclick={doSkip} onpointerdown={stop}>{tt(btnKey(skipP[skipI], ep && info?.next))}</button>
    {/if}
    {#if (ended || credits) && info?.next && !error}
      <div class="err nextup">
        <p>{tt('vod.upNext', { name: nextText })}</p>
        <div>
          <button onclick={goNext}>{cd ? tt('vod.playNow', { n: cd }) : tt('vod.nextEp')}</button>
          {#if cd}<button onclick={() => (stopCd(), (credits = false))}>{tt('common.cancel')}</button>{/if}
        </div>
      </div>
    {/if}
    {#if error}
      <div class="err" role="alert">
        <p>{error}</p>
        {#if errDetail && full}<small class="detail">{errDetail}</small>{/if}
        <div>
          <button class="primary" onclick={retry}>{tt('player.retry')}</button>
          {#if alt}<button onclick={tryAlt}>{tt('vod.tryAnother', { name: alt.name })}</button>{/if}
          {#if full && !info?.live && !(rec && !info)}
            <!-- a recording refused at /info (no file, failed, kids) has no mode to try -->
            {#each ['remux', 'transcode'] as m}
              {#if m !== used}<button onclick={() => pickMode(m)}>{tt('vod.tryMode', { mode: m })}</button>{/if}
            {/each}
          {:else if !full}
            <button onclick={expand}>{tt('vod.open')}</button>
          {/if}
        </div>
      </div>
    {/if}

    {#if full}
      <div class="top">
        <button class="exit" onclick={collapse} title={tt('vod.collapseKey')} aria-label={tt('vod.collapse')}>
          <svg viewBox="0 0 24 24"><path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5" /></svg> {tt('vod.collapseShort')}
        </button>
        <span class="title">{name}{info?.year && !ep ? ` (${info.year})` : ''}</span>
        {#if resumed}<button class="exit" onclick={startOver} title={tt('vod.resumedAt', { time: fmt(resumed) })}>⟲ {tt('vod.startOver')}</button>{/if}
        <button class="exit" onclick={leave} title={tt('vod.exitMovie')}>✕ {tt('vod.exit')}</button>
        {#if srcOn}{#await import('./SourcePick.svelte') then M}<M.default {base} acct={info?.acct ?? want?.account ?? null} bind:open={srcOpen} onpick={switchTo} />{/await}{/if}
        <span class="chip" title={tt('vod.debug')}>
          <select value={mode} onchange={(e) => pickMode(e.currentTarget.value)} aria-label={tt('vod.mode')}>
            {#each info?.live ? ['auto'] : rec ? ['auto', 'remux', 'transcode'] : ['auto', 'direct', 'remux', 'transcode'] as m}<option value={m}>{m}</option>{/each}
          </select>
          {used || '…'} · {shortFmt || info?.ext || '?'} · {info?.video?.codec ?? '?'}{info?.video?.height ? ` ${info.video.height}p` : ''}/{info?.audio?.codec ?? '-'}{info?.audio?.channels ? ` ${info.audio.channels}ch` : ''}
          · start {startMs ? `${(startMs / 1000).toFixed(1)} s` : '…'}{info?.probe_ms ? ` · probe ${(info.probe_ms / 1000).toFixed(1)} s` : ''}
        </span>
      </div>
    {/if}

    {#if TV && !full}
      <!-- TV mini: no buttons inside (live tile parity); progress line, title + time while focused -->
      <div class="tvcap" aria-hidden="true"><span class="title">{name}</span><span class="time">{fmt(drag ?? cur)} / {fmt(dur)}</span></div>
      <div class="tvprog" aria-hidden="true"><i style:width={`${pct}%`}></i></div>
    {:else}
    <div class="bar" class:mbar={!full}>
      <div
        class="track"
        bind:this={track}
        onpointerdown={down}
        onpointermove={move}
        onpointerup={up}
        role="slider"
        tabindex="-1"
        aria-label={tt('vod.seek')}
        aria-valuemin="0"
        aria-valuemax={Math.round(dur)}
        aria-valuenow={Math.round(cur)}
      >
        <div class="fill" style:width={`${pct}%`}></div>
        <div class="knob" style:left={`${pct}%`}></div>
      </div>
      {#if full}
        <div class="ctl">
          <button onclick={toggle} aria-label={tt(paused ? 'player.play' : 'player.pause')}>{paused ? '▶' : '❚❚'}</button>
          <button onclick={() => skip(-step)} title={tt('vod.backKey', { n: step })}>⟲ {step}</button>
          <button onclick={() => skip(step)} title={tt('vod.fwdKey', { n: step })}>{step} ⟳</button>
          <button class="step" onclick={nextStep} title={tt('player.seek.step')}>{tt('vod.stepN', { n: step })}</button>
          <span class="time">{fmt(drag ?? cur)} / {fmt(dur)}</span>
          {#if recLive}
            <button class="step live" class:off={dur - cur > 15} onclick={goLive} title={tt('vod.rec.liveKey')}>● {tt('vod.rec.live')}</button>
          {/if}
          {#if info?.next}
            <button onclick={goNext} title={tt('vod.nextKey', { name: nextText })}>{tt('vod.next')} ⏭</button>
          {/if}
          {#if ep}
            <button class="step" class:off={!auto} onclick={toggleAuto} title={tt('vod.autoHint')}>
              {tt(auto ? 'vod.autoOn' : 'vod.autoOff')}
            </button>
          {/if}
          <span class="grow"></span>
          <!-- always there once info is in (Off + "no subtitles in this source" when the source has none) -->
          {#if info}{#await import('./TrackMenu.svelte') then M}<M.default ctl={tctl} />{/await}{/if}
          {#if info}{#await import('./Toolbox.svelte') then M}<M.default video={() => vel} hls={() => hls} akey={() => 'vod'} vod={{ info, base, used: () => used, subs: () => tr.sub >= 0 && (used !== 'direct' || !!tr.subs[tr.sub]?.online), ctl: tctl, np: () => nv, npFx: () => !!nv && npm.fxNative(npm.npVer()), eng: () => eng && { ...eng, log: engLog }, web: (w) => toWeb(true, w), srvSub: srvSubOf, srvSubUse }} />{/await}{/if}
          {#if !TV}
            <!-- web only: a TV shows and sets the volume itself -->
            <button onclick={() => (video.muted = !video.muted)} aria-label={tt('player.mute')}>{P.muted || P.volume === 0 ? '🔇' : '🔊'}</button>
            <input
              type="range"
              min="0"
              max="1"
              step="0.02"
              value={P.muted ? 0 : P.volume}
              oninput={(e) => {
                video.volume = +e.currentTarget.value;
                if (video.volume > 0) video.muted = false;
              }}
              aria-label={tt('player.volume')}
            />
          {/if}
          {#if CAST.ok}<button class:on={CAST.on} onclick={() => castPick(video)} aria-label={tt('pip.cast')} title={tt('pip.cast')}><svg viewBox="0 0 24 24" width="1em" height="1em"><path d="M2 8V5h20v14h-7M2 12a8 8 0 0 1 8 8M2 16a4 4 0 0 1 4 4M2 20h.01" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" /></svg></button>{/if}
          {#if pipOk}<button onclick={() => togglePip(video)} aria-label={tt(PIP.on ? 'pip.exit' : 'pip.enter')} title={tt(PIP.on ? 'pip.exit' : 'pip.enter')}>⧉</button>{/if}
          <button onclick={fullscreen} aria-label={tt('vod.fullscreen')}>⛶</button>
        </div>
      {:else}
        <div class="mctl">
          <button onclick={() => skip(-step)} title={tt('player.seek.backShort', { n: step })}>⟲ {step}</button>
          <span class="time">{fmt(drag ?? cur)} / {fmt(dur)}</span>
          <button onclick={() => skip(step)} title={tt('player.seek.fwdShort', { n: step })}>{step} ⟳</button>
          {#if info?.next}<button onclick={goNext} title={tt('vod.nextName', { name: nextText })}>⏭</button>{/if}
        </div>
      {/if}
    </div>
    {/if}
    {#if osOpen}
      {#await lazy(import('./SubSearch.svelte'), 'osubs') then M}<M.default {base} onclose={osClose} onpick={(s) => (tr.addOnline(s, () => pickMode(mode), () => used), osClose())} />{/await}
    {/if}
  </div>
  {#if !full && !TV}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="grip" onpointerdown={(e) => moveBox(e, 'size')}></div>
  {/if}
</div>

<style>
  .vp {
    position: fixed;
    background: #000;
    color: #fff;
    overflow: hidden;
  }
  .vp.full {
    inset: 0;
    z-index: 60;
  }
  .vp.mini {
    z-index: 50;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
  }
  .vp.idle {
    cursor: none;
  }
  video.aohide {
    visibility: hidden; /* dev110 audio only */
  }
  .stage {
    position: relative;
    background: #000;
    color: #fff;
  }
  .full .stage {
    height: 100%;
  }
  .mini .stage {
    aspect-ratio: 16 / 9;
  }
  /* dev144 native mini (html.npm): the app draws under the page, seen through the hole (nativeplay.js .nphole).
     Card + stage go see-through over the picture; a ring in the card colour (radius 9 TV / 6 else) keeps the
     card opaque around it. Header, controls, progress, caption keep their own backgrounds. */
  :global(html.npm) .vp.mini,
  :global(html.npm) .mini .stage {
    background: transparent;
  }
  :global(html.npm) .vp.mini {
    background: transparent;
  }
  :global(html.npm) .mini .stage::after {
    content: '';
    position: absolute;
    inset: 0;
    border-radius: 6px;
    box-shadow: 0 0 0 5px var(--surface);
    pointer-events: none;
  }
  :global(html.npm.tv) .mini .stage::after {
    border-radius: 9px;
  }
  :global(html.npm) .mini video {
    opacity: 0;
  }
  video {
    width: 100%;
    height: 100%;
    display: block;
    object-fit: contain;
  }
  .center,
  .note {
    position: absolute;
    top: 64px;
    left: 50%;
    transform: translateX(-50%);
    z-index: 6;
    max-width: calc(100% - 32px);
    padding: 8px 14px;
    border-radius: 999px;
    background: rgba(20, 20, 20, 0.92);
    color: #fff;
    font-size: 0.85rem;
    text-align: center;
    pointer-events: none;
  }
  .err {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    pointer-events: none;
    font-size: 0.95rem;
    text-shadow: 0 1px 3px #000;
  }
  .err {
    background: rgba(0, 0, 0, 0.7);
    pointer-events: auto;
    text-align: center;
    padding: 16px;
  }
  .mini .center,
  .mini .err {
    font-size: 0.8rem;
    padding: 8px;
  }
  .err p {
    margin: 0 0 8px;
  }
  .err .detail {
    margin: -4px 0 10px;
    opacity: 0.6;
    font-size: 0.75rem;
    max-width: 40em;
    overflow-wrap: anywhere;
  }
  .top,
  .bar {
    position: absolute;
    left: 0;
    right: 0;
    padding: 10px 14px;
    transition: opacity 0.2s;
  }
  .top {
    top: 0;
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    background: linear-gradient(rgba(0, 0, 0, 0.7), transparent);
  }
  .bar {
    bottom: 0;
    background: linear-gradient(transparent, rgba(0, 0, 0, 0.75));
  }
  .idle .top,
  .idle .bar {
    opacity: 0;
  }
  /* mini: seek bar on hover / focus only */
  .bar.mbar {
    padding: 14px 8px 4px;
    opacity: 0;
  }
  .stage:hover .mbar,
  .mbar:focus-within {
    opacity: 1;
  }
  .mctl {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }
  .mctl button {
    padding: 2px 8px;
    font-size: 0.72rem;
  }
  .mctl .time {
    font-size: 0.72rem;
  }
  .title {
    font-weight: 600;
  }
  .exit {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .exit svg {
    width: 16px;
    height: 16px;
  }
  .chip {
    margin-left: auto;
    font-size: 0.72rem;
    background: rgba(0, 0, 0, 0.55);
    border: 1px solid rgba(255, 255, 255, 0.2);
    border-radius: 999px;
    padding: 3px 10px;
    font-family: ui-monospace, monospace;
  }
  .chip select {
    background: transparent;
    color: inherit;
    border: 0;
    font: inherit;
  }
  .chip option {
    color: #000;
  }
  .stage button {
    background: rgba(255, 255, 255, 0.12);
    color: #fff;
    border: 0;
    border-radius: 8px;
    padding: 6px 10px;
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
  }
  .stage button:hover {
    background: rgba(255, 255, 255, 0.24);
  }
  .err button {
    margin: 0 4px;
  }
  .err button.primary {
    background: var(--accent, #3b82f6);
    color: var(--on-accent, #fff);
  }
  .track {
    position: relative;
    height: 16px;
    cursor: pointer;
    touch-action: none;
  }
  .track::before,
  .fill {
    content: '';
    position: absolute;
    left: 0;
    top: 6px;
    height: 4px;
    border-radius: 2px;
  }
  .track::before {
    right: 0;
    background: rgba(255, 255, 255, 0.25);
  }
  .fill {
    background: var(--accent);
  }
  .knob {
    position: absolute;
    top: 2px;
    width: 12px;
    height: 12px;
    margin-left: -6px;
    border-radius: 50%;
    background: #fff;
  }
  .ctl {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 4px;
    flex-wrap: wrap;
  }
  .time {
    font-variant-numeric: tabular-nums;
    font-size: 0.85rem;
  }
  .grow {
    flex: 1;
  }
  .step {
    font-size: 0.72rem;
    opacity: 0.8;
  }
  .step.off {
    opacity: 0.5;
  }
  .live {
    color: #ff5252; /* dev99: in-progress recording, live edge */
  }
  .nextup {
    background: rgba(0, 0, 0, 0.55);
  }
  /* dev112 skip intro / recap / credits */
  .skipb {
    position: absolute;
    right: 24px;
    bottom: 96px;
    z-index: 7;
    padding: 10px 20px;
    border: 2px solid rgba(255, 255, 255, 0.85);
    border-radius: 8px;
    background: rgba(20, 20, 20, 0.85);
    color: #fff;
    font-size: 1rem;
    font-weight: 600;
    cursor: pointer;
  }
  .skipb:hover,
  .skipb:focus-visible,
  .skipb.tvf {
    background: #fff;
    color: #111;
  }
  :global(html.tv) .skipb {
    right: 6%;
    bottom: 14%;
    font-size: 1.25rem;
    padding: 14px 28px;
  }
  .ctl input[type='range'] {
    width: 90px;
  }
  /* mini header: same look as the live mini player */
  .head {
    display: flex;
    align-items: center;
    gap: 2px;
    height: 36px;
    padding: 0 4px 0 10px;
    cursor: move;
    touch-action: none;
    user-select: none;
  }
  .head .title {
    flex: 1;
    min-width: 0;
    font-size: 0.85rem;
    font-weight: 400;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .head button {
    flex: none;
    display: grid;
    place-items: center;
    width: 30px;
    height: 30px;
    padding: 0;
    color: var(--text);
    background: none;
    border: 0;
    border-radius: 8px;
    cursor: pointer;
  }
  .head button:hover {
    background: var(--hover);
  }
  .head svg {
    width: 18px;
    height: 18px;
  }
  svg {
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .vol {
    width: 64px;
    accent-color: var(--accent);
  }
  /* TV mini player (dev56): looks like the live side spot tile; VOD extras = progress line, caption on focus */
  .tvprog {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    height: 4px;
    background: rgb(255 255 255 / 0.25);
    z-index: 4;
    pointer-events: none;
  }
  .tvprog i {
    display: block;
    height: 100%;
    background: var(--accent);
  }
  .tvcap {
    position: absolute;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 4;
    display: flex;
    gap: 8px;
    align-items: baseline;
    padding: 24px 10px 10px;
    font-size: 0.8rem;
    background: linear-gradient(transparent, rgb(0 0 0 / 0.8));
    visibility: hidden;
    pointer-events: none;
  }
  .stage:focus-visible .tvcap {
    visibility: visible;
  }
  .tvcap .title {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .tvcap .time {
    flex: none;
    font-variant-numeric: tabular-nums;
  }
  :global(html.tv) .mini .center {
    top: 8px; /* the full page's 64 px (under its top bar) sat low in the small tile */
  }
  .grip {
    position: absolute;
    right: 0;
    bottom: 0;
    width: 16px;
    height: 16px;
    cursor: nwse-resize;
    touch-action: none;
    background: linear-gradient(135deg, transparent 50%, var(--accent) 50%);
    opacity: 0.7;
    z-index: 6;
  }
  @media (max-width: 700px) {
    .vp.mini {
      left: auto !important;
      top: auto !important;
      right: 8px;
      bottom: calc(64px + env(safe-area-inset-bottom, 0px));
      width: 220px !important;
    }
    .head {
      cursor: default;
    }
    .vol,
    .grip {
      display: none;
    }
  }
  /* dev113: the Cast / AirPlay button while playing on a remote device */
  button.on {
    color: var(--accent);
  }
</style>
