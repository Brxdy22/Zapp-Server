import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

import { readFileSync, readdirSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { splitEn } from './src/i18n-shell.js';
import { tvPreloadJs } from './src/tvpreload.js';

const backend = process.env.ZAPP_BACKEND || 'http://localhost:8080';

// PWA: emit dist/sw.js at build time. Precache = the app shell only (index, manifest, icons and the entry
// chunks index.html loads anyway, so install costs no extra downloads); lazy chunks are cached on first use.
// Decision logic lives in src/sw-rules.js (unit-tested), inlined here without its exports.
function zappSw() {
  return {
    name: 'zapp-sw',
    apply: 'build',
    generateBundle(_, bundle) {
      const entry = Object.values(bundle).filter((f) => f.type === 'chunk' && f.isEntry);
      const shell = new Set();
      const add = (c) => {
        if (!c || shell.has(c.fileName)) return;
        shell.add(c.fileName);
        c.viteMetadata?.importedCss?.forEach((f) => shell.add(f));
        c.imports?.forEach((f) => add(bundle[f]));
      };
      entry.forEach(add);
      const assets = [...shell].filter((f) => f.startsWith('assets/')).sort();
      const pub = new URL('./public/', import.meta.url);
      const icons = readdirSync(new URL('icons/', pub)).filter((f) => f.endsWith('.png')).map((f) => 'icons/' + f);
      const files = ['./', 'manifest.webmanifest', 'favicon.svg', ...icons.sort(), ...assets];
      // any output change (lazy chunks too) = new worker version = old caches dropped on activate
      // + the public files' bytes: new icon art under the same name also drops the old cache
      const h = createHash('sha1').update(Object.keys(bundle).sort().join('\n') + files.join('\n'));
      ['manifest.webmanifest', 'favicon.svg', 'favicon-32.png', ...icons].forEach((f) => h.update(readFileSync(new URL(f, pub))));
      const version = h.digest('hex').slice(0, 12);
      const rules = readFileSync(new URL('./src/sw-rules.js', import.meta.url), 'utf8').replace(/^export /gm, '');
      const sw = `const VERSION = '${version}';\nconst FILES = ${JSON.stringify(files)};\n${rules}
const SCOPE = self.registration.scope;
const CACHE = PREFIX + VERSION;
const INDEX = new URL('./', SCOPE).href;
const PRE = new Set(FILES.map((f) => new URL(f, SCOPE).href));
self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll([...PRE].map((u) => new Request(u, { cache: 'reload' })))).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((k) => Promise.all(oldCaches(k, CACHE).map((n) => caches.delete(n)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const q = e.request;
  const r = route({ method: q.method, url: q.url, mode: q.mode, range: q.headers.has('range') }, SCOPE, PRE);
  if (r === 'network') {
    e.respondWith(fetch(q).catch(() => caches.open(CACHE).then((c) => c.match(INDEX)).then((h) => h || Response.error())));
  } else if (r === 'cache') {
    e.respondWith(caches.open(CACHE).then((c) => c.match(q).then((h) => h || fetch(q).then((res) => {
      if (keep(res.ok, res.headers.get('content-type'))) c.put(q, res.clone());
      return res;
    }))));
  }
});
// Reminder notification clicked: focus an open Zapp window on the channel, else open one
self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const hash = (e.notification.data && e.notification.data.hash) || '';
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((cs) => {
    const c = cs[0];
    if (c) {
      c.postMessage({ zapp: 'open', hash });
      return c.focus();
    }
    return self.clients.openWindow(SCOPE + hash);
  }));
});
`;
      this.emitFile({ type: 'asset', fileName: 'sw.js', source: sw });
    },
  };
}

// English strings: en.json is split at build (and dev) time into virtual modules. 'virtual:zapp-en' = the
// shell strings (main bundle) + `parts`, one lazy import per remaining top-level section
// ('virtual:zapp-en/en-dash' -> chunk en-dash-*.js). See docs/I18N.md.
function zappEn() {
  const file = fileURLToPath(new URL('./src/locales/en.json', import.meta.url));
  const ID = 'virtual:zapp-en';
  const RID = '\0' + ID;
  return {
    name: 'zapp-en',
    resolveId(id) {
      if (id === ID || id.startsWith(ID + '/')) return '\0' + id;
    },
    load(id) {
      if (id !== RID && !id.startsWith(RID + '/')) return;
      this.addWatchFile(file);
      const { main, parts } = splitEn(JSON.parse(readFileSync(file, 'utf8')));
      if (id !== RID) return `export default ${JSON.stringify(parts[id.slice(RID.length + 4)] ?? {})};`;
      const lazy = Object.keys(parts).map((s) => `${JSON.stringify(s)}: () => import(${JSON.stringify(ID + '/en-' + s)})`);
      return `export default ${JSON.stringify(main)};\nexport const parts = {${lazy.join(',')}};`;
    },
    // dev: an en.json edit rebuilds the virtual modules and reloads the page
    handleHotUpdate({ file: f, server }) {
      if (f !== file) return;
      for (const m of server.moduleGraph.idToModuleMap.values()) if (m.id?.startsWith(RID)) server.moduleGraph.invalidateModule(m);
      server.ws.send({ type: 'full-reload' });
      return [];
    },
  };
}

// dev107 (P3): TV start. main.js awaits import('./tvnav.js') before the first mount, so the TV chunk used to start
// downloading only after the main bundle ran. The build swaps the /*zapp-tv-preload*/ mark in index.html's TV
// script (it runs only when html.tv is set: a desktop downloads nothing more) for a modulepreload of that chunk
// and a preload of its CSS. Dev server: the mark stays a comment.
// Phase 2: when the TV starts on Home (no hash or #/dashboard...), TvHome's chunk (+ CatSearch, CSS) and the
// string chunks App.svelte's lazy() waits for (TV_HOME_STR) are preloaded too, so Home is not one more round trip
// behind the main bundle. A #/live start skips them (the Guide / Player chunks load from App there).
const TV_HOME_STR = ['tvhome', 'search', 'watch'];
const TV_HOME_RE = '^(#\\/?(dashboard([/?].*)?)?)?$';
function zappTvPreload() {
  let base = '/';
  return {
    name: 'zapp-tv-preload',
    apply: 'build',
    configResolved(c) {
      base = c.base || '/';
    },
    transformIndexHtml: {
      order: 'post',
      handler(html, ctx) {
        const b = ctx.bundle || {};
        const chunks = Object.values(b).filter((f) => f.type === 'chunk');
        const find = (re) => chunks.find((f) => re.test(f.facadeModuleId || '') || (f.moduleIds || Object.keys(f.modules || {})).some((id) => re.test(id || '')));
        // chunk file + shared chunks it imports (the entry: loaded anyway) + their CSS
        const files = (c) => {
          const deps = (c.imports || []).map((f) => b[f]).filter((d) => d && !d.isEntry);
          return [c.fileName, ...deps.map((d) => d.fileName), ...[c, ...deps].flatMap((d) => [...(d.viteMetadata?.importedCss || [])])];
        };
        const c = find(/[\\/]src[\\/]tvnav\.js$/);
        if (!c) {
          this.warn?.('zapp-tv-preload: tvnav chunk not found');
          return html.replace('/*zapp-tv-preload*/', '');
        }
        const tv = files(c);
        const h = find(/[\\/]src[\\/]TvHome\.svelte$/);
        const home = [];
        if (!h) this.warn?.('zapp-tv-preload: TvHome chunk not found');
        else {
          for (const f of files(h)) if (!tv.includes(f) && !home.includes(f)) home.push(f);
          for (const s of TV_HOME_STR) {
            const e = chunks.find((f) => f.fileName.startsWith('assets/en-' + s + '-'));
            if (e && !home.includes(e.fileName)) home.push(e.fileName);
          }
        }
        // CSS last in each list: JS (the critical path) first
        const order = (a) => [...a.filter((f) => !f.endsWith('.css')), ...a.filter((f) => f.endsWith('.css'))];
        const js = 'var l;' + tvPreloadJs(tv, base) + (home.length ? `if(new RegExp(${JSON.stringify(TV_HOME_RE)}).test(location.hash)){${tvPreloadJs(order(home), base)}}` : '');
        return html.replace('/*zapp-tv-preload*/', js);
      },
    },
  };
}

// Phase 2: perf marks behind ?perf=1. index.html gets one tiny guard; only with the flag it loads public/perf.js
// (console log of start / home-paint / first-focus / guide-paint). Off: one regex test, nothing fetched.
function zappPerf() {
  let base = '/';
  return {
    name: 'zapp-perf',
    configResolved(c) {
      base = c.base || '/';
    },
    transformIndexHtml: () => [
      {
        tag: 'script',
        injectTo: 'head-prepend',
        children: `/[?&]perf=1(&|$)/.test(location.search)&&(window.__zperf=performance.now(),document.head.appendChild(document.createElement('script')).src=${JSON.stringify(base + 'perf.js')})`,
      },
    ],
  };
}

export default defineConfig({
  plugins: [svelte(), zappEn(), zappSw(), zappTvPreload(), zappPerf()],
  build: {
    // Everything the first paint needs (statically imported from main.js, Svelte runtime included) in ONE
    // chunk: without this, modules that lazy chunks also import get split into many small startup files.
    rolldownOptions: { output: { codeSplitting: { groups: [{ name: 'app', tags: ['$initial'] }] } } },
  },
  server: {
    proxy: { '/api': backend },
  },
});
