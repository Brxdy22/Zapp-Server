# Zapp

Browser IPTV player for a self-hosted [Dispatcharr](https://github.com/Dispatcharr/Dispatcharr) server. One small container: Python backend (Starlette), Svelte frontend, SQLite, ffmpeg on demand.

## Status

Early (0.1). Live TV works. VOD does not exist yet.

**Working**
- **Live tab:** TV guide grid (12 h window, 12-hour clock, now line) with channel groups, search, and a details panel for the selected program.
- **Favourites:** star channels; a Favourites group shows first. Stored locally in SQLite.
- **Multiview:** 1, 2 or 4 players at once. One tile has sound, the rest are muted.
- **Player:** keeps playing while you move between tabs, pops out to a draggable, resizable floating player, and remembers volume, mute, size and position.
- **Layout:** resizable preview area, double-click a channel to enlarge, wide mode, keyboard navigation, light and dark themes, phone layout.
- **Streaming:** one Dispatcharr connection per channel, shared by every tile and viewer of that channel. Video is copied as is; audio is converted to AAC because browsers cannot play AC3.

**Not yet:** Movies and Series (VOD), Settings page, favourites sync with other apps, non-H.264 video.

## Good to know

- **Provider connections:** each different channel you watch uses one connection from your IPTV provider. Four different channels in multiview use four.
- **Delay behind live:** the player sits about 12 seconds behind live on purpose. Dispatcharr sends the stream in bursts, and a smaller cushion causes buffering.
- **Idle streams:** a channel's ffmpeg process stops about 2 minutes after the last viewer leaves.
- **Network:** Zapp only talks to Dispatcharr. Run it next to Dispatcharr (same Docker network or network mode) and set `DISPATCHARR_URL` to an address Zapp can reach. Zapp never writes to Dispatcharr, apart from logging in.

## Config

All config comes from environment variables.

| Variable | Purpose | Default |
|---|---|---|
| `DISPATCHARR_URL` | Base URL of your Dispatcharr server | none |
| `DISPATCHARR_USER` | Dispatcharr username | none |
| `DISPATCHARR_PASS` | Dispatcharr password | none |
| `DATA_DIR` | Where the SQLite database lives | `./data` (`/data` in Docker) |
| `PORT` | HTTP port | `8080` |

Zapp has no login of its own. Put it behind your own reverse proxy or keep it on a trusted network.

## Run

```sh
cp docker-compose.example.yml docker-compose.yml   # fill in your values
docker compose up -d
```

The example compose file uses the prebuilt image `brxdy22/zapp` (tags `latest`, `0.1.1` and `0.1`). To build from source, use `build: .` and run `docker compose up -d --build`.

Dev: `cd backend && python -m zapp.main` and `cd frontend && npm install && npm run dev` (Vite proxies `/api` to the backend).

## License

MIT. See `LICENSE`.
