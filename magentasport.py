#!/usr/bin/env python3
"""
MagentaSport (magentasport.de) stream resolver.

MagentaSport delegates playback to the Sportradar AV player
(https://avplayer.sportradar.com/agamo/vX.Y.Z/avvpl-player.js) but the actual
stream-access resolution happens on MagentaSport's own backend:

  1. GET  /service/player/v2/videoConfig?videoid=<VIDEO_ID>
        -> JSON player config, includes:
             "streamAccess": "https://www.magentasport.de/service/player/v2/streamAccess?videoId=<VIDEO_ID>&label=2780_hls"
             "drmData":      {...verimatrix widevine / fairplay license URLs...}
             "heartbeat":    {...}

  2. POST /service/player/v2/streamAccess?videoId=<VIDEO_ID>&label=2780_hls
        -> JSON with direct HLS/DASH manifests:
             data.stream.hls  = https://s21.tv.telekom.net/.../hls/index.m3u8
             data.stream.dash = https://s21.tv.telekom.net/.../mpd/index.mpd
             data.drmToken    / data.multiDrm.token (Verimatrix)

Free (non-DRM / "pay": false) assets such as Highlights resolve anonymously.
Subscription content ("pay": true, e.g. full match replays) answers
HTTP 401 unless a valid logged-in session cookie is supplied with --cookies.

Usage:
    python3 magentasport.py resolve 506188
    python3 magentasport.py resolve 506189 --cookies cookies.txt
    python3 magentasport.py download 506188 -o /tmp/video.mp4
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request

BASE = "https://www.magentasport.de"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
LABEL = "2780_hls"  # partner/customer id 2780 + protocol

# 2026-12-06_3-Liga_Spieltag-16_Jahn-Regensburg_vs_Preussen-Muenster_Highlights.mp4
FILENAME_TEMPLATE = (
    "{date}_{league}_{round}_{home}_vs_{away}_{media_type}.{ext}"
)


# ---------------------------------------------------------------- HTTP helper
class Client:
    def __init__(self, cookie_file: str | None = None, cookie_header: str | None = None):
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        if cookie_file:
            self._load_netscape_cookies(cookie_file)
        self.cookie_header = (cookie_header or "").strip()
        if self.cookie_header.lower().startswith("cookie:"):
            self.cookie_header = self.cookie_header.split(":", 1)[1].strip()

    def _load_netscape_cookies(self, path: str) -> None:
        import http.cookiejar

        jar = http.cookiejar.MozillaCookieJar(path)
        jar.load(ignore_discard=True, ignore_expires=True)
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def request(self, url: str, method: str = "GET", data: bytes = b"") -> tuple[int, bytes]:
        req = urllib.request.Request(
            url,
            data=data if method == "POST" else None,
            method=method,
            headers={
                "User-Agent": UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
                "Origin": BASE,
                "Referer": f"{BASE}/",
                **({"Cookie": self.cookie_header} if getattr(self, "cookie_header", "") else {}),
            },
        )
        try:
            with self.opener.open(req) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read() or b""


# ------------------------------------------------------------ id extraction
def parse_ids(url_or_id: str) -> tuple[int | None, int]:
    """Return (event_id, video_id) from an event URL or a bare video id."""
    if url_or_id.isdigit():
        return None, int(url_or_id)
    m = re.search(r"/event/[^/]+/(\d+)/(\d+)", url_or_id)
    if not m:
        raise SystemExit(f"cannot parse ids from {url_or_id!r}")
    return int(m.group(1)), int(m.group(2))


# --------------------------------------------------------------- resolution
def video_config(client: Client, video_id: int) -> dict:
    status, body = client.request(f"{BASE}/service/player/v2/videoConfig?videoid={video_id}")
    if status != 200:
        raise SystemExit(f"videoConfig failed: HTTP {status}")
    return json.loads(body)


def stream_access(client: Client, video_id: int, label: str = LABEL) -> dict:
    url = f"{BASE}/service/player/v2/streamAccess?videoId={video_id}&label={label}"
    status, body = client.request(url, method="POST")
    if status == 401:
        raise SystemExit(
            "streamAccess: HTTP 401 Unauthorized\n"
            "  -> this asset is subscription-gated (\"pay\": true).\n"
            "  -> provide a logged-in session with --cookies cookies.txt"
        )
    if status != 200:
        raise SystemExit(f"streamAccess failed: HTTP {status}: {body[:300]!r}")
    return json.loads(body)


def resolve(client: Client, video_id: int, protocol: str = "hls") -> dict:
    cfg = video_config(client, video_id)
    access = stream_access(client, video_id)
    data = access.get("data", {})
    stream = data.get("stream", {}) or {}
    backup = data.get("backup", {}) or {}
    url = stream.get(protocol) or backup.get(protocol) or ""
    return {
        "video_id": video_id,
        "title": cfg.get("title"),
        "is_live": cfg.get("isLive"),
        "duration_seconds": cfg.get("duration"),
        "duration_title": cfg.get("metaInformation", {}).get("mediatyp"),
        "media_type": cfg.get("metaInformation", {}).get("mediatyp"),
        "league": cfg.get("metaInformation", {}).get("competition"),
        "round": cfg.get("metaInformation", {}).get("round"),
        "home_team": cfg.get("metaInformation", {}).get("teamA"),
        "away_team": cfg.get("metaInformation", {}).get("teamB"),
        "display_date": (cfg.get("date") or "")[:10],
        "stream_url": url,
        "streams": stream,
        "backup": backup,
        "drm": cfg.get("drmData"),
        "drm_token": data.get("drmToken"),
        "multi_drm_token": (data.get("multiDrm") or {}).get("token"),
        "ssai_hls": (data.get("streamSSAI") or {}).get("hls"),
        "ssai_dash": (data.get("streamSSAI") or {}).get("dash"),
    }


def slug(text: str | None, fallback: str = "NA") -> str:
    """Filename-safe fragment: umlauts transliterated, no spaces/dots/slashes."""
    if not text:
        return fallback
    table = {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"}
    for src, dst in table.items():
        text = text.replace(src, dst)
    text = re.sub(r"[^\w\-]+", "-", text.strip())
    return re.sub(r"-{2,}", "-", text).strip("-") or fallback


def build_filename(info: dict, ext: str = "mp4") -> str:
    """Human-readable name from the resolved metadata."""
    league = slug((info.get("league") or "").replace(". ", "-").replace(".", "-"))
    round_ = slug(info.get("round"), "NA")
    home = slug(info.get("home_team"))
    away = slug(info.get("away_team"))
    kind = slug(info.get("media_type"), "video")
    title = (info.get("title") or "").split(" - ")
    if len(title) == 2 and home == "NA":
        home, away = slug(title[0]), slug(title[1])
    date = (info.get("display_date") or "").split("T")[0] or "undated"
    if not date or date == "undated":
        date = datetime.date.today().isoformat()
    return FILENAME_TEMPLATE.format(
        date=date, league=league, round=round_, home=home, away=away,
        media_type=kind, ext=ext,
    )


# ------------------------------------------------------------------ commands
def cmd_resolve(args) -> None:
    client = Client(args.cookies, args.cookie_header)
    _, video_id = parse_ids(args.target)
    print(json.dumps(resolve(client, video_id, args.protocol), indent=2, ensure_ascii=False))


def cmd_config(args) -> None:
    client = Client(args.cookies, args.cookie_header)
    _, video_id = parse_ids(args.target)
    print(json.dumps(video_config(client, video_id), indent=2, ensure_ascii=False))


def cmd_download(args) -> None:
    client = Client(args.cookies, args.cookie_header)
    _, video_id = parse_ids(args.target)
    info = resolve(client, video_id, args.protocol)
    url = info["stream_url"]
    if not url:
        raise SystemExit("no stream url resolved")
    out = args.output or build_filename({**info, "video_id": video_id}, "%(ext)s")
    cmd = ["yt-dlp", "--no-part" if args.no_part else "--continue", "-o", out]
    if args.ffmpeg:
        cmd += ["--downloader", "ffmpeg"]
    cmd += [url]
    print("+", " ".join(cmd), file=sys.stderr)
    os.execvp(cmd[0], cmd)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cookies", help="Netscape cookie file exported from a logged-in browser")
    p.add_argument(
        "--cookie-header",
        help="raw 'Cookie:' header value copied from DevTools (alternative to --cookies)",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    for name, fn, help_text in (
        ("resolve", cmd_resolve, "print JSON with direct manifest URLs"),
        ("config", cmd_config, "print raw /service/player/v2/videoConfig JSON"),
        ("download", cmd_download, "resolve then hand the manifest to yt-dlp"),
    ):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("target", help="event URL, or bare video id")
        sp.add_argument("--protocol", choices=("hls", "dash"), default="hls")
        sp.set_defaults(func=fn)
        if name == "download":
            sp.add_argument("-o", "--output", help="yt-dlp output template")
            sp.add_argument("--ffmpeg", action="store_true")
            sp.add_argument("--no-part", action="store_true")

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
