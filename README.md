# zapp

Browser IPTV player for a self-hosted Dispatcharr server. Live TV, guide and VOD in one small container (Python backend, Svelte frontend, SQLite, ffmpeg on demand).

`zapp` is a placeholder name.

## Status

Early. Skeleton only: health endpoint and a placeholder page.

## Config

All config comes from environment variables.

| Variable | Purpose | Default |
|---|---|---|
| `DISPATCHARR_URL` | Base URL of your Dispatcharr server | none |
| `DISPATCHARR_USER` | Dispatcharr username | none |
| `DISPATCHARR_PASS` | Dispatcharr password | none |
| `DATA_DIR` | Where the SQLite database lives | `./data` (`/data` in Docker) |
| `PORT` | HTTP port | `8080` |

## Run

```sh
cp docker-compose.example.yml docker-compose.yml   # fill in your values
docker compose up -d
```

The example compose file uses the prebuilt image `brxdy22/zapp` (tags `latest` and `0.1`). To build from source, use `build: .` and run `docker compose up -d --build`.

Dev: `cd backend && python -m zapp.main` and `cd frontend && npm install && npm run dev` (Vite proxies `/api` to the backend).

## License

MIT. See `LICENSE`.
