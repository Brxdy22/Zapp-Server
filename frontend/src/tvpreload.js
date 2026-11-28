// dev107 (P3): the inline JS vite.config.js (zappTvPreload) puts into index.html's TV script: one <link> per
// TV chunk file (JS: modulepreload, CSS: preload as style), so it downloads alongside the main bundle.
export function tvPreloadJs(files, base = '/') {
  return files
    .map((f) => {
      const css = f.endsWith('.css');
      return `l=document.createElement('link');l.rel=${JSON.stringify(css ? 'preload' : 'modulepreload')};${css ? "l.as='style';" : ''}l.href=${JSON.stringify(base + f)};document.head.appendChild(l);`;
    })
    .join('');
}
