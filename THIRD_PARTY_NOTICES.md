# Third-party notices

Zapp itself is MIT licensed (see [LICENSE](LICENSE)). The Docker image and the built web app include the
third-party software below. Each part keeps its own licence. The versions are the ones pinned in
`backend/requirements.txt` and `frontend/package-lock.json` (checked against the image for 1.0).

## Backend (Python, installed in the image)

| Package | Version | Licence | Project |
|---|---|---|---|
| starlette | 1.10.0 | BSD-3-Clause | https://github.com/encode/starlette |
| uvicorn | 0.54.0 | BSD-3-Clause | https://github.com/encode/uvicorn |
| httpx | 0.28.1 | BSD-3-Clause | https://github.com/encode/httpx |
| httpcore | 1.0.9 | BSD-3-Clause | https://github.com/encode/httpcore |
| pillow | 11.3.0 | MIT-CMU (HPND) | https://github.com/python-pillow/Pillow |
| anyio | 4.16.0 | MIT | https://github.com/agronholm/anyio |
| h11 | 0.16.0 | MIT | https://github.com/python-hyper/h11 |
| click | 8.5.1 | BSD-3-Clause | https://github.com/pallets/click |
| idna | 3.20 | BSD-3-Clause | https://github.com/kjd/idna |
| certifi | 2026.11.20 | MPL-2.0 | https://github.com/certifi/python-certifi |
| typing_extensions | 4.16.0 | PSF-2.0 | https://github.com/python/typing_extensions |

Only the first four are pinned directly; the rest are their dependencies (versions from the 1.0 image, they
may differ in your own build).

## Runtime in the image

| Component | Licence | Notes |
|---|---|---|
| Python 3.12 (`python:3.12-slim` base image) | PSF-2.0 | https://www.python.org |
| Debian 13 base system | various (mostly GPL / LGPL / BSD / MIT) | Package licences in `/usr/share/doc/*/copyright` inside the image |
| FFmpeg 7.1 (Debian package `ffmpeg`) | GPL-2.0-or-later (Debian builds it with `--enable-gpl`) | Run as a separate program, not linked into Zapp. Source: https://ffmpeg.org and the Debian source package. Pulls in codec libraries such as x264 and x265 (GPL-2.0-or-later), libvpx (BSD-3-Clause), dav1d (BSD-2-Clause), opus (BSD-3-Clause) and others, each under its own licence. |

## Frontend (bundled into the web app)

| Package | Version | Licence | Project |
|---|---|---|---|
| hls.js | 1.6.19 | Apache-2.0 | https://github.com/video-dev/hls.js |
| svelte (runtime) | 5.57.3 | MIT | https://github.com/sveltejs/svelte |
| esm-env (via svelte) | 1.2.2 | MIT | https://github.com/benmccann/esm-env |
| clsx (via svelte) | 2.1.1 | MIT | https://github.com/lukeed/clsx |

## Frontend build tools (not shipped)

Used only to build the web app. Nothing from them ships except the bundled runtime code above.

| Package | Version | Licence |
|---|---|---|
| vite | 8.3.5 | MIT |
| @sveltejs/vite-plugin-svelte | 7.3.1 | MIT |
| rolldown | 1.2.18 | MIT |
| lightningcss | 1.33.0 | MPL-2.0 |
| postcss | 8.5.32 | MIT |
| acorn, @sveltejs/acorn-typescript, esrap, magic-string, zimmerframe, locate-character, is-reference, devalue, deepmerge, fdir, tinyglobby, picomatch, vitefu, obug, nanoid, @jridgewell/*, @oxc-project/types, @rolldown/pluginutils, @types/estree | see `package-lock.json` | MIT |
| aria-query, axobject-query, detect-libc | see `package-lock.json` | Apache-2.0 |
| source-map-js | 1.2.2 | BSD-3-Clause |
| picocolors | 1.1.1 | ISC |

## Data and services

Zapp can use these services when you turn them on. Their terms apply to your use. Zapp is not endorsed by
any of them.

- **TMDB**: metadata and images. This product uses the TMDB API but is not endorsed or certified by TMDB.
  https://www.themoviedb.org
- **YouTube** (privacy-enhanced embeds): trailers, when turned on.
- **SubDL**: online subtitle search, with an admin's own key.
- **Trakt**: scrobble and watchlist, with an admin's own app.
- **ESPN** public scoreboard: live scores for Teamarr event channels, only with `TEAMARR_URL` set.
- **IntroDB** (introdb.app): intro, recap and credits times for episodes, from its daily open-data file
  (downloaded once a day, looked up locally). Contains data from IntroDB (introdb.app), available under the ODbL
  (Open Database License 1.0, https://opendatacommons.org/licenses/odbl/1-0/).

## Licence texts

- MIT, BSD-2-Clause, BSD-3-Clause, ISC, MIT-CMU: short permissive licences; the copyright notice and licence
  text are kept in each package (`site-packages/*/LICENSE*`, `node_modules/*/LICENSE`).
- Apache-2.0: https://www.apache.org/licenses/LICENSE-2.0
- MPL-2.0: https://www.mozilla.org/MPL/2.0/
- PSF-2.0: https://docs.python.org/3/license.html
- GPL-2.0: https://www.gnu.org/licenses/old-licenses/gpl-2.0.html

The minified web bundle drops licence comments, so the notices for the bundled frontend code are kept here:

- hls.js: Copyright (c) 2017 Dailymotion; parts Copyright (c) 2013-2015 Brightcove. Licensed under the Apache
  License, Version 2.0. hls.js has no NOTICE file.
- svelte: Copyright (c) 2016-2025 Svelte Contributors. MIT.
- esm-env: Copyright 2022 Benjamin McCann. MIT.
- clsx: Copyright (c) Luke Edwards. MIT.

The full MIT text is the same as in Zapp's own [LICENSE](LICENSE), with the copyright line above.
