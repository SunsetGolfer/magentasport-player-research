"""
yt-dlp extractor plugin for magentasport.de

Install: put this file at
    <yt-dlp config dir>/yt_dlp_plugins/extractor/magentasport.py
e.g.
    ~/.config/yt-dlp/plugins/magentasport/yt_dlp_plugins/extractor/magentasport.py
or keep the repo layout and run with
    PYTHONPATH=. yt-dlp <url>

How it works (see docs/api-notes.md):
  1. GET the event page, read the embedded `:groups` JSON to find the videoID
     (falls back to the video id in the URL path).
  2. GET  /service/player/v2/videoConfig?videoid=<id>     -> title, drm data
  3. POST /service/player/v2/streamAccess?videoId=<id>&label=2780_hls
        -> data.stream.hls / data.stream.dash
  4. Hand the manifest to yt-dlp's native HLS/DASH downloaders.

Free assets (highlights) resolve anonymously; subscription assets
("pay": true) need cookies from a logged-in session
(`--cookies-from-browser firefox`), because streamAccess then answers 401.
"""

from __future__ import annotations

import json
import re

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError, int_or_none, url_or_none


class MagentaSportIE(InfoExtractor):
    IE_NAME = "magentasport"
    _VALID_URL = r"https?://(?:www\.)?magentasport\.de/(?:event/[^/?#]+/)?(?P<event>\d+)(?:/(?P<id>\d+))?"
    _TESTS = [
        {
            "url": "https://www.magentasport.de/event/jahn-regensburg-preussen-muenster/11655277/506188",
            "info_dict": {
                "id": "506188",
                "ext": "mp4",
                "title": "Jahn Regensburg - Preußen Münster",
            },
            "params": {"skip_download": True},
        }
    ]

    _BASE = "https://www.magentasport.de"
    _LABEL = "2780_hls"

    # ------------------------------------------------------------------ helpers
    def _api_json(self, path, video_id, note, method="GET"):
        url = f"{self._BASE}{path}"
        raw = self._download_webpage(
            url,
            video_id,
            note=note,
            data=b"" if method == "POST" else None,
            headers={
                "Accept": "application/json, text/plain, */*",
                "Origin": self._BASE,
                "Referer": f"{self._BASE}/",
            },
            fatal=False,
        )
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError:
            return None

    def _video_id_from_page(self, webpage, event_id):
        for attr in ("groups", ":groups", "data"):
            m = re.search(rf'{re.escape(attr)}="(\[[^"]*)"', webpage)
            if not m:
                continue
            try:
                data = json.loads(m.group(1).replace("&quot;", '"'))
            except ValueError:
                continue
            for group in data if isinstance(data, list) else []:
                for element in group.get("group_elements") or []:
                    for item in element.get("data") or []:
                        vid = item.get("videoID")
                        if vid and element.get("type") == "player":
                            return str(vid)
        return None

    def _page_url_or_none(self, path):
        if not path:
            return None
        return url_or_none(path if path.startswith("http") else f"{self._BASE}{path}")

    # ------------------------------------------------------------------- extract
    def _real_extract(self, url):
        m = self._match_valid_url(url)
        event_id = m.group("event")
        video_id = m.group("id")

        webpage = self._download_webpage(url, video_id or event_id, fatal=False) or ""
        if not video_id:
            video_id = self._video_id_from_page(webpage, event_id)
        if not video_id:
            raise ExtractorError("Could not determine the video id", expected=True)

        self.write_debug(f"event={event_id} video={video_id}")

        config = self._api_json(
            f"/service/player/v2/videoConfig?videoid={video_id}",
            video_id,
            "Downloading player config",
        )
        if not config:
            raise ExtractorError(
                "Could not load /service/player/v2/videoConfig", expected=True
            )

        access = self._api_json(
            f"/service/player/v2/streamAccess?videoId={video_id}&label={self._LABEL}",
            video_id,
            "Resolving stream access",
            method="POST",
        )
        if not access:
            raise ExtractorError(
                "streamAccess returned 401/404 — this asset is subscription-gated "
                '("pay": true) or geo-blocked; retry with --cookies-from-browser firefox',
                expected=True,
            )

        data = access.get("data") or {}
        stream = data.get("stream") or {}
        backup = data.get("backup") or {}
        hls = url_or_none(stream.get("hls") or backup.get("hls"))
        dash = url_or_none(stream.get("dash") or backup.get("dash"))
        if not hls and not dash:
            raise ExtractorError("No playable manifest in streamAccess response", expected=True)

        formats = []
        if dash:
            formats.extend(
                self._extract_mpd_formats(dash, video_id, mpd_id="dash", fatal=False)
            )
        if hls:
            formats.extend(
                self._extract_m3u8_formats(
                    hls,
                    video_id,
                    ext="mp4",
                    m3u8_id="hls",
                    entry_protocol="m3u8_native",
                    fatal=False,
                )
            )

        meta = config.get("metaInformation") or {}
        iso_date = (config.get("date") or "")[:10]
        upload_date = iso_date.replace("-", "") or None
        drm = (config.get("drmData") or {})
        if drm.get("enabled") and not formats:
            raise ExtractorError("DRM protected and no clear manifest", expected=True)

        return {
            "id": str(video_id),
            "title": config.get("title") or f"MagentaSport {video_id}",
            "description": config.get("description") or None,
            "thumbnail": self._page_url_or_none(config.get("image")),
            "timestamp": None,
            "duration": int_or_none(config.get("duration")),
            "is_live": bool(config.get("isLivestream")),
            "formats": formats,
            "event_id": int_or_none(event_id),
            "sport": meta.get("sports"),
            "league": meta.get("competition"),
            "round": meta.get("round"),
            "media_type": meta.get("mediatyp"),
            "home_team": meta.get("teamA"),
            "away_team": meta.get("teamB"),
            "upload_date": upload_date,
            # ready-to-use date for -o templates: %(display_date)s
            "display_date": iso_date or None,
            "http_headers": {"Referer": f"{self._BASE}/"},
        }
