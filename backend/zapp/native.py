"""0.6-dev118: which play mode a native (Media3) TV player should use, from the device's `cap` string.

Pure code, no I/O: the decision reads the probe info the player already has (vod.Vod.info, cached) and the
`cap=` query param (contract below, final).

cap grammar: `v:tok,..;a:..;p:..;h:..;c:..` (lowercase, chars [a-z0-9:;,], max 512). Unknown sections and
tokens are ignored, a missing section is empty; malformed / too long / empty = no cap (old behaviour).
  v hw video decoders   a audio decoders   p passthrough encodings   h display HDR types   c containers

pick_native(info, cap) -> {"ok", "mode", "reason", "audio", "hdr", "fps", "heavy", "hdr_src", "hdr_out", "hdr_warn"}:
  mode   direct    the native player plays the source bytes (/play?mode=direct)
         remux     existing HLS remux (video copied, audio AAC stereo): only the audio or the container is the problem
         transcode existing HLS transcode (H.264 + AAC): the video cannot be decoded (or DV without fallback)
  ok     the native player can play that mode (False = keep the web player)
  reason first blocking cause ("ok" when direct): container, audio_<codec>, video_<codec>, dv5 / dv_nofallback,
         dv_unknown, no_h264 / no_aac (ok False)
  audio  pass (bitstream to the sink) | decode (device decoder) | aac (server AAC) | none
  hdr    dv | dvbase (DV played as its HDR10 / HLG / SDR base layer) | hdr10 | hlg | sdr
  fps    probe frame rate (for a later frame-rate match) or None; heavy = 4K or >= 25 Mbit/s (low-RAM buffer hint)
  hdr_src  content format: dv<profile> (dv = profile unknown) | hdr10 | hlg | sdr                       (dev124)
  hdr_out  what the TV should show: dv | hdr10 | hlg | sdr | tonemap (the HDR type is not in `h`: the box / TV
           maps it to what the display takes). Empty `h` = unknown display (e.g. a box whose TV is off): trust the decoder.
  ac     audio of the native player's HLS job (remux / transcode; dev126): copy (the device passes or
         decodes the source AAC / AC-3 / E-AC-3: kept as is, surround + passthrough survive) | eac3 (DTS / TrueHD /
         other multichannel -> E-AC-3 5.1 when the device passes or decodes E-AC-3) | aac (stereo AAC, as before).
         VOD_NATIVE_AUDIO=aac turns copy / eac3 off (old behaviour). Web players never send cap: always aac.
  hdr_warn ''; tonemapped (1.1.2: HDR10 / HLG / DV base transcoded and tone-mapped to SDR on the server GPU) |
           washed (same, but no tone-map: OpenCL missing or VOD_TONEMAP=off -> pale picture) | dvcolors
           (DV without a usable base transcoded: green / purple; 1.2.1: tonemapped instead when the server's
           libplacebo / Vulkan probe passed). Only on transcode.
Rules (real device facts + Media3 1.11.1 MediaCodecUtil.getAlternativeCodecMimeType, dev124):
  DV decoder for the profile + `dv` in `h` -> DV. Else a compatible base layer (compat id 1, 2, 4, 6): profiles
  4 / 8 / 9 / 10 play it in the player (Media3 falls back to the HEVC / AVC / AV1 decoder); profile 7 has no
  Media3 fallback -> HLS remux (mpegts drops the DV config: the player sees plain HEVC = HDR10 base). No base
  (profile 5, 10.0): direct only with the DV decoder for that profile (`dv` display -> DV; without -> the box's
  DV engine maps it, hdr_out tonemap); no decoder -> transcode (1.2.1: reshaped by libplacebo when Vulkan works,
  else wrong colours).
AV1 only with the hw `av1` token. DTS / DTS-HD / TrueHD only as passthrough (no device decode), else server AAC.
"""

import os

CAP_MAX = 512
_CAP_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789:;,")
KNOWN = {
    "v": frozenset({"h264", "hevc", "hevc10", "av1", "av110", "vp9", "vp910", "mpeg2",
                    "dv4", "dv5", "dv7", "dv8", "dv9", "dv10"}),
    "a": frozenset({"aac", "ac3", "eac3", "eac3joc", "ac4", "dts", "dtshd", "truehd", "opus", "flac", "mp3"}),
    "p": frozenset({"ac3", "eac3", "eac3joc", "ac4", "dts", "dtshd", "truehd"}),
    "h": frozenset({"dv", "hdr10", "hlg", "hdr10p"}),
    "c": frozenset({"mkv", "mp4", "ts", "webm"}),
}
PASS_ONLY = frozenset({"dts", "dtshd", "truehd"})  # no device decode: passthrough or server AAC
HLS_VIDEO = frozenset({"h264", "hevc", "mpeg2video"})  # what the HLS remux (mpegts, -c:v copy) carries
DV_COMPAT = frozenset({1, 2, 4, 6})  # base layer = HDR10 / SDR / HLG / HDR10 (profile 7 dual layer)
DV_BASE_HDR = {1: "hdr10", 2: "sdr", 4: "hlg", 6: "hdr10"}
DV_PLAYER_FALLBACK = frozenset({4, 8, 9, 10})  # Media3 alt decoder: HEVC (DvheDtr 4, DvheSt 8), AVC (9), AV1 (10)
HEAVY_BPS = 25_000_000
TS_COPY = frozenset({"aac", "ac3", "eac3", "eac3joc"})  # audio the HLS remux (mpegts) carries as is to Media3
HLS_AC = ("aac", "copy", "eac3")  # HLS job audio: server AAC stereo | source copied | server E-AC-3 5.1
NATIVE_AUDIO = os.environ.get("VOD_NATIVE_AUDIO", "auto")  # auto | aac (dev126 kill switch: AAC stereo only)


def parse_cap(s) -> dict | None:
    """`cap` query value -> {"v": set, "a": set, "p": set, "h": set, "c": set}; None = no / bad cap."""
    if not isinstance(s, str) or not s or len(s) > CAP_MAX:
        return None
    s = s.lower()
    if not set(s) <= _CAP_CHARS:
        return None
    out = {k: set() for k in KNOWN}
    for sec in s.split(";"):
        if not sec:
            continue  # a stray trailing ';'
        key, colon, toks = sec.partition(":")
        if not colon or not key:
            return None
        known = KNOWN.get(key)
        if known is None:
            continue  # unknown section
        out[key].update(t for t in toks.split(",") if t in known)
    return out


def _num(x):
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def fps_of(stream: dict):
    """ffprobe avg_frame_rate (else r_frame_rate) '24000/1001' -> 23.976; None when unknown."""
    for k in ("avg_frame_rate", "r_frame_rate"):
        r = str((stream or {}).get(k) or "")
        n, _, d = r.partition("/")
        n, d = _num(n), _num(d or 1)
        if n and d and 0 < n / d <= 1000:
            return round(n / d, 3)
    return None


def probe_extra(stream: dict) -> dict:
    """Extra video fields for the cached probe: fps, and the DV profile + base layer compat id (when DV)."""
    s = stream or {}
    out = {}
    f = fps_of(s)
    if f:
        out["fps"] = f
    for sd in s.get("side_data_list") or ():
        if isinstance(sd, dict) and "dv_profile" in sd:
            p, c = sd.get("dv_profile"), sd.get("dv_bl_signal_compatibility_id")
            if type(p) is int:
                out["dv_profile"] = p
            if type(c) is int:
                out["dv_compat"] = c
            break
    return out


def container_of(fmt) -> str:
    f = str(fmt or "").lower()
    if "matroska" in f:
        return "mkv"
    if "mp4" in f or "mov" in f:
        return "mp4"
    if "mpegts" in f:
        return "ts"
    return ""


def _ten(v: dict) -> bool:
    pix = str(v.get("pix_fmt") or "").lower()
    return "10" in pix or "12" in pix or "10" in str(v.get("profile") or "")


def video_token(v: dict) -> str:
    """Probe video -> the `v` cap token it needs ('' = no native decoder token exists)."""
    c = str(v.get("codec") or "").lower()
    ten = _ten(v)
    if c == "h264":
        return "" if ten else "h264"  # Hi10P: no hw decoder
    if c == "hevc":
        return "hevc10" if ten else "hevc"
    if c == "av1":
        return "av110" if ten else "av1"
    if c == "vp9":
        return "vp910" if ten else "vp9"
    if c == "mpeg2video":
        return "mpeg2"
    return ""


def audio_token(a: dict) -> str:
    c = str(a.get("codec") or "").lower()
    p = str(a.get("profile") or "").lower()
    if c == "eac3":
        return "eac3joc" if "atmos" in p else "eac3"
    if c == "dts":
        return "dtshd" if ("dts-hd" in p or "dts:x" in p or "express" in p) else "dts"
    if c in ("aac", "ac3", "ac4", "truehd", "opus", "flac", "mp3"):
        return c
    return ""


def _audio(a: dict, cap: dict) -> str:
    """'pass' | 'decode' | '' (cannot play) for the probe audio."""
    t = audio_token(a)
    if not t:
        return ""
    p, d = cap["p"], cap["a"]
    if t in p or (t == "eac3joc" and "eac3" in p):
        return "pass"
    if t in PASS_ONLY:
        return ""  # DTS / TrueHD: passthrough only (real devices: some have no DTS decoder, some a sink without DTS)
    if t in d or (t == "eac3joc" and "eac3" in d):
        return "decode"
    return ""


def hls_audio(a, cap: dict, opt: str | None = None) -> str:
    """Audio of a native player's HLS job for audio stream a (probe audio or a tracks.audio entry): copy | eac3 |
    aac (see module doc). Pure."""
    if not isinstance(a, dict) or not a or (opt or NATIVE_AUDIO) != "auto":
        return "aac"
    t = audio_token(a)
    if t in TS_COPY and _audio(a, cap):
        return "copy"
    if ("eac3" in cap["p"] or "eac3" in cap["a"]) and (_num(a.get("channels")) or 0) > 2:
        return "eac3"
    return "aac"


def _hdr(v: dict) -> str:
    tr = str(v.get("transfer") or "").lower()
    if tr == "smpte2084":
        return "hdr10"
    if tr == "arib-std-b67":
        return "hlg"
    return "sdr"


def _dv_nobase(v: dict) -> bool:
    """1.2.1: Dolby Vision profile 5 / 10.0 without a base layer (IPTPQc2 colours: only libplacebo can reshape)."""
    if not v.get("dovi"):
        return False
    p, c = v.get("dv_profile"), v.get("dv_compat")
    if c is None:
        c = {5: 0, 7: 6, 8: 1}.get(p)
    return p in (5, 10) and c == 0


def tonemap_src(v: dict, dv: bool = False) -> str:
    """1.1.2: what the server transcode can tone-map to SDR BT.709 (vod.py tonemap_opencl): 'hdr10' | 'hlg' | ''.
    HDR10 / HLG by the probe's own transfer tag (the decoded frames carry it: tonemap_opencl needs it); DV only
    with an HDR10 / HLG base layer (profile 8.1 / 8.4 / 7 / 4: ffmpeg decodes the base, ignores the RPU). SDR base:
    ''. 1.2.1: no base (profile 5, 10.0): 'dv' only when dv (the libplacebo / Vulkan probe passed), else ''."""
    v = v if isinstance(v, dict) else {}
    if _dv_nobase(v):
        return "dv" if dv else ""  # the RPU carries the colours: no transfer tag needed (DV5 often has none)
    hdr = _hdr(v)
    if hdr == "sdr":
        return ""
    if v.get("dovi"):
        p, c = v.get("dv_profile"), v.get("dv_compat")
        if c is None:
            c = {5: 0, 7: 6, 8: 1}.get(p)
        if p is not None and (c not in DV_COMPAT or DV_BASE_HDR.get(c) == "sdr"):
            return ""
    return hdr


def web_hdr(info: dict, tm: bool) -> dict | None:
    """1.1.2: HDR note for a web player (no cap): what a server transcode of a non-SDR title does, None for SDR.
    {hdr_src, hdr_out: 'sdr', hdr_warn: tonemapped | washed | dvcolors} (same values as the native plan).
    1.1.2.1: no longer gated on info['auto'] == 'transcode': the web player shows it only while it really plays
    transcode (its own mode: auto, a hand pick or a fallback), so an HDR remux / direct title switched to
    transcode gets the note too (no extra call)."""
    info = info if isinstance(info, dict) else {}
    v = info.get("video") or {}
    dovi = bool(v.get("dovi"))
    src = (f"dv{v['dv_profile']}" if type(v.get("dv_profile")) is int else "dv") if dovi else _hdr(v)
    if src == "sdr":
        return None
    return {"hdr_src": src, "hdr_out": "sdr", "hdr_warn": _warn(v, tm)}


def _warn(v: dict, tm: bool) -> str:
    """Transcode of a non-SDR source: tonemapped (server GPU tone-map runs) | dvcolors (DV without a usable base)
    | washed (no tone-map: pale). tm = this title's transcode is tone-mapped (Vod.tonemap: OpenCL for HDR10 / HLG /
    DV base, 1.2.1: libplacebo for DV5 / DV10.0 only when its Vulkan probe passed), so DV without a base counts."""
    if tm and tonemap_src(v, dv=True):
        return "tonemapped"
    if v.get("dovi"):
        p, c = v.get("dv_profile"), v.get("dv_compat")
        if c is None:
            c = {5: 0, 7: 6, 8: 1}.get(p)
        if p is not None and c not in DV_COMPAT:
            return "dvcolors"
    return "washed"


def _dv(v: dict, cap: dict):
    """DV stream -> (kind, reason, base hdr). kind: dv (DV decoder + DV display) | dvbase (base layer in the
    player) | dvremux (base layer only via the HLS remux: profile 7) | dvdec (DV decoder, no DV display, no base:
    the box maps it) | None (transcode). base hdr = the base layer's format ('' = none)."""
    p, c = v.get("dv_profile"), v.get("dv_compat")
    if c is None:
        c = {5: 0, 7: 6, 8: 1}.get(p)
    base = DV_BASE_HDR.get(c, "") if c in DV_COMPAT else ""
    if base and base != "sdr" and _hdr(v) != "sdr":
        base = _hdr(v)  # the probe's own transfer wins (8.1 = smpte2084, 8.4 = arib-std-b67)
    if p is None:
        return None, "dv_unknown", base  # an older cached probe: profile not known (refresh=1 probes again)
    dec = f"dv{p}" in cap["v"]
    if dec and "dv" in cap["h"]:
        return "dv", "", base
    if base:
        return ("dvbase" if p in DV_PLAYER_FALLBACK else "dvremux"), f"dv{p}", base
    if dec:
        return "dvdec", "", base
    return None, ("dv5" if p == 5 else "dv_nofallback"), base


def _out(kind: str, h: set) -> str:
    """Content format the player renders (dv | hdr10 | hlg | sdr) + display `h` -> expected TV output."""
    if kind == "sdr":
        return "sdr"
    if kind == "dv":
        return "dv" if "dv" in h or not h else "tonemap"
    if not h:
        return kind  # unknown display (empty `h`, e.g. a box whose TV is off): trust the decoder
    ok = {"hdr10": ("hdr10", "hdr10p"), "hlg": ("hlg",)}.get(kind, ())
    return kind if any(x in h for x in ok) else "tonemap"


def pick_native(info: dict, cap: dict, tm: bool = False) -> dict:
    """Probe info + parsed cap -> native plan (see module doc). Pure. tm (1.1.2): the server tone-maps HDR on
    transcode (vod.tonemap probe ok, VOD_TONEMAP not off) -> hdr_warn 'tonemapped' instead of 'washed'.
    1.2.1: tm is per title (main._tm_for -> Vod.tonemap); a DV5 / DV10.0 title gets it only when the libplacebo
    (Vulkan) probe passed -> 'tonemapped' instead of 'dvcolors'."""
    info = info if isinstance(info, dict) else {}
    v = info.get("video") or {}
    a = info.get("audio") or {}
    h = _num(v.get("height")) or 0
    w = _num(v.get("width")) or 0
    br = _num(info.get("bitrate")) or 0
    dovi = bool(v.get("dovi"))
    src = (f"dv{v['dv_profile']}" if type(v.get("dv_profile")) is int else "dv") if dovi else _hdr(v)
    out = {"ok": True, "mode": "direct", "reason": "ok", "audio": "none", "hdr": _hdr(v),
           "fps": _num(v.get("fps")), "heavy": h >= 1600 or w >= 3200 or br >= HEAVY_BPS,
           "hdr_src": src, "hdr_out": "", "hdr_warn": "", "ac": hls_audio(a, cap)}
    render = out["hdr"]  # what the player decodes: dv | hdr10 | hlg | sdr (dvbase -> its base format)

    def done():
        out["hdr_out"] = _out(render, cap["h"])
        return out

    def server(mode, reason):
        nonlocal render
        out["mode"], out["reason"] = mode, reason
        ac = out["ac"]
        out["audio"] = ("none" if not a else "aac" if ac == "aac" else _audio(a, cap) if ac == "copy"
                        else "pass" if "eac3" in cap["p"] else "decode")
        if mode == "transcode":
            out["hdr"], out["heavy"] = "sdr", False  # H.264 8-bit, at most 1080p
            render = "sdr"
            if src != "sdr":  # 1.1.2: tone-mapped on the GPU when tm (HDR10 / HLG / DV base; 1.2.1: DV5 libplacebo)
                out["hdr_warn"] = ("tonemapped" if tm and tonemap_src(v, dv=True) else  # 1.2.1: DV5 too
                                   "dvcolors" if dovi and not dvb and src != "dv" else "washed")
        miss = [x for x, need in (("no_h264", mode == "transcode" and "h264" not in cap["v"]),
                                  ("no_aac", bool(a) and ac == "aac" and "aac" not in cap["a"])) if need]
        if miss:
            out["ok"], out["reason"] = False, ",".join([reason] + miss)
        return done()

    dvb = ""
    vt = video_token(v)
    if not vt or vt not in cap["v"]:
        return server("transcode", "video_" + (vt or str(v.get("codec") or "none")))
    kind = ""
    if dovi:
        kind, why, dvb = _dv(v, cap)
        if kind is None:
            return server("transcode", why)
        if kind == "dvremux":  # profile 7: no Media3 fallback; the remux hands the player plain HEVC
            out["hdr"], render = "dvbase", dvb
            if v.get("codec") not in HLS_VIDEO:
                return server("transcode", why)
            return server("remux", why)
        out["hdr"] = "dv" if kind in ("dv", "dvdec") else kind
        render = dvb if kind == "dvbase" else "dv"
    aud = _audio(a, cap) if a else "none"
    cont = container_of(info.get("format"))
    if aud and cont in cap["c"]:
        out["audio"] = aud
        return done()
    # audio or container: HLS remux (video copied, audio AAC); mpegts carries neither every codec nor the DV
    # config record (the player then sees the HEVC base layer only)
    reason = "container" if aud else "audio_" + (audio_token(a) or str(a.get("codec") or "none"))
    if v.get("codec") not in HLS_VIDEO or (out["hdr"] == "dv" and not dvb):
        return server("transcode", reason)
    if out["hdr"] == "dv":
        out["hdr"], render = "dvbase", dvb
    return server("remux", reason)


def answer(info: dict, raw, tm: bool = False) -> dict | None:
    """The `native` block for /info (None = no / bad cap: the answer stays as before)."""
    cap = parse_cap(raw)
    return None if cap is None else pick_native(info, cap, tm)


def header(n: dict) -> str:
    """X-Zapp-Native value for /play: 'mode;reason;ok' (ASCII only)."""
    return f"{n['mode']};{n['reason']};{int(bool(n['ok']))}"
