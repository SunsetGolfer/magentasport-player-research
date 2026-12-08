# MagentaSport player research & yt-dlp extractor

Reverse-engineered notes on how `magentasport.de` resolves video playback, plus a
working **yt-dlp extractor plugin** and a standalone CLI resolver.

`yt-dlp` ships no extractor for `magentasport.de` (only the unrelated
`MagentaMusik`). This repo fills that gap.

```bash
# repo layout = plugin layout, so PYTHONPATH is enough
git clone <this repo> magentasport
cd magentasport
PYTHONPATH=. yt-dlp -F "https://www.magentasport.de/event/jahn-regensburg-preussen-muenster/11655277/506188"
```

---

## TL;DR of the message flow

```
browser                       magentasport.de                    telekom CDN
   |                                 |                                |
   |-- GET /event/<slug>/<ev>/<vid> ->|                                |
   |<- HTML with :groups JSON -------|   (contains videoID)           |
   |                                 |                                |
   |-- GET /service/player/v2/videoConfig?videoid=<vid> ------------->|
   |<- JSON: title, drmData, streamAccess URL, heartbeat, ads -------- |
   |                                 |                                |
   |-- POST /service/player/v2/streamAccess?videoId=<vid>&label=2780_hls ->|
   |<- JSON: data.stream.hls / data.stream.dash --------------------- |
   |                                 |                                |
   |-- GET .../hls/index.m3u8 --------------------------------------->|
   |-- GET .../index.mpd -------------------------------------------->|
   |                                 |                                |
   |   Sportradar AV player (avplayer.sportradar.com/agamo/v2.5.3/)   |
   |   plays the manifest and asks Verimatrix for DRM keys            |
```

The Sportradar player (`avvpl-player.js`) is only a **UI + DRM client**. All
URL discovery happens on MagentaSport's own Laravel backend under `/service/player/v2/`.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/service/player/v2/videoConfig?videoid=<id>` | player config (title, skin, DRM, ads, `streamAccess` URL) |
| POST | `/service/player/v2/streamAccess?videoId=<id>&label=2780_hls` | resolve manifests + DRM token |
| POST | `/service/player/v2/prerollResumeToken` | ad resume bookkeeping |
| POST | `/service/heartbeat/v2/initialize` · `/validate` | playback heartbeat (`{"media": <id>}`) |
| POST | `/service/drm/token/generate` · `/service/drm/token/free` | Verimatrix token for the license request |
| GET | `/api/v3/player/lanes/event/<eventId>?token=…` | related lanes (event videos, recommendations) |
| GET | `/api/v3/player/event-page-content/<videoId>` | page content by video id (returns 404 in current build) |

`label=2780_hls` = `<customer-id>_<protocol>`; the customer id `2780` comes from
`<player-overlay :customer-id="2780">` in the page HTML. `2780_dash` also works.

`streamAccess` **must be POSTed** — a plain `GET` returns `404`, unauthenticated
`POST` on a `"pay": true` asset returns `401`.

### Response shape (`streamAccess`)

```json
{
  "code": 1, "status": "success", "message": "",
  "data": {
    "stream":  { "hls": "https://s21.tv.telekom.net/.../hls/index.m3u8",
                 "dash": "https://s21.tv.telekom.net/.../mpd/index.mpd" },
    "backup":  { "hls": "", "dash": "" },
    "drmToken": "Vm0wd2…",
    "multiDrm": { "token": "eyJ0eXAi…" },
    "streamSSAI": { "hls": "", "dash": "" },
    "ssaiEnabledDash": true, "ssaiEnabledHls": false
  }
}
```

Manifests redirect to a per-edge host, e.g.
`s21.tv.telekom.net` → `ffm1-eo-03.svc21.main.om2.tv.telekom.net`.

## Free vs. subscription content

| asset | `pay` | resolves anonymously |
| --- | --- | --- |
| Highlights (e.g. video `506188`) | `false` | **yes**, clear HLS/DASH, 270p → 1080p50 |
| full replay (e.g. video `506189`) | `true` | **no**, `streamAccess` → `401` |

For `"pay": true` assets a logged-in session is required:

```bash
# export cookies from a logged-in browser, then
yt-dlp --cookies-from-browser firefox <event url>
python3 magentasport.py resolve 506189 --cookies cookies.txt
```

Even with a session, premium playback is wrapped in Verimatrix
**MultiDRM** (Widevine / FairPlay), so `ffmpeg`-style remuxing needs a
DRM-capable client; `yt-dlp` can only download assets that hand out a clear
manifest. See `docs/api-notes.md` for the license URLs.

## Usage

### yt-dlp plugin

Install as a user plugin so it is picked up everywhere:

```bash
mkdir -p ~/.config/yt-dlp/plugins/magentasport/yt_dlp_plugins/extractor
cp yt_dlp_plugins/extractor/magentasport.py \
   ~/.config/yt-dlp/plugins/magentasport/yt_dlp_plugins/extractor/
yt-dlp -F "https://www.magentasport.de/event/<slug>/<eventId>/<videoId>"
```

Also works for bare ids via the URL only — the plugin needs an event URL that
contains the id (or event id + page lookup).

### Standalone CLI

```bash
python3 magentasport.py resolve 506188            # JSON incl. manifest URLs
python3 magentasport.py config  506188            # raw videoConfig JSON
python3 magentasport.py download 506188 -o out.%(ext)s
```

## File naming

Both the CLI and the plugin expose the same metadata, so you can build a
readable, sortable name. The CLI does it automatically:

```bash
python3 magentasport.py download 506188
# -> 2026-12-06_3-Liga_Spieltag-16_Jahn-Regensburg_vs-Preussen-Muenster_Highlights.mp4
```

Scheme: `{date}_{league}_{round}_{home}_vs_{away}_{media_type}.{ext}`
(umlauts transliterated `ä→ae ö→oe ü→ue ß→ss`, everything non-`[\w-]` collapsed to `-`).

For plain `yt-dlp`, the plugin fills these fields:

| field | example | note |
| --- | --- | --- |
| `display_date` | `2026-12-06` | already formatted, use directly |
| `upload_date` | `20261206` | yt-dlp standard |
| `league` | `3. Liga` | `metaInformation.competition` |
| `round` | `Spieltag 16` | |
| `media_type` | `Highlights`, `Wiederholung` | |
| `home_team` / `away_team` | `Jahn Regensburg` / `Preußen Münster` | |
| `event_id` | `11655277` | |
| `id` | `506188` | video id |

Recommended template:

```bash
yt-dlp -o '%(display_date)s_%(league)s_%(round)s_%(home_team)s_vs_%(away_team)s_%(media_type)s [%(id)s].%(ext)s' \
       'https://www.magentasport.de/event/jahn-regensburg-preussen-muenster/11655277/506188'
```

Add `--restrict-filenames` for ASCII-only output, or `-o '%(display_date)s_%(id)s.%(ext)s'`
for the short form.

## Cookies (Firefox, Waterfox, LibreWolf …)

`streamAccess` needs a logged-in session for `"pay": true` assets. Any
Firefox-family browser stores cookies unencrypted in `moz_cookies` inside
`cookies.sqlite`, so no extension and no running browser is required:

```bash
# 1. see which profiles exist (firefox, waterfox, librewolf, floorp, zen, tor)
python3 tools/firefox_cookies.py --list

# 2. most recently used profile, only the domains we need
python3 tools/firefox_cookies.py --domain magentasport.de --domain telekom.de -o ~/cookies.txt

# 3. explicit profile (Waterfox example)
python3 tools/firefox_cookies.py \
    --profile ~/.waterfox/abcd1234.default-release \
    --domain magentasport.de -o ~/cookies.txt

# 4. use it
python3 magentasport.py --cookies ~/cookies.txt resolve 506189
yt-dlp --cookies ~/cookies.txt '<event url>'
```

Why not `--cookies-from-browser waterfox`? yt-dlp only knows `firefox`,
`chrome`, `chromium`, `edge`, `brave`, `opera`, `safari`, `vivaldi`, `whale`.
Workaround — point it at the Waterfox profile directory:

```bash
yt-dlp --cookies-from-browser "firefox:$HOME/.waterfox/abcd1234.default-release" '<url>'
```

`tools/firefox_cookies.py` does the same without yt-dlp's browser registry, works
while the browser is running (opens the DB with `immutable=1`), writes mode `600`
and prints how many cookies it kept.

## Repo layout

```
magentasport.py                              standalone resolver CLI
yt_dlp_plugins/extractor/magentasport.py     yt-dlp extractor plugin
docs/api-notes.md                            full endpoint/DRM notes
tools/firefox_cookies.py                     moz_cookies -> cookies.txt (Firefox/Waterfox/…)
```

## Legal

For personal, research and interoperability purposes. Respect MagentaSport's
terms of service, the Telekom AGB and applicable copyright. No DRM circumvention
is implemented or encouraged here — the plugin only consumes manifests that the
service itself serves in the clear.
