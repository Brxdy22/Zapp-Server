"""Config from env vars only. No defaults for secrets."""
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    dispatcharr_url: str
    dispatcharr_user: str
    dispatcharr_pass: str
    data_dir: Path
    port: int
    dist_dir: Path
    live_tmp: Path
    trusted_proxies: str
    login: bool


def load() -> Config:
    data_dir = Path(os.environ.get("DATA_DIR", "./data"))
    return Config(
        dispatcharr_url=os.environ.get("DISPATCHARR_URL", "").rstrip("/"),
        dispatcharr_user=os.environ.get("DISPATCHARR_USER", ""),
        dispatcharr_pass=os.environ.get("DISPATCHARR_PASS", ""),
        data_dir=data_dir,
        port=int(os.environ.get("PORT", "8080")),
        dist_dir=Path(os.environ.get("DIST_DIR", Path(__file__).resolve().parents[2] / "frontend" / "dist")),
        # Live HLS segments; mount a tmpfs at DATA_DIR/tmp (or point this at one) to keep them in RAM
        live_tmp=Path(os.environ.get("LIVE_TMP") or data_dir / "tmp" / "live"),
        # Peers whose X-Forwarded-For/-Proto/-Host are believed: IPs / CIDRs, comma list, "*" = all
        trusted_proxies=os.environ.get("TRUSTED_PROXIES", "127.0.0.1,::1"),
        # Web login with the Dispatcharr account; LOGIN=off opens Zapp to anyone who can reach it (not advised)
        login=os.environ.get("LOGIN", "on").strip().lower() not in ("off", "0", "false", "no"),
    )
