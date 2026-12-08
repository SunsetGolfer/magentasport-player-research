# MagentaSport / Sportradar AV player — API notes

Raw notes collected while reverse engineering
`https://www.magentasport.de/event/jahn-regensburg-preussen-muenster/11655277/506189`.

## 1. Page / frontend architecture

- MagentaSport is a **Laravel** app with a **Vue 3** frontend served from
  `/frontend/js/` (Vite build, hashed filenames):
  - `PortalApp.<hash>.js` — component registry, `vueMapping` (`player -> "player-v2"`)
  - `bootstrap.<hash>.js` — lazy component table, `PlayerV2.<hash>.js` is `S4`
  - `PlayerV2.<hash>.js` — the wrapper that instantiates the Sportradar player
  - `Event.<hash>.js` — event page shell
- The page HTML embeds the whole page model as Vue attributes, e.g.
  `:groups="[{...}]"`. Inside, the player element looks like:

```json
{
  "content_id": 5, "type": "player", "type_id": 3,
  "data_url": "/eventcomponents/player/5/11655277/506189",
  "data": [{
    "eventID": 11655277,
    "videoID": 506189,
    "title": "Jahn Regensburg - Preußen Münster (Wiederholung)",
    "duration": 8895,
    "pay": true,
    "islivestream": false,
    "lanes": "/api/v3/player/lanes/event/11655277?token=…",
    "tracking": { "content_id": "event.jahn-regensburg-preussen-muenster.11655277" }
  }]
}
```

- `/eventcomponents/...` (the `data_url`) is **not** a fetchable API — 404.
  The data is inlined in the page.
- Player overlay element:

```html
<player-overlay
    :customer-id="2780"
    js-url="https://avplayer.sportradar.com/agamo/v2.5.3/avvpl-player.js"
    css-url="https://avplayer.sportradar.com/agamo/v2.5.3/avvpl-player.css">
</player-overlay>
```

## 2. Player instantiation (from `PlayerV2.<hash>.js`)

```js
let r = {
  playerLicenceKey: "3beac2dcb4f742f4a84d9f19af02c5fd",
  id: this.containerId,
  videoid: this.data[0].videoID,
  partnerid: this.customerId,                 // 2780
  streamFromConfig: true,
  configUrl: "/service/player/v2/videoConfig",
  configUrlData: this.getForcedConfigParameters(),
  autoplay: this.autoplay,
  language: "de",
  streamUrlParams: { sid: this.getSessionId(), uid: this.getUserId(), app: "Web", ua: encodeURIComponent(navigator.userAgent) },
  // …
};
window.player = new this.avvpl.setupPlayer(JSON.parse(JSON.stringify(r)));
```

Reload with a new video re-uses
`configUrl: "/service/player/v2/videoConfig?videoid=" + t`.

`avvpl-player.js` then:

1. validates the licence key against
   `https://licence.avplayer.sportradar.com/`
   (`licencekey:` + `domain:` headers),
2. merges the external config (`configUrl`) into its default config,
3. `POST`s `config.streamAccess` (see `loadStreamAccessFile`, `method:"POST"`),
4. parses `data["stream-access"]`, `data.stream`, `data.session`, `data.drmToken`,
   `data.multiDrm.token`, `data.streamSSAI`,
5. starts the heartbeat (`config.heartbeat.url` + `{{Ticket}}`).

Error codes in the player UI map 1:1 to these stages:
`100` config, `200` stream access, `300` stream data, `350–353` licence,
`500/501` heartbeat, `600–602` no playable source.

## 3. `/service/player/v2/videoConfig`

`GET /service/player/v2/videoConfig?videoid=<videoID>` — anonymous, `200`.

Relevant fields (video `506189`):

```json
{
  "videoid": 506189,
  "isLivestream": false,
  "isLive": true,
  "title": "Jahn Regensburg - Preußen Münster",
  "date": "2026-12-06T13:15:00+01:00",
  "metaInformation": { "mediatyp": "Wiederholung", "competition": "3. Liga", "round": "Spieltag 16" },
  "quality": { "labels": [ {"label":"Low","bitrate":400}, …, {"label":"FullHD","bitrate":4000} ] },
  "streamAccess": "https://www.magentasport.de/service/player/v2/streamAccess?videoId=506189&label=2780_hls",
  "streamUrlProviderInfo": { "providerClass": "StreamAccess",
     "data": { "streamAccessUrl": "…/streamAccess?videoId=506189&label=2780_hls" } },
  "heartbeat": { "enabled": true, "time": 300, "additionalRandomTimeRange": 60,
                 "url": "/service/heartbeat/v2/validate",
                 "initializeUrl": "/service/heartbeat/v2/initialize",
                 "method": "POST", "params": { "media": 506189 } },
  "advertisement": { "client": "ima", "enabled": true, "prerolls": [ … adition.com … ],
                     "ssaiSdks": { "dash": "/player/ssai/mm_dashjs_nowtilusssai_sdk.min.js",
                                   "hls": "/player/ssai/mmsmartstreaming_hlsjsplayer.min.js" } },
  "drmData": {
    "enabled": true, "streamKeeperEnabled": true, "provider": "verimatrix",
    "licenseType": {
      "widevine": { "licenseAcquisitionUrl": "https://mrpw.dtts.vcas.eu2.verimatrixcloud.net:8063/?authenticator=",
                    "licenseAcquisitionUrlStreamKeeper": "https://multidrm.core.verimatrixcloud.net/widevine?Authorization=" },
      "fairplay": { "licenseAcquisitionUrl": "https://fpsa.dtts.vcas.eu2.verimatrixcloud.net:8064/fpsa/v1.0?authenticator=",
                    "licenseAcquisitionUrlStreamKeeper": "https://multidrm.core.verimatrixcloud.net/fairplay?Authorization=",
                    "certificate": "https://www.magentasport.de/fps_certificate.der" }
    },
    "tokenUrl": "https://www.magentasport.de/service/drm/token/generate"
  },
  "handlers": ["hls", "html5", "dash"],
  "swf": "https://avplayer-cdn.sportradar.com/dist/srplayer.swf",
  "correlatedUrl": "/api/v3/player/eventvideos/event/11655277?token=…"
}
```

Note: for the **free** highlight (`506188`) `drmData.tokenUrl` is
`/service/drm/token/free`; for the paywall asset it is
`/service/drm/token/generate`.

## 4. `/service/player/v2/streamAccess`

`POST /service/player/v2/streamAccess?videoId=<videoID>&label=<customerId>_<proto>`

Behaviour matrix:

| request | result |
| --- | --- |
| `GET …/streamAccess?videoId=506188&label=2780_hls` | `404` |
| `POST …` free asset `506188` | `200` + clear manifests |
| `POST …` paywalled asset `506189` (no session) | `401` |
| `POST …` with valid logged-in cookies | `200` + manifests + `multiDrm.token` |

Example body for `506188`:

```json
{"code":1,"status":"success","message":"",
 "data":{
   "stream":{"dash":"https://s21.tv.telekom.net/msport01/2026/fussball/3l/261206_reg_prm/gr/mpd/index.mpd",
             "hls":"https://s21.tv.telekom.net/msport01/2026/fussball/3l/261206_reg_prm/gr/hls/index.m3u8",
             "snappyTv":"","tvChannel":""},
   "backup":{"dash":"","hls":""},
   "streamSSAI":{"dash":"","hls":""},
   "drmToken":"Vm0wd2VHUXhTWGhpUm1oVFYwZFNVRlpzWkc5V01XeDBaVVYwVjFKdGVGWlZNakEx…",
   "multiDrm":{"token":"eyJ0eXAiOiJKV1QiLCJhbGciOiJFUzI1NiIsImtpZCI6Ijg2MGI0YTI4…"},
   "ssaiEnabledDash":true,"ssaiEnabledHls":false}}
```

Manifest characteristics (free highlight, HLS):

```
640k   480x270@25   avc1.4d401e / mp4a.40.2
1227k  640x360@25
2274k  960x540@25
4393k 1280x720@50
6487k 1920x1080@50
```

The manifests are **clear** (no `#EXT-X-KEY` / `<ContentProtection>` on the free
asset), so plain `ffmpeg`/`yt-dlp` can remux them. Paid assets additionally rely
on the Verimatrix licence round-trip driven by `multiDrm.token`.

## 5. Other endpoints probed

| path | result |
| --- | --- |
| `/api/v3/player/event-page-content/<videoId>` | `404` (referenced by `Event.<hash>.js`) |
| `/api/v3/player/playback/video/<id>` | `404` |
| `/api/v3/player/lanes/event/<eventId>?token=…` | `200`, related lanes JSON |
| `/eventcomponents/player/<…>` | `404` |
| `https://avplayer.sportradar.com/agamo/v2.5.3/config?…` | `403` |

The `token=` on `lanes`/`eventvideos` URLs is generated server-side per page
render; it is only valid for those lane endpoints and is not needed for
`/service/player/v2/*`.

## 6. Sportradar docs

- https://docs.sportradar.com/resources/audiovisual
- Products: LCO (live channel online), LCP (promotion/clips), LCR, emBET, Match Pulse.
- Player bundle exposes `setupPlayer(config)` / `setupPlayerAsync(config)`; the
  config keys used above (`playerLicenceKey`, `videoid`, `partnerid`, `configUrl`,
  `streamAccess`, `drmData`, `heartbeat`) match the official
  "VPL / avvpl" integration docs.

## 7. Paywall test result (video `506189`, full replay)

Tested with a live logged-in session and again without any cookies.

**Step 1 — `streamAccess` still 401 without cookies.** With a valid session the
browser gets `200`; anonymously it is `401`, so the entitlement check lives in
that endpoint (and in `/service/drm/token/generate`), not in the CDN.

**Step 2 — the CDN manifests are reachable anonymously**, which was the
surprise. The replay and the highlight live under *different* path prefixes:

| asset | path prefix | manifest | encrypted? |
| --- | --- | --- | --- |
| highlight `506188` | `…/261206_reg_prm/gr/…` | `gr/hls/index.m3u8`, `gr/mpd/index.mpd` | **no** — clear, 270p…1080p50, downloadable |
| replay `506189` | `…/261206_reg_prm/rl/…` | `rl/hls/index.m3u8`, `rl/mpd/index.mpd` | **yes** |

So there is no paywall *in front* of the replay manifest — the protection is the
DRM inside it. Evidence:

```
# rl/hls/5.m3u8
#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://<asset-kid>",
            KEYFORMAT="com.apple.streamingkeydelivery",KEYFORMATVERSIONS="1"

# rl/mpd/index.mpd
<ContentProtection schemeIdUri="urn:mpeg:dash:mp4protection:2011" value="cenc" cenc:default_KID="…"/>
<ContentProtection schemeIdUri="urn:uuid:9a04f079-9840-4286-ab92-e65be0885f95" value="MSPR 2.0"/>   <!-- PlayReady -->
<ContentProtection schemeIdUri="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed" …/>                    <!-- Widevine -->
```

`yt-dlp` refuses it:

```
ERROR: [generic] index: This video is DRM protected
```

**Conclusion.** For paywalled assets the flow is: session cookie →
`streamAccess` (`200`) → `multiDrm.token` → Verimatrix licence
(`multidrm.core.verimatrixcloud.net/{widevine,fairplay}`) → CENC/FairPlay keys.
The manifest alone is not enough, and deliberately so. There is no
"clear stream behind a paywall" here — the CDN just doesn't hide the encrypted
manifest, only the keys.

Accordingly, neither the plugin nor `magentasport.py` attempts key handling:
they resolve and download **clear** assets (highlights, free clips, and previews)
and fail loudly with a readable message otherwise. Verdict: **the replay
`506189` is not downloadable with yt-dlp without DRM circumvention** — out of
scope for this research and for the tool.
