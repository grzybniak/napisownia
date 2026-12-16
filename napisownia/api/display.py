"""DISPLAY / READER / CONTROL views.

Three read-only HTML frontends plus a JSON snapshot endpoint.  Each page
subscribes to the shared presentation state over WebSocket (/ws/display,
/ws/reader) and paints the slide text the projector / phone / operator
panel needs.  These are minimal shells: the richer UIs are fleshed out in
later steps, but they wire end-to-end now.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from ..core.config import get_settings
from ..core.i18n import render_page

router = APIRouter()

NA_ROOT_URL_ = get_settings().root


def _apply_prefix(html: str, base: str) -> str:
    """Prefix every root-absolute URL the page references.

    The templates are written for the host root; when the app runs under a
    base path (NAPISOWNIA_BASE_PREFIX) the browser must reach
    ``{base}{path}``.  Only URL-valued positions are rewritten (href /
    fetch / WebSocket / redirect targets) so prose like
    ``title="Projektor ( /display )"`` is left untouched.
    """
    if not base:
        return html

    def _join(url: str) -> str:
        """Join ``base`` and a leading-``/`` url without a double slash.

        Idempotent: if ``url`` is already prefixed with ``base`` it is
        returned unchanged, so applying this twice is a no-op.
        """
        if base.endswith("/"):
            if url == "/":
                return base
            if url.startswith(base):
                return url
            return base + url[1:]
        if url == base:
            return url
        if url.startswith(base + "/"):
            return url
        return base + url

    patterns = [
        # href="/path"  (nav links, icon <link>)
        (r"href=(['\"])(/[^'\"]*?)(['\"])", lambda m: f"href={m.group(1)}{_join(m.group(2))}{m.group(3)}"),
        # href = "/path"  (JS assignment, e.g. readerUrl = "/reader")
        (
            r"(href\s*=\s*)(['\"])(/[^'\"]+)(['\"])",
            lambda m: f"{m.group(1)}{m.group(2)}{_join(m.group(3))}{m.group(4)}",
        ),
        # src="/path"  (JS assignment, both quote styles)
        (r"\bsrc\s*=\s*(['\"])(/[^'\"]*)(['\"])", lambda m: f"src = {m.group(1)}{_join(m.group(2))}{m.group(3)}"),
        # fetch('/path')  /  fetch("/path")
        # also matches: fetch(location.pathname.replace(/[^/]*$/,'') + '/path')
        # The optional prefix covers: string array access, function call + concat
        (
            r"fetch\(\s*(?:\[[^]]*\]\s*\+\s*|\([^)]*\)\s*\+\s*)?(['\"])(/[^'\"]*?)(['\"])",
            lambda m: f"fetch({m.group(1)}{_join(m.group(2))}{m.group(3)}" if m.lastindex >= 3 else m.group(0),
        ),
        # fetch(location.pathname.replace(/[^/]*$/,'') + '/path')
        # The regex inside .replace() contains / which breaks [^)]* — handle explicitly
        (
            r"fetch\(\s*location\.pathname\.replace\(/\[\^/+\]\*\$\s*,\s*['\"]\w*['\"]\) \s*\+\s*(['\"])(/[^'\"]*?)(['\"])",
            lambda m: f"fetch(location.pathname.replace(/[^/]*$/,'') + {m.group(1)}{_join(m.group(2))}{m.group(3)}",
        ),
        # fetch('/api' + path)  /  fetch("/api" + ...)
        (r"(fetch\s*\(s*)(['\"])([^'\"]+)\1", lambda m: f"{m.group(1)}{m.group(2)}{_join(m.group(3))}{m.group(2)}"),
        # const url = "/api/..."  /  const url='/api/...'
        # (also `url = "/..."`, `next = "/..."`, `readerUrl = "/reader"`)
        (
            r"([A-Za-z_$]\w*[^=>\n]*?=\s*)(['\"])(/[^'\"]+)(['\"])",
            lambda m: f"{m.group(1)}{m.group(2)}{_join(m.group(3))}{m.group(4)}",
        ),
        # prev: "/api/state/prev"  (ACTION_URL object literal, colon syntax)
        (
            r"([a-zA-Z_]\w*:\s*)(['\"])(/[^'\"]+)(['\"])",
            lambda m: f"{m.group(1)}{m.group(2)}{_join(m.group(3))}{m.group(4)}",
        ),
        # WS:  ...'//'+location.host+'/path'  (protocol-prefixed, double slash)
        (
            r"(['\"])(//\s*\+\s*location\.host\s*\+\s*['\"][^'\"]*?)\1",
            lambda m: (
                f"{m.group(1)}//+{_join(m.group(2).strip().lstrip(chr(39)).lstrip(chr(34)).rstrip(chr(39)).rstrip(chr(34)))}{m.group(1)}"
            ),
        ),
        # WebSocket:  ...location.host+'/path'  (no protocol prefix)
        (
            r"location\.host\s*\+\s*(['\"])(/[^'\"]*)(['\"])",
            lambda m: f"location.host+{m.group(1)}{_join(m.group(2))}{m.group(3)}",
        ),
        # redirect:  location.href = '/path'  (also window.location.href)
        (
            r"location\.href\s*=\s*(['\"])(/[^'\"]*)(['\"])",
            lambda m: f"location.href = {m.group(1)}{_join(m.group(2))}{m.group(3)}",
        ),
        # window.open('/path')
        (
            r"window\.open\((['\"])(/[^'\"]*)(['\"])",
            lambda m: f"window.open({m.group(1)}{_join(m.group(2))}{m.group(3)}",
        ),
        # ternary true branch:  cond ? "/path"
        (r"(\?\s+)(['\"])(/[^'\"]*?)(['\"])", lambda m: f"{m.group(1)}{m.group(2)}{_join(m.group(3))}{m.group(4)}"),
        # ternary false branch:  ... : "/path"
        (r"(\s*:\s+)(['\"])(/[^'\"]*?)(['\"])", lambda m: f"{m.group(1)}{m.group(2)}{_join(m.group(3))}{m.group(4)}"),
    ]
    for pat, fn in patterns:
        html = re.sub(pat, fn, html)
    return html


def _page(html: str, lang: str | None = None) -> HTMLResponse:
    """HTMLResponse for an app page.

    ``no-store`` + ``no-cache``: these pages embed a session-aware login wall
    and their behavior changes across deployments, so a stale browser-cached
    copy (e.g. an old login script) must never be served.

    ``lang``: if given, the HTML template is rendered through
    ``render_page(html, lang)`` so ``{{ key }}`` placeholders are
    substituted with the string for that language.  If ``lang`` is None,
    the template is served as-is (no substitution) — used for the
    pre-login pages and the song-editor page, which do not yet use
    placeholders.
    """
    if lang is not None:
        html = render_page(html, lang)
    html = _apply_prefix(html, get_settings().root)
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "No-cache",
            "Expires": "0",
        },
    )


def _snapshot(request: Request) -> dict:
    """Full render payload a client needs to paint the current frame."""
    svc = request.app.state.service
    hub = getattr(request.app.state, "hub", None)
    payload = svc.render_payload()
    payload["version"] = int(hub.version if hub is not None else 0)
    return payload


@router.get("/api/display/snapshot")
def display_snapshot(request: Request) -> dict:
    return _snapshot(request)


# --- Landing: the front door linking every view --------------------------
_HOME_HTML = """<!doctype html><html lang="{{ lang }}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{home_title}}</title>
<style>
:root{--bg:#080f24;--panel:#111a3a;--panel-2:#0d1530;--line:#243458;--muted:#91a2c4;--text:#f4f7ff;--cyan:#38bdf8}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,sans-serif;display:flex;min-height:100vh;align-items:center;justify-content:center;padding:24px}
.wrap{max-width:720px;width:100%}
h1{font-size:34px;margin:0 0 4px;letter-spacing:.02em}
.sub{color:var(--muted);margin:0 0 28px}
.grid{display:grid;gap:14px}
a.card{display:block;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px 20px;text-decoration:none;color:var(--text);transition:background .15s,border-color .15s,transform .1s}
a.card:hover{background:var(--panel-2);border-color:var(--cyan);transform:translateY(-1px)}
a.card .t{font-size:19px;font-weight:600;display:flex;align-items:center;gap:10px}
a.card .d{color:var(--muted);font-size:14px;margin-top:4px}
a.card .ico{font-size:22px}
.path{font-family:ui-monospace,monospace;font-size:12px;color:var(--cyan);opacity:.8}
</style></head>
<body><div class="wrap">
<h1>{{home_title}}</h1>
<p class="sub">{{home_subtitle}}</p>
<div class="grid">
<a class="card" href="{{NA_ROOT_URL}}/display"><span class="t"><span class="ico">🖥️</span>{{home_display}} <span class="path">/display</span></span><span class="d">{{home_display_hint}}</span></a>
<a class="card" href="{{NA_ROOT_URL}}/reader"><span class="t"><span class="ico">📖</span>{{home_reader}} <span class="path">/reader</span></span><span class="d">{{home_reader_hint}}</span></a>
<a class="card" href="{{NA_ROOT_URL}}/control"><span class="t"><span class="ico">🎛️</span>{{home_control}} <span class="path">/control</span></span><span class="d">{{home_control_hint}}</span></a>
<a class="card" href="{{NA_ROOT_URL}}/qrcode"><span class="t"><span class="ico">📱</span>{{home_qrcode}} <span class="path">/qrcode</span></span><span class="d">{{home_qrcode_hint}}</span></a>
</div>
</div></body></html>"""


@router.get("/", response_class=HTMLResponse)
def home_page() -> HTMLResponse:
    """Front door linking every view (/display, /reader, /control)."""
    return _page(_HOME_HTML, lang=get_settings().lang)


# --- minimal HTML shells (enhanced in later steps) -----------------------

# Projector view: one big slide on a dark background. The active DISPLAY profile
# (font/size/margin/alignment) is applied live from the render payload, so a
# control-side profile switch re-styles the projector without a refresh.
_DISPLAY_HTML = """<!doctype html><html lang="{{ lang }}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="icon" type="image/svg+xml" href="/favicon.svg">
<title>{{ display_title }} · Display</title>
<style>
  html,body{margin:0;height:100%;background:#000;color:#fff;
    font-family:Georgia,'Times New Roman',serif;display:flex;
    align-items:center;justify-content:center;}
#stage{max-width:100%;padding:5vh 6vw;text-align:center;position:relative;z-index:10;}
#title{font-size:3vw;opacity:.6;margin-bottom:2vh;}
   /* U9 (V3): placeholder image is painted full-bleed over stage when shown. */
   /* Tło (background): a low z-index variant keeps the image UNDER the text;
      draw() switches phimg's z-index between 5 (background) and 20 (cover). */
   #phimg.bg{z-index:5;}
   #phimg{display:none;position:fixed;top:0;left:0;width:100vw;height:100vh;object-fit:cover;z-index:20;box-sizing:border-box;}
   #phblack{display:none;position:fixed;inset:0;background:#000;z-index:19;}
   #slide{font-size:4.5vw;line-height:1.35;white-space:pre-wrap;}
   #meta{position:fixed;bottom:8px;right:12px;font-size:12px;opacity:.35}
/* G4 (V2): minimal nav bar.  HIDDEN by default so a projector stays clean;
   show it with ?nav=1 (operator demo) — clicking a button runs the SAME
   handler as the keyboard map below. */
#nav{position:fixed;bottom:6px;left:12px;display:none;gap:8px;font-size:12px;opacity:.4}
#nav.show{display:flex}
#nav button{background:#222;color:#eee;border:1px solid #444;border-radius:4px;
  padding:3px 8px;cursor:pointer;font-family:system-ui,sans-serif}
/* QR presentation mode (projector): two cards mirroring the /qrcode page. */
#qrpanel{display:none;position:fixed;inset:0;z-index:30;box-sizing:border-box;
  flex-direction:row;align-items:center;justify-content:center;gap:4vw;padding:4vw;
  background:#1a1a2e}
#qrpanel.show{display:flex}
#qrpanel .card{background:#16213e;border:2px solid #0f3460;border-radius:16px;
  padding:2vw;text-align:center;flex:1 1 0;max-width:44vw}
#qrpanel .card h2{margin:0 0 1.2vw;color:#e94560;font-size:2.2vw;font-weight:600}
#qrpanel .card img{width:24vw;height:24vw;max-width:70vw;max-height:70vh;border-radius:12px;margin:0 auto}
#qrpanel .card .info{margin:1.2vw 0 0;font-size:1.6vw;color:#a0a0a0;word-break:break-all}
#qrpanel .card .cap{margin:1vw 0 0;font-size:1.4vw;color:#91a2c4}
</style></head><body>
<div id="stage"><div id="slide"></div></div>
<div id="phblack" aria-hidden="true" style="display:none;position:fixed;inset:0;background:#000;z-index:19;cursor:pointer"></div>
<img id="phimg" alt="" aria-hidden="true" class="bg" style="display:none;position:fixed;inset:0;width:100vw;height:100vh;object-fit:cover;z-index:5;box-sizing:border-box;cursor:pointer">
<div id="qrpanel" aria-hidden="true">
  <div class="card"><h2>{{ connect_wifi_title }}</h2><img id="qrimg-wifi" alt="WiFi QR"><div class="info" id="qrwifi-info"></div><div class="cap">{{ connect_wifi_hint }}</div></div>
  <div class="card"><h2>{{ open_reader_title }}</h2><img id="qrimg-reader" alt="Reader QR"><div class="info" id="qrreader-info"></div><div class="cap">{{ open_reader_hint }}</div></div>
</div>
<input id="phfile" type="file" accept="image/*" style="display:none">
<div id="nav">
  <button data-act="prev">◀</button><button data-act="first">⣿</button>
  <button data-act="cover">◼</button><button data-act="last">⢿</button>
  <button data-act="next">▶</button>
</div>
<div id="meta"></div>
<script>
const ws = new WebSocket((location.protocol==='https'?'wss':'ws')+'://'+location.host+'/ws/display?src=display');
const $=id=>document.getElementById(id);
// Apply the active profile's CSS; fall back to the element defaults if absent.
function applyProfile(p){
  const st=p&&p.profile?p.profile:null;
  const slide=$('slide'), title=$('title');
  const body=document.body, stage=$('stage');
  if(st){
    slide.style.fontFamily=st.font||'';
    slide.style.fontSize=(st.font_size!=null?st.font_size:90)+'px';
    slide.style.lineHeight=st.line_height||'1.1';
    slide.style.textAlign=st.alignment||'center';
    slide.style.maxWidth=st.width||'';
    // U12: per-element margin/padding. The legacy `margin` (px) stays the
    // slide's margin; the new fields add padding on the slide and full
    // margin/padding control on #stage and body.
    slide.style.margin=st.margin!=null?(st.margin)+'px':'';
    if(st.slide_padding_x!=null||st.slide_padding_y!=null)
      slide.style.padding=st.slide_padding_y+'px '+st.slide_padding_x+'px';
    else if(st.slide_padding!=null) slide.style.padding=st.slide_padding;
    if(stage){
      if(st.stage_margin!=null) stage.style.margin=st.stage_margin;
      if(st.stage_padding!=null) stage.style.padding=st.stage_padding;
    }
    if(body){
      if(st.body_margin!=null) body.style.margin=st.body_margin;
      if(st.body_padding!=null) body.style.padding=st.body_padding;
      // U12c: whole-screen background color.
      if(st.bg_color) body.style.background=st.bg_color;
    }
    // U12c: font color + whitespace on #slide. `whitespace` is a bool:
    // checked → pre-wrap (preserves file spacing/newlines), unchecked → normal.
    if(st.font_color) slide.style.color=st.font_color;
    slide.style.whiteSpace = (st.whitespace===false) ? 'normal' : 'pre-wrap';
    if(title) title.style.fontFamily=st.font||'';
  }else{
    slide.style.fontFamily=''; slide.style.fontSize='';
    slide.style.margin=''; slide.style.maxWidth='';
    slide.style.color=''; slide.style.whiteSpace='pre-wrap';
  }
}
function draw(p){
  currentSnap = p || null;
  const cs=(p&&p.current_slide)?String(p.current_slide.text||''):'';
  applyProfile(p);
  const prof = p && p.profile;
  const basePx = (prof && prof.font_size!=null) ? prof.font_size : 64;
  const cov=!!(p&&p.cover_enabled);
  const qr=!!(p&&p.qr_enabled);
  const bg = p && p.background_enabled;
  // QR mode (V4 §20): paint the same two QR codes as /qrcode (WiFi + Reader)
  // and hide the slide text. QR has priority over cover.
  const qrpanel=$('qrpanel'), qiW=$('qrimg-wifi'), qiR=$('qrimg-reader'),
        qiw=$('qrwifi-info'), qir=$('qrreader-info');
  if (qr && (p.qr_data_uri || p.wifi_qr || p.reader_qr)) {
    if (qrpanel) qrpanel.classList.add('show');
    if (qiW) { if (p.wifi_qr) { qiW.src=p.wifi_qr; qiW.style.display='block'; } else { qiW.style.display='none'; qiW.removeAttribute('src'); } }
    if (qiR) { if (p.reader_qr) { qiR.src=p.reader_qr; qiR.style.display='block'; } else { qiR.style.display='none'; qiR.removeAttribute('src'); } }
    if (qiw) qiw.textContent = p.wifi_text ? ('{{ wifi_network }}: '+p.wifi_text + (p.wifi_password ? ('\\n{{ wifi_password }}: '+p.wifi_password) : '')) : '';
    if (qir) qir.textContent = p.reader_text || '';
  } else {
    if (qrpanel) qrpanel.classList.remove('show');
    if (qiW) { qiW.style.display='none'; qiW.removeAttribute('src'); }
    if (qiR) { qiR.style.display='none'; qiR.removeAttribute('src'); }
  }
  const showCov = cov && !qr;
  // G6.5 / Space=żaślepe: a cover must hide the TITLE and the META line too,
  // not just the slide -- cov hides the slide and meta together.
  const title=(p&&p.song_title)?p.song_title:'';
  // U9 (V3): paint the placeholder (zaślepe) image when the cover is up.
  // resolve_event_placeholder already resolved custom -> global -> None (black),
  // so `p.placeholder` is the image dict for this screen or null.
  // The projector view is read-only: no clicks, no upload — it only paints
  // whatever the control side set.
  const phblack = $('phblack');
  const phimg = $('phimg');
  if (phimg) {
     const phSrc = (showCov && p.placeholder)
       ? (p.placeholder.thumb_url || p.placeholder.data_uri)
       : (bg && p.background_image)
       ? (p.background_image.thumb_url || p.background_image.data_uri)
       : null;
     if (showCov && p.placeholder && phSrc) {
       phimg.src = phSrc;
       phimg.style.display = 'block';
       phimg.style.border = '0';
       phimg.style.zIndex = '20';  // cover: na wierzchu (pod QR)
       phimg.classList.remove('bg');
     } else if (bg && p.background_image && phSrc) {
       phimg.src = phSrc;
       phimg.style.display = 'block';
       phimg.style.border = '0';
       phimg.style.zIndex = '5';   // background: pod tekstem (stage ma z-index 10)
       phimg.classList.add('bg');
     } else {
       phimg.style.display = 'none';
       phimg.style.border = '0';
       phimg.style.zIndex = '';    // reset do wartości z CSS
       phimg.classList.remove('bg');
       phimg.removeAttribute('src');
     }
    }
   // Black cover only when active AND no image is uploaded (and no QR).
   if (phblack) phblack.style.display = (showCov && !(p.placeholder && p.placeholder.data_uri)) ? 'block' : 'none';
  // G6.5 p.2: a no-image cover always wipes the slide text -> black bg only.
  // (old code kept a '·' placeholder while text was present, so the cover
  // never actually hid it).  cov = p.cover_enabled; cs = current slide text.
  $('slide').textContent=(cov||qr)?'':cs;
  $('meta').textContent=(cov||qr)?'':(title?(title+' · '+(p.slide_index+1)+'/'+p.slide_count):'');
  // U17: after the text is painted, fit it to the viewport when the profile
  // asks (autoshrink).  Run on the next frame so the layout is settled.
  requestAnimationFrame(()=>fitSlide(prof, basePx));
}
// U17/U17b: fit-to-viewport with a line-count threshold.
//
// The slide only shrinks when, at the profile's base font size, it renders
// MORE than `threshold` visual lines.  Slides at/below the threshold keep the
// fixed profile size (rendered "normally", no shrinking).  When it does
// exceed the threshold we binary-search the font size DOWN (never enlarging)
// until the text fits the viewport.
//
// U17b fix: the available space is the STABLE window viewport minus the
// stage's padding — NOT #stage's own clientHeight.  #stage has no fixed
// height (it grows with its content), so measuring the stage height is a
// circular reference that is always "big enough" and therefore never shrinks.
// Using window.innerHeight/innerWidth is stable and correct.
function fitSlide(prof, basePx){
  const slide=$('slide');
  if(!slide) return;
  if(!(prof && prof.autoshrink===true)){
    // OFF (or no profile): restore the profile's fixed size.
    slide.style.fontSize=basePx+'px';
    return;
  }
  const stage=slide.parentElement; // #stage
  const pad = getComputedStyle(stage);
  const pl=parseFloat(pad.paddingLeft||0)||0, pr=parseFloat(pad.paddingRight||0)||0;
  const pt=parseFloat(pad.paddingTop||0)||0,  pb=parseFloat(pad.paddingBottom||0)||0;
  const availW = Math.max(1, window.innerWidth  - pl - pr);
  const availH = Math.max(1, window.innerHeight - pt - pb);

  // Measure the slide at the base size to (1) count its visual lines and
  // (2) decide whether it overflows.
  slide.style.fontSize=basePx+'px';
  const linePx = parseFloat(getComputedStyle(slide).lineHeight)||basePx||1;
  const text = slide.textContent || '';
  const lines = text ? Math.ceil(slide.scrollHeight / linePx) : 0;
  const fitsAtBase = slide.scrollWidth<=availW+1 && slide.scrollHeight<=availH+1;

  const threshold = (prof.shrink_threshold!=null && prof.shrink_threshold>=0)
    ? prof.shrink_threshold : 5;
  // Only shrink when the slide is long enough AND it doesn't already fit.
  if(lines <= threshold || fitsAtBase){
    slide.style.fontSize=basePx+'px';   // normal: keep the profile size
    return;
  }

  // Binary search: largest font size (1..basePx) that fits the viewport.
  let lo=1, hi=basePx, best=1;
  while(lo<=hi){
    const mid=(lo+hi)>>1;
    slide.style.fontSize=mid+'px';
    if(slide.scrollWidth<=availW+1 && slide.scrollHeight<=availH+1){
      best=mid; lo=mid+1;
    } else {
      hi=mid-1;
    }
  }
  slide.style.fontSize=best+'px';
}
ws.onmessage=e=>{try{draw(JSON.parse(e.data).payload);}catch(_){}};
fetch('/api/display/snapshot').then(r=>r.json()).then(draw).catch(_=>{});

// /display is a read-only projector view. Upload and placeholder controls
// are intentionally available only on /control/list.

// /display is a read-only projector view. State changes are made only from
// /control; this page has no click or keyboard handlers that call write APIs.
</script></body></html>
"""


# Phone reader: the SAME live slide as /display, but with THIS device's OWN text
# settings (font / size / line-height / width / alignment) persisted in
# localStorage, so a reader's settings never leak into anyone else's DISPLAY.
# It subscribes to /ws/reader (its own route, same source of truth) and needs no
# control rights. It deliberately does NOT read payload.profile (that is the
# projector's); the reader paints only from its own settings.
_READER_HTML = """<!doctype html><html lang="{{ lang }}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="icon" type="image/svg+xml" href="/favicon.svg">
<title>{{ reader_title }}</title>
<style>
  html,body{margin:0;height:100%;background:#111;color:#eee;
    font-family:system-ui,sans-serif;}
  #wrap{max-width:520px;margin:0 auto;height:100%;display:flex;flex-direction:column;}
  .bar{display:flex;justify-content:space-between;align-items:center;
    background:#1b1b1b;padding:8px 12px;font-size:13px;opacity:.85}
  #stage{padding:16px;flex:1;overflow:auto;}
  #title{opacity:.6;font-size:14px;margin-bottom:8px}
  #event-title{opacity:.5;font-size:12px;margin-bottom:6px;text-transform:uppercase;letter-spacing:.08em}
  #slide{white-space:pre-wrap}
  /* Tło (background): the background image painted full-bleed UNDER the text.
     #wrap sits on top (position:relative;z-index:10) so the lyrics stay legible. */
  #phimg{display:none;position:fixed;inset:0;width:100vw;height:100vh;object-fit:cover;z-index:5;box-sizing:border-box}
  #wrap{position:relative;z-index:10}
  #gear{background:none;border:0;color:#eee;font-size:18px;cursor:pointer}
  #settings{display:none;background:#0d0d0d;border-top:1px solid #333;padding:10px 12px;font-size:13px}
  #settings.open{display:block}
  #settings label{display:block;margin:6px 0}
  #settings select,#settings input{width:100%;padding:5px}
</style></head><body>
<div id="wrap">
  <div class="bar"><a href="/" style="color:inherit;text-decoration:none" title="{{ reader_back }}">{{ reader_title }}</a> · <span id="loc">—</span>
    <button id="gear" title="{{ reader_settings }}">⚙</button></div>
  <div id="settings">
    <label>{{ reader_font }} <input type="text" id="f_font" placeholder="serif"></label>
    <label>{{ reader_size }} <input type="range" id="f_size" min="16" max="120" step="2" value="34"></label>
    <label>{{ reader_lh }} <input type="range" id="f_lh" min="1" max="3" step="0.05" value="1.4"></label>
    <label>{{ reader_width }} <input type="range" id="f_width" min="280" max="820" step="10" value="520"></label>
    <label>{{ reader_align }}
      <select id="f_align">
        <option value="left">lewe</option>
        <option value="center" selected>{{ reader_align_center }}</option>
        <option value="justify">{{ reader_align_justify }}</option>
        <option value="right">{{ reader_align_right }}</option>
      </select></label>
  </div>
  <div id="stage"><div id="event-title"></div><div id="title"></div><div id="slide"></div></div>
</div>
<img id="phimg" alt="" aria-hidden="true">
<script>
const LS='napisownia.reader.v1';
// THIS device's own settings, independent of any DISPLAY profile.
const DEFAULTS={font:'',size:90,lh:1.1,width:520,align:'center'};
let S=Object.assign({},DEFAULTS);
(function load(){try{const j=JSON.parse(localStorage.getItem(LS));
  if(j&&typeof j==='object')S=Object.assign(S,j);}catch(_){}})();
const $=id=>document.getElementById(id);
// Apply ONLY this reader's own settings; never touches the projector's profile.
function applyReaderSettings(){
  const sl=$('slide');
  sl.style.fontFamily=S.font||'';
  sl.style.fontSize=S.size+'px';
  sl.style.lineHeight=S.lh;
  $('wrap').style.maxWidth=S.width+'px';
  sl.style.textAlign=S.align;
}
function saveSettings(){try{localStorage.setItem(LS,JSON.stringify(S))}catch(_){}}
function bind(input,key){const el=$(input);
  el.value=S[key];
  el.oninput=()=>{S[key]=el.tagName==='SELECT'?el.value:
    parseFloat(el.value);applyReaderSettings();saveSettings();};}
bind('f_font','font');bind('f_size','size');bind('f_lh','lh');
bind('f_width','width');bind('f_align','align');
$('gear').onclick=()=>$('settings').classList.toggle('open');
// Paint from the live payload; reader shows only the slide text (cover-aware),
// styled by its OWN settings above — payload.profile is intentionally ignored.
function draw(p){
  currentSnap = p || null;
  const cs=(p&&p.current_slide)?String(p.current_slide.text||''):'';
  $('title').textContent=(p&&p.song_title)||'';
  $('event-title').textContent=(p&&p.event_title)||'';
  $('loc').textContent=(p&&p.song_title)?((p.slide_index+1)+'/'+p.slide_count):'—';
  // Tło (background): paint the background image UNDER the text when the
  // projector has it on; #phimg (fixed, z-index 5) sits under #wrap (z 10).
  const phimg=$('phimg');
  if(phimg){
    if(p && p.background_enabled && p.background_image){
      const src = p.background_image.thumb_url || p.background_image.data_uri;
      if(src){
        phimg.src=src;
        phimg.style.display='block';
      } else {
        phimg.style.display='none';
        phimg.removeAttribute('src');
      }
    } else {
      phimg.style.display='none';
      phimg.removeAttribute('src');
    }
  }
  // Reader ALWAYS shows the text, even when the projector is covered —
  // the singer's phone must stay lit while the screen is black.  Cover only
  // wipes the projector.
  $('slide').textContent=cs;
  applyReaderSettings();
}
let currentSnap = null;
const ws=new WebSocket((location.protocol==='https'?'wss':'ws')+'://'+location.host+'/ws/reader');
ws.onmessage=e=>{try{const p=JSON.parse(e.data).payload;draw(p);currentSnap=p;loadPhList(true);}catch(_){}};
fetch('/api/display/snapshot').then(r=>r.json()).then(p=>{currentSnap=p;draw(p);}).catch(_=>{});
</script></body></html>
"""


_LIST_HTML = """<!doctype html><html lang="{{ lang }}"><!-- PLACEHOLDER panel --><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="dark"><meta name="theme-color" content="#ffffff"><link rel="icon" type="image/svg+xml" href="/favicon.svg">
<title>Napisownia · Panel</title>
<style>
:root{color-scheme:dark;--bg:#080f24;--panel:#111a3a;--panel-2:#0d1530;--line:#243458;--muted:#91a2c4;--text:#f4f7ff;--cyan:#38bdf8;--cyan-soft:rgba(56,189,248,.12);--green:#34d399;--amber:#fbbf24;}
html{color-scheme:dark;background-color:#080f24;color:#f4f7ff}
*{box-sizing:border-box}
html,body{margin:0;min-height:100%;background:radial-gradient(circle at 12% -10%,#172858 0,#080f24 42%);color:var(--text);font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;}
body{padding:0}
.wrap{width:min(1440px,100%);margin:0 auto;padding:0;border:0}
#panel{display:none}
#f,#msg,#panel{margin-top:22px}
.brand{display:flex;align-items:center;flex:0 0 auto;gap:8px;margin:0;padding:0}
.brand-title{display:flex;align-items:center;gap:8px}
.brand-icon{font-size:24px;color:var(--cyan);line-height:1}
.brand-name{font-size:28px;font-weight:800;letter-spacing:-.04em;background:linear-gradient(90deg,var(--cyan),#a5f3fc);background-clip:text;-webkit-background-clip:text;color:transparent}
.brand-subtitle{color:var(--muted);font-size:12px;display:none}
#topbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;width:100%;padding:12px 20px;background:linear-gradient(180deg,#131d40 0,#0d1530 100%);border:1px solid var(--line);border-top:0;border-radius:0 0 16px 16px;box-shadow:0 14px 34px rgba(0,0,0,.38)}
#topbar #nav{margin:0;flex:1 1 auto;justify-content:flex-end;gap:8px;padding:0;background:none;border:0;box-shadow:none}
#nav .sep{width:30px;height:30px;flex:0 0 auto;display:inline-flex;align-items:center;justify-content:center;border-radius:10px}
#nav .sep i{display:block;width:2px;height:18px;background:var(--line);border-radius:2px}
#nav button#logout{margin-left:0;width:30px;height:30px}
.wrap>h3{color:var(--text)}
#panel{position:relative}
#panel.authenticated{display:block}
#nav{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:0 0 14px;padding:10px 12px;background:rgba(17,26,58,.78);border:1px solid var(--line);border-radius:12px;box-shadow:0 12px 30px rgba(0,0,0,.18)}
#nav .chip{display:inline-flex;align-items:center;gap:5px;padding:0;background:none;border:0;font-size:13px;font-weight:600;color:var(--text);cursor:default}
#nav .chip .dot{width:8px;height:8px;border-radius:50%;background:#6b7280;flex:0 0 auto}
#nav .chip .num{min-width:12px;text-align:center;color:var(--muted)}
#nav .chip.ok .dot{background:var(--green);box-shadow:0 0 7px var(--green)}
#nav .chip.warn .dot{background:var(--amber);box-shadow:0 0 7px var(--amber)}
#nav .chip.ok .num{color:var(--text)}
#nav button#logout{width:30px;height:30px;margin-left:0;padding:0;display:inline-flex;align-items:center;justify-content:center;background:none;border:0;cursor:pointer;opacity:.7;border-radius:10px}
#nav button#logout:hover{opacity:1}
#nav button{width:auto;margin:0;padding:8px 12px;background:var(--panel-2);color:var(--text);border:1px solid var(--line);cursor:pointer;font-weight:600}
#nav button:hover{border-color:var(--cyan);background:var(--cyan-soft)}
#dashboard-layout{display:flex;align-items:stretch;gap:14px}
#dashboard-left{flex:1 1 auto;min-width:0}
#dashboard-right{flex:0 0 340px;min-width:280px}
#playlist{display:grid;grid-template-columns:1fr;gap:8px;padding:14px;background:var(--panel);border:1px solid var(--line);border-radius:12px}
#events{display:grid;grid-template-columns:minmax(0,1fr);gap:8px;margin-top:14px;padding:14px;background:var(--panel);border:1px solid var(--line);border-radius:12px}
#events label{display:flex;align-items:center;gap:8px;color:var(--muted)}
#songinfo{background:var(--panel-2);border:1px solid var(--line)!important;border-radius:10px;padding:14px!important;color:var(--muted)!important;min-height:100%}
#phwrap{background:var(--panel-2);border:1px solid var(--line)!important;border-radius:10px;padding:14px!important;color:var(--muted)!important}
/* U12: text/typography settings for /display — collapsible, matching #phwrap. */
#txtset{background:var(--panel-2);border:1px solid var(--line)!important;border-radius:10px;padding:12px 14px!important;color:var(--muted)!important}
#txtsethead{user-select:none;display:flex;align-items:center;gap:8px;font-size:13px;font-weight:700;color:var(--text);cursor:pointer}
#txtsethead .tset-ic{font-size:15px;line-height:1;filter:saturate(.85)}
#txtsethead #txtsetcaret{margin-left:auto;opacity:.6;transition:transform .15s}
#txtset.collapsed #txtsetbody{display:none}
#txtset.collapsed #txtsetcaret{transform:rotate(-90deg)}
#txtsetbody{margin-top:10px;display:flex;flex-direction:column;gap:9px}
/* V4: ad-hoc custom text box (foldable, mirrors #txtset styling) */
#custom{background:var(--panel-2);border:1px solid var(--line)!important;border-radius:10px;padding:12px 14px!important;color:var(--muted)!important}
#customhead{user-select:none;display:flex;align-items:center;gap:8px;font-size:13px;font-weight:700;color:var(--text);cursor:pointer}
#customhead .tset-ic{font-size:15px;line-height:1;filter:saturate(.85)}
#customhead #customcaret{margin-left:auto;opacity:.6;transition:transform .15s}
#custom.collapsed #custombody{display:none}
#custom.collapsed #customcaret{transform:rotate(-90deg)}
#custombody{margin-top:10px;display:flex;flex-direction:column;gap:9px}
#customhint{font-size:11px;opacity:.7}
#custom-text{width:100%;box-sizing:border-box;resize:vertical;min-height:48px;background:#0b0f16;border:1px solid var(--line);border-radius:8px;color:var(--text);font-size:14px;line-height:1.5;padding:8px 10px;font-family:inherit}
#custom-text:focus{outline:none;border-color:var(--cyan, #22d3ee)}
#custommsg{font-size:11px;opacity:.7;min-height:14px}
.trow{display:grid;grid-template-columns:92px 1fr 46px;align-items:center;gap:10px}
.trow .tlabel{font-size:12px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.trow .tval{font-size:12px;color:var(--text);text-align:right;font-variant-numeric:tabular-nums}
.trow input[type=range]{width:100%;margin:0;accent-color:var(--cyan);cursor:pointer}
.trow input[type=text],.trow select{background:var(--panel-2);color:var(--text);border:1px solid var(--line);padding:7px;border-radius:7px;font-size:13px}
/* U25: color rows get a wide right column for an editable hex field, and
   forced-color-adjust:none so no OS dark/forced-color theme can override the
   native color picker or our swatch (fixes white→dark-gray on Samsung Internet). */
.trow-hex{grid-template-columns:92px 44px 1fr}
.hexfield{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;letter-spacing:.03em;text-transform:uppercase;background:var(--panel-2);color:var(--text);border:1px solid var(--line);padding:6px 7px;border-radius:6px;width:100%}
.hexfield.invalid{border-color:#f87171;color:#fca5a5}
#ts_fcol,#ts_bcol,#ts_fcolsw,#ts_bcolsw{forced-color-adjust:none!important;color-scheme:light!important;-webkit-appearance:none!important}
#txtset-msg{font-size:11px;opacity:.7;margin-top:2px}
#phhead{user-select:none}
#phwrap.collapsed #phbody{display:none}
#phwrap.collapsed #phcaret{transform:rotate(-90deg)}
#searchhead{user-select:none}
#searchwrap.collapsed #searchbody{display:none}
#searchwrap.collapsed #searchcaret{transform:rotate(-90deg)}
#eventctl{grid-column:1/-1}
.pv{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-start;gap:6px;padding:10px 12px;border-radius:10px;min-height:68px}
.pvcur{flex:2;background:#0a0d12;border:1px solid rgba(34,211,238,.25);box-shadow:inset 0 0 24px rgba(0,0,0,.5),0 0 14px rgba(34,211,238,.07)}
.pvprev,.pvnext{background:#0e1219;border:1px solid #1f2733}
.pvcap{font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);opacity:.65}
.pvtext{flex:1;display:flex;align-items:center;justify-content:center;min-height:160px;font-size:13px;font-weight:700;line-height:1.3;text-align:center;color:var(--text);word-break:break-word;white-space:pre-line;max-width:100%}
.pvcur .pvtext{font-size:15px;color:#fff}
.pvprev .pvtext,.pvnext .pvtext{color:var(--muted);opacity:.82;font-size:12px}
.pvmeta{font-size:10px;opacity:.45;text-align:center;margin-top:2px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
#eventsel,#evtname,#evtdt,#q,#propose-search{background:var(--panel-2);color:var(--text);border:1px solid var(--line);padding:9px;border-radius:7px}
#preview{margin-top:12px}
#hint{margin-top:10px;display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;padding:9px 14px;background:var(--panel-2);border:1px solid var(--line);border-radius:8px;color:var(--muted);font-size:12px;line-height:1.5}
#hint .hitem{display:inline-flex;align-items:center;gap:6px;white-space:nowrap}
#hint .hicon{font-size:14px;line-height:1;filter:saturate(.85)}
#hint kbd{display:inline-block;padding:1px 7px;background:#0a0d12;border:1px solid var(--line);border-bottom-width:2px;border-radius:5px;font-family:inherit;font-size:11px;color:var(--text);line-height:1.4}
input,button{font-size:14px;border-radius:7px}
button:focus-visible,a:focus-visible,input:focus-visible,summary:focus-visible{outline:2px solid var(--cyan);outline-offset:2px}
@media(max-width:899px){#dashboard-layout{flex-direction:column}#dashboard-right{flex-basis:auto;min-width:0}#songinfo{display:none}#phwrap.collapsed,#searchwrap.collapsed{padding:8px 14px!important}}
/* Sheet-grid for the song list: [move ▲▼ | nr | tytuł | slajdy | akcje]. */
#songlist{display:flex;flex-direction:column;font-size:14px;line-height:1.5}
.sgrid{display:grid;grid-template-columns:52px 34px minmax(0,1fr) 54px 88px;column-gap:6px;align-items:center}
.shead{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);padding-bottom:5px;border-bottom:1px solid var(--line)}
.shead .scell-ord,.shead .scell-slides{text-align:center}
.srow{padding:4px 0;border-bottom:1px solid #1f2733;cursor:default}
.srow .scell-move,.srow .scell-act{display:flex;align-items:center;gap:2px}
.srow .scell-move{justify-content:flex-start}
.srow .scell-act{justify-content:flex-end}
.srow .scell-ord,.srow .scell-slides{text-align:center;color:var(--muted);font-variant-numeric:tabular-nums}
.srow .scell-title{cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.srow .scell-title.live{color:#22d3ee}
.live-badge{display:inline-block;font-size:10px;font-weight:600;padding:1px 6px;margin-left:8px;border-radius:4px;background:#22d3ee;color:#0a1420;white-space:nowrap}
.big-badge{display:inline-block;font-size:10px;font-weight:600;padding:1px 6px;margin-left:8px;border-radius:4px;background:#facc15;color:#1a1a0a;white-space:nowrap}
.srow-empty{padding:8px 2px;color:var(--muted)}
@media(max-width:899px){.sgrid{grid-template-columns:44px 28px minmax(0,1fr) 44px 78px}}
@media(min-width:900px){#dashboard-layout{width:100%}#playlist,#events,#songinfo{grid-column:auto;grid-row:auto}#preview,#chooser,#proposemodal,#searchwrap,#printwrap,#mng,#phwrap,#status,#hint{width:100%}}
</style>
</head><body>
  <div class="wrap">
  <div id="topbar">
    <div class="brand" aria-label="Napisownia"><a href="/" style="text-decoration:none"><div class="brand-title" title="{{ lst_back_menu }}"><span class="brand-icon" aria-hidden="true">▣</span><span class="brand-name">Napisownia</span></div></a></div>
    <div id="nav">
      <span class="chip" id="chip-display" title="Projektor ( /display )"><span class="dot"></span>🖥️&nbsp;<span class="num">0</span></span>
      <span class="chip" id="chip-reader" title="Remote reader ( /reader )"><span class="dot"></span>📖&nbsp;<span class="num">0</span></span>
      <span class="chip" id="chip-control" title="Kontrola ( /control )"><span class="dot"></span>🎛️&nbsp;<span class="num">0</span></span>
      <span class="chip" id="chip-cover" title="{{ lst_cover }}"><span class="dot"></span>◼</span>
      <span class="sep" aria-hidden="true"><i></i></span>
      <a href="/import-export" title="{{ lst_import_export }}" class="chip" style="cursor:pointer;text-decoration:none"><span class="dot" style="background:var(--cyan)"></span>📦&nbsp;Import/Eksport</a>
      <a href="/qrcode" title="Kody QR (WiFi + Reader)" class="chip" style="cursor:pointer;text-decoration:none"><span class="dot" style="background:var(--orange)"></span>📱&nbsp;{{ lst_qr_code }}</a>
      <button id="logout" type="button" title="Wyloguj" aria-label="Wyloguj"><img alt="" width="16" height="16" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill='%2391a2c4' d='M16 13v-2H7V8l-5 4 5 4v-3zM20 3h-8v2h8v14h-8v2h8a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2z'/%3E%3C/svg%3E"></button>
    </div>
  </div>
    <form id="f"><input type="password" name="pw" placeholder="{{ lst_password }}" autocomplete="current-password">
    <button type="submit">Zaloguj</button></form>
    <p id="msg" style="font-size:13px;opacity:.7"></p>
    <div id="panel">
        <!-- G6.1 (V2): MAIN OPERATOR SCREEN — event list + its song queue +
           catalog search + a 3-panel prev/current/next slide preview.  Clicking
           a song (queue or search) PROPOSES it (pending, nothing starts yet);
           Enter = confirm/start the pending pick, Esc = cancel it (the G3
           „wybierz → {{ lst_confirm }}" flow, same endpoints /display keys use). -->
        <div id="dashboard-layout">
        <div id="dashboard-left">
        <div id="playlist" style="margin-top:12px">
        <div style="font-size:15px;font-weight:700;margin-bottom:8px">{{ lst_playlist }}</div>
        <div style="display:flex;gap:5px;align-items:center;flex-wrap:nowrap;white-space:nowrap;overflow-x:auto">
         <label style="font-size:13px;opacity:.8;flex:0 0 auto">
         <select id="eventsel" style="width:auto;margin:0"></select>
         </label>
         <input id="evtname" type="text" placeholder="{{ lst_name_ph }}"
          style="flex:1 1 120px;min-width:90px;margin:0">
         <div id="eventctl" style="display:flex;gap:4px;align-items:center;flex:0 0 auto">
          <input id="evtdt" type="text" placeholder="{{ lst_date_ph }}"
           style="width:112px;margin:0">
          <button id="evtcreate" type="button" title="{{ lst_create_playlist }}" aria-label="{{ lst_create_playlist }}"
           style="width:28px;height:28px;margin:0;padding:3px;display:inline-flex;align-items:center;justify-content:center"><img alt="Nowa" width="18" height="18" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill='%23000000' d='M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6z'/%3E%3C/svg%3E"></button>
          <button id="evtrename" type="button" title="{{ list_rename_playlist }}" aria-label="{{ list_rename_playlist }}"
           style="width:28px;height:28px;margin:0;padding:3px;display:inline-flex;align-items:center;justify-content:center"><img alt="{{ lst_rename }}" width="18" height="18" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill='%23000000' d='M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25zM20.71 7.04a1 1 0 0 0 0-1.41l-2.34-2.34a1 1 0 0 0-1.41 0l-1.83 1.83 3.75 3.75z'/%3E%3C/svg%3E"></button>
          <button id="evtdelete" type="button" title="{{ lst_delete_playlist }}" aria-label="{{ lst_delete_playlist }}"
           style="width:28px;height:28px;margin:0;padding:3px;display:inline-flex;align-items:center;justify-content:center"><img alt="{{ lst_remove }}" width="18" height="18" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill='%23000000' d='M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM8 9h8v10H8zm7.5-5-1-1h-5l-1 1H5v2h14V4z'/%3E%3C/svg%3E"></button>
         </div>
        </div>
        </div>
        <span id="loadqueue" hidden aria-hidden="true"></span>
        <div id="events" style="margin-top:12px">
        <div id="songlist-heading" style="font-size:15px;font-weight:700">{{ lst_song_list }} <span id="songlist-count" style="color:var(--muted);font-weight:500"></span><button id="btn-print" type="button" title="{{ lst_print_all }}" style="margin-left:10px;font-size:12px;font-weight:600;padding:2px 8px;background:var(--panel-2);color:var(--text);border:1px solid var(--line);border-radius:6px;cursor:pointer">{{ lst_print }}</button></div>
        <div id="songlist-head" class="sgrid shead"><span class="scell-move"></span><span class="scell-ord">Nr</span><span class="scell-title">{{ lst_title_label }}</span><span class="scell-slides">{{ lst_slides }}</span><span class="scell-act">{{ lst_actions }}</span></div>
        <div id="songlist"></div>
        </div>
        <div id="searchwrap" style="margin-top:14px;background:var(--panel-2);border:1px solid var(--line)!important;border-radius:10px;padding:14px!important;color:var(--muted)!important">
        <div id="searchhead" role="button" tabindex="0" aria-expanded="true" style="font-size:13px;font-weight:700;color:var(--text);margin-bottom:0;cursor:pointer"><span>{{ lst_catalog }}</span><span id="searchcaret" aria-hidden="true" style="float:right;opacity:.6">▾</span></div>
        <div id="searchbody" style="margin-top:8px">
        <div style="display:flex;gap:6px;align-items:center">
        <input id="q" type="search" placeholder="Szukaj piosenki w katalogu…"
         style="flex:1;margin:0" oninput="doSearch()">
        <button id="new-song-btn" type="button" title="{{ lst_add_song }}" aria-label={{ lst_add_song }}
         style="width:32px;height:32px;margin:0;padding:4px;display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;cursor:pointer"><img alt="+" width="20" height="20" src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill='%2322d3ee' d='M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6z'/%3E%3C/svg%3E"></button>
        </div>
        <div id="searchlist" style="margin-top:6px;font-size:14px;line-height:1.5"></div>
        </div>
        </div>
        </div>
        <!-- V3 info sidebar: song details preview (metadata + first-slide text).
             Filled by showInfo() when an operator clicks a queue row. -->
        <div id="dashboard-right">
        <!-- U7: placeholder (zaślepka) — always visible, click image to upload, auto-set default -->
        <div id="phwrap" style="margin-top:10px;background:var(--panel-2);border:1px solid var(--line)!important;border-radius:10px;padding:14px!important;color:var(--muted)!important">
          <div id="phhead" role="button" tabindex="0" aria-expanded="true" style="font-size:13px;font-weight:700;color:var(--text);margin-bottom:0;cursor:pointer"><span>{{ lst_zaślepka }}</span><span id="phcaret" aria-hidden="true" style="float:right;opacity:.6">▾</span></div>
          <div id="phbody" style="margin-top:8px">
          <div id="phimage" style="margin-top:0;text-align:center;cursor:pointer" title={{ lst_click_upload }}>
            <div id="phblack" role="button" tabindex="0" aria-label="{{ lst_back }}" style="width:180px;height:110px;background:#000;border:3px dashed #2563eb;border-radius:8px;display:flex;align-items:center;justify-content:center;color:#cbd5e1;font-size:12px;cursor:pointer">{{ lst_back }}</div>
            <img id="phimg" style="max-width:100%;border:3px solid transparent;border-radius:8px;display:none">
          </div>
          <input type="file" id="phfile" accept="image/*" style="display:none"></input>
          <div id="phlist" style="margin-top:6px;font-size:13px;line-height:1.5"></div>
          <div id="phmsg" style="font-size:12px;margin-top:6px;opacity:.8"></div>
          </div>
        </div>
        <!-- U12: Ustawienia tekstu — typografia /display.  Edytuje AKTYWNY
             profil (domyślny, jeśli brak); po zapisie /display odmalowuje
             ten sam profil (render_payload).  Zwiń: klik w nagłówek. -->
        <div id="txtset" style="margin-top:10px">
          <div id="txtsethead" role="button" tabindex="0" aria-expanded="true"><span class="tset-ic" aria-hidden="true">Aa</span><span>{{ lst_text_settings }}</span><span id="txtsetcaret" aria-hidden="true" style="float:right;opacity:.6">▾</span></div>
          <div id="txtsetbody">
            <div class="trow"><span class="tlabel">{{ lst_font }}</span><input type="text" id="ts_font" placeholder="np. Georgia, serif"><span></span></div>
            <div class="trow"><span class="tlabel">{{ lst_size }}</span><input type="range" id="ts_size" min="40" max="200" step="2" value="90"><span class="tval" id="ts_sizeval"></span></div>
            <div class="trow"><span class="tlabel">{{ lst_lh }}</span><input type="range" id="ts_lh" min="1" max="3" step="0.05" value="1.1"><span class="tval" id="ts_lhval"></span></div>
            <div class="trow"><span class="tlabel">{{ lst_width }}</span><input type="range" id="ts_width" min="10" max="100" step="1" value="100"><span class="tval" id="ts_widthval"></span></div>
            <div class="trow"><span class="tlabel">{{ lst_align }}</span><select id="ts_align"><option value="left">{{ lst_align_left }}</option><option value="center">{{ lst_align_center }}</option><option value="justify">{{ lst_align_justify }}</option><option value="right">{{ lst_align_right }}</option></select><span class="tval" id="ts_alignval"></span></div>
            <!-- U12b: per-element margin/padding (body / #stage / #slide).
                 Free CSS values (px / vh / vw / % / shorthand).  The stage
                 padding is the main lever for "rozlać napisy na pełną
                 szerokość" — lower it (e.g. 2vh 1vw) to let text spread wide. -->
            <div class="trow" style="margin-top:8px"><span class="tlabel" style="grid-column:1/-1;font-size:11px;text-transform:uppercase;letter-spacing:.06em;opacity:.7">{{ lst_padding }}</span><span></span><span></span></div>
            <div class="trow"><span class="tlabel" title="padding #slide — lewo / prawo (px)">{{ lst_pad_x }}</span><input type="range" id="ts_px" min="0" max="400" step="2" value="0"><span class="tval" id="ts_pxval"></span></div>
            <div class="trow"><span class="tlabel" title={{ lst_pad_y_tooltip }}>{{ lst_pad_y }}</span><input type="range" id="ts_py" min="0" max="400" step="2" value="0"><span class="tval" id="ts_pyval"></span></div>
            <div class="trow"><span class="tlabel" title={{ lst_pad_tooltip }}>Tekst · pad</span><input type="text" id="ts_lpad" value="0" spellcheck="false" style="font-family:var(--mono,monospace)"><span></span></div>
            <!-- U12c: colors + whitespace for #slide. `type=color` pickers are
                 the natural control here; whitespace is a checkbox that toggles
                 `white-space:pre-wrap` (checked = pre-wrap, like the baked CSS). -->
            <div class="trow" style="margin-top:8px"><span class="tlabel" style="grid-column:1/-1;font-size:11px;text-transform:uppercase;letter-spacing:.06em;opacity:.7">{{ lst_colors_wrap }}</span><span></span><span></span></div>
            <div class="trow trow-hex"><span class="tlabel" title={{ lst_font_color_tooltip }}>{{ lst_font_color }}</span><span style="position:relative;display:inline-block;width:44px;height:28px"><span id="ts_fcolsw" style="position:absolute;inset:0;background:#ffffff;border:1px solid var(--line);border-radius:6px;color-scheme:light;forced-color-adjust:none"></span><input type="color" id="ts_fcol" value="#ffffff" style="position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer;margin:0;padding:0;border:0"></span><input type="text" class="hexfield" id="ts_fcolhex" value="#ffffff" maxlength="7" spellcheck="false" autocomplete="off" aria-label={{ lst_font_color_hex }}></div>
            <div class="trow trow-hex"><span class="tlabel" title={{ lst_bg_color_tooltip }}>{{ lst_bg_color_label }}</span><span style="position:relative;display:inline-block;width:44px;height:28px"><span id="ts_bcolsw" style="position:absolute;inset:0;background:#000000;border:1px solid var(--line);border-radius:6px;color-scheme:light;forced-color-adjust:none"></span><input type="color" id="ts_bcol" value="#000000" style="position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer;margin:0;padding:0;border:0"></span><input type="text" class="hexfield" id="ts_bcolhex" value="#000000" maxlength="7" spellcheck="false" autocomplete="off" aria-label={{ lst_bg_color_hex }}></div>
            <div class="trow"><span class="tlabel" title={{ lst_wrap_tooltip }}>{{ lst_wrap_label }}</span><input type="checkbox" id="ts_ws" checked style="width:auto"><span></span></div>
            <div class="trow"><span class="tlabel" title={{ lst_fit_slide_tooltip }}>{{ lst_fit_slide_label }}</span><input type="checkbox" id="ts_shrink" style="width:auto"><span></span></div>
            <div id="txtset-msg"></div>
          </div>
        </div>
        <div id="songinfo" aria-label="{{ lst_song_info }}" style="font-size:11px;margin-top:10px;border-top:1px solid #1f2733;
             padding-top:6px;min-height:160px;max-height:320px;overflow:auto;color:#9fb3c8"><div style="font-size:15px;font-weight:700;color:var(--text);margin-bottom:8px">{{ lst_song_info }}</div></div>
        <!-- V4: ad-hoc własny tekst (swoje teksty) — zwijane okienko z polem
             textarea (puste na starcie, autosave → POST /api/state/custom-text).
             Włączony toggle w #status pokazuje ten tekst zamiast slajdu piosenki. -->
        <div id="custom" style="margin-top:10px">
          <div id="customhead" role="button" tabindex="0" aria-expanded="true"><span class="tset-ic" aria-hidden="true">✎</span><span>{{ lst_custom }}</span><span id="customcaret" aria-hidden="true" style="float:right;opacity:.6">▾</span></div>
          <div id="custombody">
            <div id="customhint">{{ lst_custom_hint }}</div>
            <textarea id="custom-text" rows="3" placeholder="{{ lst_custom_placeholder }}" spellcheck="false"></textarea>
            <div id="custommsg"></div>
          </div>
        </div>
        </div>
        </div>
        <!-- V3 propose modal: opened by the „Propozuj do odtwarzania" button.
         Lists the current event's songs; choosing one POSTs it to
         /api/state/pending (gated) so the operator can then ✓ confirm it. -->
        <div id="proposemodal" style="display:none;position:fixed;inset:0;z-index:1000;
         background:rgba(5,7,11,.78)">
         <div style="margin:6vh auto 0;max-width:520px;width:92%;max-height:78vh;
          display:flex;flex-direction:column;background:#0e1218;border:1px solid #2b3550;
          border-radius:10px;box-shadow:0 12px 40px rgba(0,0,0,.5)">
          <div style="display:flex;align-items:center;justify-content:space-between;
           padding:10px 14px;border-bottom:1px solid #1f2733">
           <div style="font-size:15px;color:#e6eef7">Propozuj do odtwarzania
             <span id="propose-evname" style="font-size:12px;opacity:.6"></span></div>
           <button id="propose-close" type="button" title="Zamknij"
            style="width:auto;height:auto;margin:0;padding:2px 8px;background:#1f2733;
            color:#cbd5e1;border:none;border-radius:6px;cursor:pointer">✕</button>
          </div>
          <div><input id="propose-search" type="search"
            placeholder="Filtruj piosenki…" style="width:calc(100% - 28px);margin:10px 14px 0">
          </div>
          <div id="propose-list" style="flex:1;overflow:auto;padding:6px 8px;
           font-size:13px;line-height:1.4"></div>
          <div id="propose-status" style="padding:8px 14px;border-top:1px solid #1f2733;
           text-align:center;opacity:.7;font-size:13px"></div>
         </div>
        </div>
        <div id="preview" style="margin-top:12px;display:flex;flex-direction:column;gap:8px">
          <div id="status" role="status" aria-live="polite"
            style="display:grid;grid-template-columns:1fr auto 1fr;align-items:center;padding:7px 14px;background:var(--panel-2);border:1px solid var(--line);border-radius:8px;font-size:13px">
            <span style="font-weight:700;letter-spacing:.03em;text-transform:uppercase;color:var(--muted);opacity:.8">{{ lst_preview }}</span>
            <span class="stmid" style="justify-self:center;font-weight:600;color:var(--text);text-align:center">—</span>
            <span style="justify-self:end;display:flex;gap:6px;align-items:center"><button id="bgtoggle" type="button" title="{{ lst_toggle_bg }}" aria-pressed="false"
              style="width:auto;height:auto;padding:5px 12px;background:#10141c;color:#cbd5e1;border:1px solid #3a4658;border-radius:6px;cursor:pointer;font-size:13px;font-weight:600" onclick="toggleBackground()">{{ lst_bg }}</button><button id="qrtoggle" type="button" title="{{ lst_toggle_qr }}" aria-pressed="false"
              style="width:auto;height:auto;padding:5px 12px;background:#10141c;color:#cbd5e1;border:1px solid #3a4658;border-radius:6px;cursor:pointer;font-size:13px;font-weight:600">▦ QR</button><button id="covertoggle" type="button" title="{{ lst_toggle_cover }}" aria-pressed="false"
              style="width:auto;height:auto;padding:5px 12px;background:#10141c;color:#cbd5e1;border:1px solid #3a4658;border-radius:6px;cursor:pointer;font-size:13px;font-weight:600">{{ lst_zaślepka_small }}</button><button id="customtoggle" type="button" title="{{ lst_toggle_custom }}" aria-pressed="false"
              style="width:auto;height:auto;padding:5px 12px;background:#10141c;color:#cbd5e1;border:1px solid #3a4658;border-radius:6px;cursor:pointer;font-size:13px;font-weight:600" onclick="toggleCustomText()">{{ lst_custom_off }}</button></span>
          </div>
          <div style="display:flex;gap:8px;align-items:stretch">
          <div class="pv pvprev"><div class="pvcap">{{ lst_prev }}</div><div class="pvtext"></div><div class="pvmeta"></div></div>
          <div class="pv pvcur"><div class="pvcap">{{ lst_current }}</div><div class="pvtext"></div><div class="pvmeta"></div></div>
          <div class="pv pvnext"><div class="pvcap">{{ lst_next }}</div><div class="pvtext"></div><div class="pvmeta"></div></div>
          </div>
        </div>
        </details>
      <div id="hint">
        <span class="hitem"><span class="hicon">⌨️</span>{{ lst_shortcuts }}</span>
        <span class="hitem"><kbd>←</kbd>{{ lst_short_prev }}</span>
        <span class="hitem"><kbd>→</kbd> {{ lst_short_next }}</span>
        <span class="hitem"><span class="hicon">◼</span> <kbd>B</kbd>/<kbd>Spacja</kbd> {{ lst_short_cover }}</span>
        <span class="hitem"><kbd>Home</kbd>{{ lst_short_first }}</span>
        <span class="hitem"><kbd>End</kbd>{{ lst_short_last }}</span>
        <span class="hitem"><kbd>Enter</kbd> {{ lst_confirm }}</span>
        <span class="hitem"><kbd>Esc</kbd>{{ lst_short_cancel }}</span>
      </div>
      </div>
      </div>
<script>
const $=id=>document.getElementById(id);
document.getElementById('f').onsubmit=async e=>{e.preventDefault();
  const pw=new FormData(e.target).get('pw');
  const r=await fetch('/api/auth/login',{method:'POST',credentials:'same-origin',headers:{'content-type':'application/json'},
    body:JSON.stringify({password:pw})});
  document.getElementById('msg').textContent=r.ok?'OK':'{{ lst_msg_wrong_password }}';
  if(r.ok)$('panel').style.display='block';};

// --- G4.2 / G6.3 §8/§10 keyboard shortcuts on the operator panel ----------
// Mirror of /display's KEYMAP; every action is a CONTROL-gated REST POST, so a
// key press mutates shared presentation state ONLY after a successful login.
// (Up/Down = list navigation is a G6 concern — not wired here.)
const KEYMAP = {
       ArrowLeft: "prev",
       ArrowRight: "next",
       Home: "first",
       End: "last",
       b: "cover", B: "cover",
        " ": "cover",
       q: "qr", Q: "qr",
       t: "background", T: "background",
       Enter: "confirm",
       Escape: "cancel",
       };
const ACTION_URL = {
      prev: "/api/state/prev", next: "/api/state/next",
      first: "/api/state/first", last: "/api/state/last",
      cover: "/api/state/cover",
      qr: "/api/state/qr",
      bg: "/api/state/background",
      custom: "/api/state/custom",
      confirm: "/api/state/confirm", cancel: "/api/state/cancel",
       };

// Keyboard keys AND #nav buttons share one handler; gated endpoints silently
// 401 until login, so an unauthenticated guest's keys do nothing harmful.
async function doAction(act) {
      const url = ACTION_URL[act];
    if (!url) return;
    try {
      const r = await fetch(url, {method:"POST", credentials:"same-origin", keepalive:true});
      if (!r.ok && r.status === 401) {
        const msg = document.getElementById('msg');
        if (msg) {
          msg.textContent = "{{ lst_session_expired }}";
          msg.style.display = 'block';
        }
      }
    } catch (_) {}
}

window.addEventListener("keydown", e => {
  if (e.ctrlKey) {
    if (e.key === "ArrowLeft")  { e.preventDefault(); doAction("first"); return; }
    if (e.key === "ArrowRight") { e.preventDefault(); doAction("last");  return; }
   }
  // V4 focus-guard: while typing in a text field (search / check-id) the
  // single-key map must NOT fire actions.  Ctrl+←/→ above is deliberate.
  const ae = document.activeElement;
  if (ae && /INPUT|TEXTAREA|SELECT/.test(ae.tagName)) return;
  const a = KEYMAP[e.key];
  if (a) { e.preventDefault(); doAction(a); if (a === "cover") loadPhList(true); }
        });

// Buttons reuse doAction so mouse + keyboard behave identically.
(function(){
  for (const b of document.querySelectorAll("#nav button"))
    b.addEventListener("click", () => doAction(b.getAttribute("data-act")));
      })();

// U14 — "Wydruk": open all queued songs' texts in a print-friendly window.
async function printSongTexts(){
  const eid = ($('eventsel') && $('eventsel').value) || '';
  if (!eid) { alert("{{ lst_select_playlist_first }}"); return; }
  let rows;
  try {
    const r = await fetch('/api/events/' + encodeURIComponent(eid) + '/songs',
      {credentials: 'same-origin'});
    if (!r.ok) { alert("{{ lst_error_load_songs }}"); return; }
    rows = await r.json();
  } catch (e) { alert("{{ lst_error_load_list }}"); return; }
  if (!rows.length) { alert('{{ lst_empty }}'); return; }
  // Load full text of every song in parallel.
  const fulls = await Promise.all(rows.map((row) =>
    fetch('/api/songs/' + row.song_id + '/full', {credentials: 'same-origin'})
      .then((r) => r.ok ? r.json() : null)
      .catch(() => null)));
  const esc = (s) => (s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  let body = '';
  fulls.forEach((f, i) => {
    if (!f) return;
    let meta = [f.author, f.lyricist].filter(Boolean).join(' · ');
    body += '<section class="song">';
    body += '<div class="num">' + (i+1) + '</div><h2>' + esc(f.title) + '</h2>';
    if (meta) body += '<div class="meta">' + esc(meta) + '</div>';
    (f.slides || []).forEach((sl) => {
      const t = (sl.text || '').replace(/\\s+$/,'');
      if (!t) return;
      body += '<pre>' + esc(t) + '</pre>';
    });
    body += '</section>';
  });
  const w = window.open('', '_blank', 'width=860,height=1000');
  if (!w) { alert("{{ lst_popup_blocked }}"); return; }
  w.document.open(); w.document.write(
    '<!doctype html><html lang="{{ lang }}"><head><meta charset="utf-8"><title>Texty piosenek</title><style>' +
    'body{font-family:Georgia,serif;color:#111;background:#fff;margin:0;padding:24px 32px;max-width:760px}' +
    'h1{font-size:24px;margin:0 0 4px}' +
    '.sub{color:#555;font-size:13px;margin:0 0 20px}' +
    '.song{margin:0 0 22px;page-break-inside:avoid}' +
    '.song .num{font-size:12px;color:#888}' +
    '.song h2{font-size:19px;margin:2px 0 4px}' +
    '.song .meta{font-size:13px;color:#555;margin:0 0 8px}' +
    '.song pre{white-space:pre-wrap;font-family:Georgia,serif;font-size:15px;line-height:1.5;margin:0 0 10px}' +
    '@media print{.noprint{display:none}} .noprint{margin:0 0 16px}' +
    '</style></head><body>' +
    '<div class="noprint"><button onclick="window.print()" style="padding:8px 16px;font-size:14px">🖨️ Drukuj</button></div>' +
    '<h1>Texty piosenek</h1><div class="sub">' + fulls.filter(Boolean).length + '{{ lst_songs_unit }}' +
    body +
    '</body></html>');
  w.document.close();
}
(function(){ const b = $('btn-print'); if (b) b.addEventListener('click', printSongTexts); })();

// Live status mirrors the projector via the same /ws/display source of truth.
function paintStatus(p){
  const t=(p&&p.song_title)?p.song_title:'';
  const n=(p&&p.slide_count)?((p.slide_index+1)+'/'+p.slide_count):'';
  const mid=document.querySelector('.stmid');
  if(mid){
    if(p&&p.song_title){
      mid.innerHTML='<span style="display:inline-block;width:8px;height:8px;background:#2dd4bf;border-radius:50%;margin-right:8px;vertical-align:middle"></span>'+t+(n?('    ·    '+n):'')+(p&&p.pending?('    ·  czeka: '+(p.pending.song_title||'')):'');
    }else{
      mid.textContent='—';
    }
  }
  // "Na ekranie" badge: re-render the queue when the live song changes so the
  // currently-displayed row is highlighted.
  if (p && p.song_id !== liveSongId) { liveSongId = p.song_id; loadQueue(); }
  // Cover chip in #nav: green when the zaślepka (black screen) is active.
  _chipSet('chip-cover', !!(p && p.cover_enabled));
  // Same live status drives the #status toggle button colour/label.
  _coverToggleSet(!!(p && p.cover_enabled));
  _qrToggleSet(!!(p && p.qr_enabled));
  _bgtoggleSet(!!(p && p.background_enabled));
  _customToggleSet(!!(p && p.custom_text_on));
}
const ws = new WebSocket((location.protocol==='https'?'wss':'ws')+'://'+location.host+'/ws/display?src=control');
ws.onmessage=e=>{try{const p=JSON.parse(e.data).payload;currentSnap=p;paintStatus(p);paintPreview(p);loadPhList(true);}catch(_){}};
fetch('/api/state').then(r=>r.json()).then(p=>{currentSnap=p;paintStatus(p);paintPreview(p);loadPhList(true);}).catch(_=>{});

// Live connection status chips in #nav: projector (green when ≥1 = system is
// ready), remote reader (green when ≥1), control (green when exactly 1, amber
// warning when >1 — extra operator tabs), plus a cover/zaślepka chip driven by
// paintStatus() from the live snapshot.
function _chipSet(id, on, n) {
  const c = document.getElementById(id);
  if (!c) return;
  c.classList.toggle('ok', !!on);
  c.classList.toggle('warn', false);
  if (n !== undefined) { const num = c.querySelector('.num'); if (num) num.textContent = String(n); }
}
function _chipWarn(id) {
  const c = document.getElementById(id);
  if (!c) return;
  c.classList.remove('ok');
  c.classList.add('warn');
}
// Cover/zaślepka toggle in #status: green when the black screen is up,
// grey/off when it isn't.  Driven from paintStatus() on every live snapshot.
function _coverToggleSet(on) {
  const b = document.getElementById('covertoggle');
  if (!b) return;
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.style.background = on ? '#143326' : '#10141c';
  b.style.color = on ? '#22c55e' : '#cbd5e1';
  b.style.borderColor = on ? '#22c55e' : '#3a4658';
  b.style.boxShadow = on ? '0 0 10px rgba(34,197,94,.4)' : 'none';
  b.textContent = on ? '{{ lst_zaślepka_small }} {{ lst_toggle_on }}' : '{{ lst_zaślepka_small }}';
}
function _qrToggleSet(on) {
  const b = document.getElementById('qrtoggle');
  if (!b) return;
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.style.background = on ? '#143326' : '#10141c';
  b.style.color = on ? '#22c55e' : '#cbd5e1';
  b.style.borderColor = on ? '#22c55e' : '#3a4658';
  b.style.boxShadow = on ? '0 0 10px rgba(34,197,94,.4)' : 'none';
  b.textContent = on ? '▦ QR {{ lst_toggle_on }}' : '▦ QR';
}
function _bgtoggleSet(on) {
  const b = document.getElementById('bgtoggle');
  if (!b) return;
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.style.background = on ? '#143326' : '#10141c';
  b.style.color = on ? '#22c55e' : '#cbd5e1';
  b.style.borderColor = on ? '#22c55e' : '#3a4658';
  b.style.boxShadow = on ? '0 0 10px rgba(34,197,94,.4)' : 'none';
  b.textContent = on ? '{{ lst_bg }} {{ lst_toggle_on }}' : '{{ lst_bg }}';
}

// Przełącznik tła: wywołaj /api/state/background (ten sam endpoint co skrót 't').
function toggleBackground() {
  doAction("bg");
}
// V4: własny tekst (ad-hoc).  Toggle w #status — zielony gdy tekst jest
// aktywny (wystawiany zamiast slajdu), szary gdy wyłączony.
// Wymagane zachowanie z briefu: jeśli pole #custom jest PUSTE, toggle NIE
// przełącza warstwy — zamiast tego rozwija panel, przewija do pola i focus
// (odwrotna logika niż #txtset, który domyślnie zdomkowany).
function toggleCustomText() {
  const ta = document.getElementById('custom-text');
  const wrap = document.getElementById('custom');
  if (ta && !ta.value.trim() && wrap) {
    if (wrap.classList.contains('collapsed')) {
      wrap.classList.remove('collapsed');
      if (localStorage) localStorage.setItem('custom_open', '1');
    }
    wrap.scrollIntoView({behavior: 'smooth', block: 'center'});
    ta.focus();
    if (ta.select) ta.select();
    return;
  }
  doAction("custom");
}

function _customToggleSet(on) {
  const b = document.getElementById('customtoggle');
  if (!b) return;
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
  b.style.background = on ? '#143326' : '#10141c';
  b.style.color = on ? '#22c55e' : '#cbd5e1';
  b.style.borderColor = on ? '#22c55e' : '#3a4658';
  b.style.boxShadow = on ? '0 0 10px rgba(34,197,94,.4)' : 'none';
  b.textContent = on ? '{{ lst_custom_on }}' : '{{ lst_custom_off }}';
}

function loadStats(){
  fetch('/api/stats').then(r=>r.ok?r.json():null).then(s=>{
    if(!s) return;
    _chipSet('chip-display', (s.display||0) >= 1, s.display||0);
    _chipSet('chip-reader', (s.reader||0) >= 1, s.reader||0);
    const ctl = s.control||0;
    if (ctl > 1) { _chipWarn('chip-control'); const c=document.getElementById('chip-control'); if (c){const n=c.querySelector('.num'); if(n) n.textContent=String(ctl);} }
    else _chipSet('chip-control', ctl >= 1, ctl);
  }).catch(_=>{});
}
loadStats();
setInterval(loadStats, 5000);

// G5.1 (V2, §6/§9): warn when a slide exceeds the configured threshold.
async function checkSong(){
  const sid=($('checkid')||{}).value;
  const out=$('checkmsg');
  if(!sid){ out.textContent='Podaj ID piosenki.'; return; }
  try{
    const r=await fetch('/api/songs/'+encodeURIComponent(sid)+'/check',
      {credentials:'same-origin'});
    if(!r.ok){ out.textContent='{{ lst_check_bad_id }}'+r.status+').'; return; }
    const d=await r.json();
    if(d.ok) out.textContent='{{ lst_ok_no_slides_exceed }}'+d.threshold+'{{ lst_chars_paren }}'+d.count+'{{ lst_slides_paren }}';
    else {
      const bad=d.too_long.map(e=>'#'+e.slide_id+' ('+e.length+' zn.)').join(', ');
      out.textContent='⚠ '+d.too_long_count+'{{ lst_too_long }}'+d.threshold+'{{ lst_chars_colon }}'+bad;
    }
  }catch(_){ out.textContent="{{ lst_error_fetch }}"; }
}
(function(){
  const btn=document.getElementById('checkbtn');
  if(btn) btn.addEventListener('click', checkSong);
})();

// Print preview is tied to the selected playlist and never changes projection.
function printPreview(){
 // Print is anchored to the selected playlist. The optional song scope uses
 // the selected queue song when available, otherwise the explicit song id.
 var sel=$('eventsel');
 var eid=(sel&&sel.value)?sel.value:'';
 const out=$('printmsg');
 if(!eid){ out.textContent="{{ lst_select_playlist }}"; return; }
 const scope=($('printscope')||{}).value||'all';
 const sid=(window._selectedSongId || (($('printid')||{}).value||''));
 if(scope==='song' && !sid){ out.textContent="{{ lst_select_song_or_id }}"; return; }
 out.textContent="{{ lst_loading }}";
 let url='/api/events/'+encodeURIComponent(eid)+'/print?format=html';
 if(scope==='song') url += '&song_id='+encodeURIComponent(sid);
 window.open(url, '_blank');
 out.textContent="{{ lst_print_preview_opened }}";
}
(function(){
  const btn=document.getElementById('printbtn');
  if(btn) btn.addEventListener('click', printPreview);
})();

// U7: placeholder (zaślepka) management on /control/list
let currentSnap = null;
function showPhBlack(coverOn) {
  const phblack = $('phblack');
  if (!phblack) return;
  phblack.style.display = 'flex';
  phblack.style.border = coverOn ? '3px solid #22c55e' : '3px dashed #2563eb';
}
async function loadPhList(silent = false) {
  const out = $('phlist'); if(!out) return;
  if (!silent) out.innerHTML = '{{ lst_msg_loading }}';
  try {
    const phimg = $('phimg');
    const phblack = $('phblack');
    const phimage = $('phimage');
    // Keep the already displayed image visible while refreshing the list.
    const active = currentSnap && currentSnap.placeholder;
    const coverOn = !!(currentSnap && currentSnap.cover_enabled);
    if (!active && phimage && phimg) {
      phimg.style.display = 'none';
      phimg.style.border = '3px solid transparent';
      showPhBlack(coverOn);
    }
    // Show the selected placeholder. The green frame means the cover is
    // currently active (Space); an uploaded but inactive image has a
    // blue dashed frame.
    if (active && active.id) {
      phimg.src = '/api/placeholders/thumb/' + active.id;
      phimg.style.display = 'inline-block';
      phimg.style.border = coverOn ? '3px solid #22c55e' : '3px dashed #2563eb';
      if (phblack) phblack.style.display = 'none';
    } else {
      showPhBlack(coverOn);
    }
    // Load placeholder list (requires auth; 401 = not logged in)
    const r = await fetch('/api/placeholders', {credentials:'same-origin'});
    if (!r.ok) {
      // Not logged in — just show the black rect or nothing
      showPhBlack(coverOn);
      return;
    }
    const imgs = await r.json();
    out.innerHTML = '';
    if (!imgs || imgs.length === 0) {
      // Show black rectangle when no placeholder image is uploaded
      if (phblack) phblack.style.display = 'block';
      out.innerHTML = '{{ lst_no_cover }}';
     } else {
      for (const img of imgs) {
        const row = document.createElement('div');
        const label = document.createElement('span');
        label.textContent = (img.name || '').slice(0, 26);
        // Background icon (new) — toggle image as background for text.
        // Placed FIRST (leftmost) so it sits before the image title.
        const setBgBtn = document.createElement('button');
        setBgBtn.textContent = '🖼';  // 🖼 (computer/screen)
        // Active background image from the snapshot (id match), or null.
        const bgId = (currentSnap?.background_image?.id ?? null);
        const isBg = (img.id == bgId);
        setBgBtn.title = isBg ? '{{ lst_bg_remove }}' : '{{ lst_bg_set }}';
        // Active background = orange + glow; inactive = darker (still clickable to toggle).
        setBgBtn.style = 'width:auto;height:auto;margin:0 2px;padding:2px 5px;font-size:14px;'
          + 'border-radius:3px;cursor:pointer;'
          + (isBg
             ? 'background:#3a1d00;color:#fb923c;border:1px solid #fb923c;box-shadow:0 0 10px rgba(251,146,60,.5);'
             : 'background:#14181f;color:#6b7686;border:1px solid #262e3a;');
        setBgBtn.addEventListener('click', async () => {
          $('phmsg').textContent = isBg ? '{{ lst_removing_bg }}' : '{{ lst_setting_bg }}';
          const newId = isBg ? null : img.id;
          const resp = await fetch('/api/placeholders/background', {
            method: 'PUT', credentials: 'same-origin',
            headers: {'content-type':'application/json'},
            body: JSON.stringify({image_id: newId}),
          });
          if (resp.ok) {
            $('phmsg').textContent = isBg ? '{{ lst_bg_removed }}' : '{{ lst_bg_set_done }}' + img.name;
            const s = await fetch('/api/state').then(r=>r.json());
            currentSnap = s;
            loadPhList(true);
          } else {
            let detail = 'HTTP ' + resp.status;
            try { const j = await resp.json(); if (j && j.detail) detail = j.detail; } catch(_) {}
            $('phmsg').textContent = '{{ lst_error_background }} ' + detail;
          }
        });
        row.appendChild(setBgBtn);
        // U12: set THIS image as the active placeholder for the current list.
        // The snapshot's `placeholder.id` is the resolved active image, so we
        // can mark the row that is currently active and update the thumbnail
        // immediately after switching.
        const setPhBtn = document.createElement('button');
        setPhBtn.textContent = '✓';  // ✓
        const isActive = !!(currentSnap?.placeholder?.id === img.id);
        setPhBtn.title = isActive ? '{{ lst_uninstall_cover }}' : '{{ lst_install_cover }}';
        // Active cover = green + glow; inactive = darker (still clickable to toggle).
        setPhBtn.style = 'width:auto;height:auto;margin:0 2px;padding:2px 5px;font-size:14px;'
          + 'border-radius:3px;cursor:pointer;'
          + (isActive
             ? 'background:#143326;color:#22c55e;border:1px solid #22c55e;box-shadow:0 0 10px rgba(34,197,94,.5);'
             : 'background:#14181f;color:#6b7686;border:1px solid #262e3a;');
        setPhBtn.addEventListener('click', async () => {
          const sel = $('eventsel');
          const eid = sel && sel.value ? sel.value
                    : (currentSnap && currentSnap.event_id) || '';
          if (!eid) { $('phmsg').textContent = "{{ lst_select_playlist }}"; return; }
          // Toggle: click the active cover to clear it, an inactive one to set.
          const newId = isActive ? null : img.id;
          $('phmsg').textContent = isActive ? '{{ lst_removing_cover }}' : '{{ lst_setting_cover }}';
          const resp = await fetch('/api/events/' + encodeURIComponent(eid) + '/placeholder', {
            method:'PUT', credentials:'same-origin',
            headers:{'content-type':'application/json'},
            body:JSON.stringify({image_id: newId}),
          });
          if (!resp.ok) { $('phmsg').textContent = '{{ lst_error }} ' + resp.status; return; }
          $('phmsg').textContent = isActive ? '{{ lst_cover_disabled }}' : '{{ lst_set_done }}' + img.name;
          const s = await fetch('/api/state').then(r=>r.json());
          currentSnap = s;
          loadPhList(true);
        });
        row.appendChild(setPhBtn);
        row.appendChild(label);

        // Delete icon (U9) — refuses to delete the global default.
        const delBtn = document.createElement('button');
        delBtn.textContent = '🗑';  // 🗑
        delBtn.title = "{{ lst_remove }}";
        delBtn.style = 'width:auto;height:auto;margin:0 2px;padding:2px 5px;font-size:14px;'
          + 'background:#411;color:#faa;border:1px solid #622;border-radius:3px;'
          + 'cursor:pointer';
        delBtn.addEventListener('click', async () => {
          $('phmsg').textContent = 'Usuwanie…';
          try {
            if (img.is_default) {
              const cR = await fetch('/api/placeholders/default', {
                method: 'PUT', credentials: 'same-origin',
                headers: {'content-type': 'application/json'},
                body: JSON.stringify({image_id: null})
              });
              if (!cR.ok) {
                $('phmsg').textContent = '{{ lst_cannot_unlink_default }} ' + cR.status;
                return;
              }
            }
            const r = await fetch('/api/placeholders/' + encodeURIComponent(img.id),
              {method: 'DELETE', credentials: 'same-origin'});
            if (r.ok) {
              $('phmsg').textContent = '{{ lst_deleted }} ' + img.name;
              loadPhList();
            } else {
              let detail = 'HTTP ' + r.status;
              try { const j = await r.json(); if (j && j.detail) detail = j.detail; } catch(_) {}
              $('phmsg').textContent = '{{ lst_error_delete }} ' + detail;
            }
          } catch (_) {
            $('phmsg').textContent = "{{ lst_error_network_connect }}";
          }
        });
        row.appendChild(delBtn);

        if (isActive) {
          label.style.color = '#22c55e';
          label.style.fontWeight = '600';
        }
        out.appendChild(row);
       }
     }
   } catch (_) {
    showPhBlack(!!(currentSnap && currentSnap.cover_enabled));
  }
}
async function uploadPlaceholder() {
  const fileInput = $('phfile');
  if(!fileInput || !fileInput.files || fileInput.files.length === 0) {
     $('phmsg').textContent = 'Wybierz plik.';
    return;
   }
  const fd = new FormData();
  fd.append('file', fileInput.files[0]);
  fd.append('name', fileInput.files[0].name);
  try {
    const r = await fetch('/api/placeholders', {method:'POST',
      body: fd, credentials:'same-origin'});
    if(r.ok) {
      const out = await r.json();
      const image = $('phimg');
      const black = $('phblack');
      if (image && out.id) {
        currentSnap = currentSnap || {};
        currentSnap.placeholder = out;
        image.src = '/api/placeholders/thumb/' + encodeURIComponent(out.id);
        image.style.display = 'inline-block';
        image.style.border = (currentSnap && currentSnap.cover_enabled) ? '3px solid #22c55e' : '3px dashed #2563eb';
        if (black) black.style.display = 'none';
      }
      currentSnap = currentSnap || {};
      currentSnap.placeholder = out;
      $('phlist').textContent = '';
      $('phmsg').textContent = 'Wgrano: ' + out.name;
      } else {
        let detail = 'HTTP ' + r.status;
        try { const j = await r.json(); if(j && j.detail) detail = j.detail; } catch(_){}
        $('phmsg').textContent = '{{ lst_error_upload }} ' + detail;
      }
    } catch (_) { $('phmsg').textContent = "{{ lst_error_network_connect }}"; }
}
(function(){
  document.addEventListener('DOMContentLoaded', () => {
    const up = document.getElementById('phupload');
    const sd = document.getElementById('phsetdefault');
    if(up) up.addEventListener('click', uploadPlaceholder);
    if(sd) sd.addEventListener('click', async () => {
      const imgs = await (await fetch('/api/placeholders',{credentials:'same-origin'})).json();
      if(!imgs || !imgs.length) return;
      await fetch('/api/placeholders/default',{method:'PUT',credentials:'same-origin',
        headers:{'content-type':'application/json'},body:JSON.stringify({image_id:imgs[0].id})});
      $('phmsg').textContent = 'Ustawiono.'; loadPhList();
     });
    // Click on #phimage opens file picker; after upload, auto-set as default
    const phimage = document.getElementById('phimage');
    if (phimage) {
      phimage.addEventListener('click', () => {
        const fileInput = document.getElementById('phfile');
        if (fileInput) fileInput.click();
      });
    }
    const phfile = document.getElementById('phfile');
    if (phfile) {
      phfile.addEventListener('change', async () => {
        const file = phfile.files && phfile.files[0];
        if (!file) return;
        const image = document.getElementById('phimg');
        const black = document.getElementById('phblack');
        // Show the selected local file immediately, before the database upload finishes.
        if (image) {
          if (image.dataset.previewUrl) URL.revokeObjectURL(image.dataset.previewUrl);
          image.dataset.previewUrl = URL.createObjectURL(file);
          image.src = image.dataset.previewUrl;
          image.style.display = 'inline-block';
          image.style.border = (currentSnap && currentSnap.cover_enabled) ? '3px solid #22c55e' : '3px dashed #2563eb';
          if (black) black.style.display = 'none';
        }
        const fd = new FormData();
        fd.append('file', file);
        fd.append('name', file.name);
        try {
          const r = await fetch('/api/placeholders', {method:'POST', body: fd, credentials:'same-origin'});
          if (r.ok) {
            const out = await r.json();
            if (image && out.id) {
              image.dataset.placeholderId = String(out.id);
              if (image.dataset.previewUrl) {
                URL.revokeObjectURL(image.dataset.previewUrl);
                delete image.dataset.previewUrl;
              }
              image.src = '/api/placeholders/thumb/' + encodeURIComponent(out.id);
              image.style.display = 'inline-block';
              image.style.border = (currentSnap && currentSnap.cover_enabled) ? '3px solid #22c55e' : '3px dashed #2563eb';
              if (black) black.style.display = 'none';
            }
            $('phlist').textContent = '';
            $('phmsg').textContent = 'Wgrano: ' + (out.name || file.name);
          } else {
            let detail = 'HTTP ' + r.status;
            try { const j = await r.json(); if(j && j.detail) detail = j.detail; } catch(_) {}
            $('phmsg').textContent = '{{ lst_error_upload }} ' + detail;
          }
        } catch (_) { $('phmsg').textContent = "{{ lst_error_network_connect }}"; }
        phfile.value = '';
      });
    }
    // #phhead toggles the Zaślepka panel; collapsed by default on small screens
    const phhead = document.getElementById('phhead');
    const phwrapEl = document.getElementById('phwrap');
    const isSmall = () => window.matchMedia('(max-width:899px)').matches;
    if (phhead && phwrapEl) {
      if (isSmall() && localStorage.getItem('ph_open') !== '1') phwrapEl.classList.add('collapsed');
      const reflect = () => phhead.setAttribute('aria-expanded', String(!phwrapEl.classList.contains('collapsed')));
      reflect();
      const toggle = () => {
        phwrapEl.classList.toggle('collapsed');
        localStorage.setItem('ph_open', phwrapEl.classList.contains('collapsed') ? '0' : '1');
        reflect();
      };
      phhead.addEventListener('click', (ev) => { ev.stopPropagation(); toggle(); });
      phhead.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); ev.stopPropagation(); toggle(); }
      });
    }
    // #searchhead toggles the Katalog piosenek panel; collapsed by default on small screens
    const searchhead = document.getElementById('searchhead');
    const searchwrapEl = document.getElementById('searchwrap');
    if (searchhead && searchwrapEl) {
      if (isSmall() && localStorage.getItem('search_open') !== '1') searchwrapEl.classList.add('collapsed');
      const sreflect = () => searchhead.setAttribute('aria-expanded', String(!searchwrapEl.classList.contains('collapsed')));
      sreflect();
      const stoggle = () => {
        searchwrapEl.classList.toggle('collapsed');
        localStorage.setItem('search_open', searchwrapEl.classList.contains('collapsed') ? '0' : '1');
        sreflect();
      };
      searchhead.addEventListener('click', (ev) => { ev.stopPropagation(); stoggle(); });
      searchhead.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); ev.stopPropagation(); stoggle(); }
      });
    }
    loadPhList();
   // --- U12: Ustawienia tekstu — typografia /display (edytuje AKTYWNY profil). ---
   (function(){
     const ts = { font: document.getElementById('ts_font'), size: document.getElementById('ts_size'),
       lh: document.getElementById('ts_lh'), width: document.getElementById('ts_width'),
       align: document.getElementById('ts_align'),
       px: document.getElementById('ts_px'), py: document.getElementById('ts_py'),
       lpad: document.getElementById('ts_lpad'),
       // U12c: colors + whitespace.
       fcol: document.getElementById('ts_fcol'), bcol: document.getElementById('ts_bcol'),
       ws: document.getElementById('ts_ws'),
       // U17: auto-shrink (fit-to-viewport) + line threshold.
       shrink: document.getElementById('ts_shrink') };
       const vals = { size: document.getElementById('ts_sizeval'),
       lh: document.getElementById('ts_lhval'), width: document.getElementById('ts_widthval'),
       align: document.getElementById('ts_alignval'),
       px: document.getElementById('ts_pxval'), py: document.getElementById('ts_pyval') };
     // U23: manual color swatches — paint the true value ourselves so the phone's
     // forced-dark theme can't invert them (transparent native picker sits on top).
     const fsw = document.getElementById('ts_fcolsw'), bsw = document.getElementById('ts_bcolsw');
    const fhex = document.getElementById('ts_fcolhex'), bhex = document.getElementById('ts_bcolhex');
     const wrap = document.getElementById('txtset');
     const head = document.getElementById('txtsethead');
     const msg = document.getElementById('txtset-msg');
     if (!head || !wrap) return;
     // Domyślnie zwinięte po starcie; zwinięcie/rozwińcie zapamiętywane (txtset_open=1).
     if (localStorage.getItem('txtset_open') !== '1') wrap.classList.add('collapsed');
     const reflect = () => head.setAttribute('aria-expanded', String(!wrap.classList.contains('collapsed')));
     reflect();
     const toggle = () => { wrap.classList.toggle('collapsed');
       localStorage.setItem('txtset_open', wrap.classList.contains('collapsed') ? '0' : '1'); reflect(); };
     head.addEventListener('click', e => { e.stopPropagation(); toggle(); });
     head.addEventListener('keydown', e => { if (e.key==='Enter'||e.key===' '){ e.preventDefault(); e.stopPropagation(); toggle(); } });
     const fmt = {
       size: v => Math.round(v)+' px',
       lh: v => (Math.round(v*100)/100)+'×',
       width: v => v+'%',
       px: v => Math.round(v)+' px',
       py: v => Math.round(v)+' px',
       align: v => ({left:'{{ lst_align_left_short }}',center:'{{ lst_align_center_short }}',justify:'{{ lst_align_justify_short }}',right:'{{ lst_align_right_short }}'}[v]||v),
       };
     function paintVals(){
       if (vals.size) vals.size.textContent = fmt.size(ts.size.value);
       if (vals.lh) vals.lh.textContent = fmt.lh(ts.lh.value);
       if (vals.width) vals.width.textContent = fmt.width(ts.width.value);
       if (vals.px) vals.px.textContent = fmt.px(ts.px.value);
       if (vals.py) vals.py.textContent = fmt.py(ts.py.value);
       if (vals.align) vals.align.textContent = fmt.align(ts.align.value);
       // U23: mirror the true picker value into our own swatches (forced-dark immune).
       if (fsw && ts.fcol) fsw.style.background = ts.fcol.value;
       if (bsw && ts.bcol) bsw.style.background = ts.bcol.value;
       // U25: mirror into the editable hex fields (kept in sync both directions).
       if (fhex && ts.fcol) fhex.value = (ts.fcol.value||'').toUpperCase();
       if (bhex && ts.bcol) bhex.value = (ts.bcol.value||'').toUpperCase();
       }
     async function loadActiveProfile(){
       try {
         const r = await fetch('/api/state', {credentials:'same-origin'});
         if (!r.ok) return;
         const st = await r.json();
         const p = st && st.profile;
         if (!p) return;
         if (ts.font) ts.font.value = p.font || '';
         if (ts.size) ts.size.value = (p.font_size!=null)?p.font_size:90;
         if (ts.lh) ts.lh.value = (p.line_height!=null)?p.line_height:1.1;
         if (ts.width) {
           let w = 100;
           try { w = parseInt(String(p.width).replace('%',''),10); } catch(_){}
           if (isNaN(w)) w = 100;
           ts.width.value = Math.max(10, Math.min(100, w));
         }
         if (ts.align) ts.align.value = p.alignment || 'center';
         // U12b: per-element padding (sliders).
         if (ts.px) ts.px.value = (p.slide_padding_x!=null)?p.slide_padding_x:ts.px.value;
         if (ts.py) ts.py.value = (p.slide_padding_y!=null)?p.slide_padding_y:ts.py.value;
         if (ts.lpad) ts.lpad.value = (p.slide_padding!=null)?p.slide_padding:ts.lpad.value;
         // U12c: colors + whitespace.
         if (ts.fcol) ts.fcol.value = p.font_color || '#ffffff';
         if (ts.bcol) ts.bcol.value = p.bg_color || '#000000';
         if (ts.ws) ts.ws.checked = p.whitespace !== false;
         if (ts.shrink) ts.shrink.checked = p.autoshrink === true;
         paintVals();
       } catch(_){}
     }
     let t=null;
     async function save(){
       clearTimeout(t);
       t=setTimeout(async ()=>{
         const body = { font: (ts.font && ts.font.value) ? ts.font.value : null,
           font_size: parseInt(ts.size.value,10),
           line_height: parseFloat(ts.lh.value),
           width: Math.round(parseFloat(ts.width.value))+'%',
           alignment: ts.align.value,
           // U12b: per-element padding (sliders).
           slide_padding_x: ts.px ? parseInt(ts.px.value,10) : null,
           slide_padding_y: ts.py ? parseInt(ts.py.value,10) : null,
           slide_padding: ts.lpad ? ts.lpad.value : null,
           // U12c: colors + whitespace.
           font_color: ts.fcol ? ts.fcol.value : null,
           bg_color: ts.bcol ? ts.bcol.value : null,
           whitespace: ts.ws ? ts.ws.checked : null,
           autoshrink: ts.shrink ? ts.shrink.checked : null }
         try {
           const r = await fetch('/api/profiles/active', {method:'PUT', credentials:'same-origin',
             headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)});
           if (r.ok) msg.textContent = 'Zapisano ✓';
           else { const j=await r.json().catch(()=>({})); msg.textContent='{{ lst_error }} '+(j.detail||('HTTP '+r.status)); }
         } catch(_) { msg.textContent="{{ lst_error_network_save }}"; }
       }, 350);
     }
     for (const k of ['font','size','lh','width','align','px','py','lpad','fcol','bcol','ws','shrink']){
       const el = ts[k]; if (!el) continue;
       el.addEventListener('input', ()=>{ paintVals(); save(); });
       el.addEventListener('change', ()=>{ paintVals(); save(); });
       }
       // U25: editable hex fields (phone fallback when the native picker misbehaves).
       // The <input type=color> stays the source of truth (save() reads it); the hex
       // field is a mirror that writes back into it when the typed value is valid hex.
       const hexRe = /^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
       const normHex = v => { v=(v||'').trim(); if(v[0]!=='#') v='#'+v;
       if(/^#([0-9a-fA-F]{3})$/.test(v)) v='#'+v[1]+v[1]+v[2]+v[2]+v[3]+v[3];
       return v.toUpperCase(); };
       const bindHex = (field, col) => { if(!field||!col) return;
       field.addEventListener('input', ()=>{
         let v = (field.value||'').trim();
         if(v && v[0]!=='#') v='#'+v;
         if(hexRe.test(v)){ field.classList.remove('invalid');
           col.value = normHex(v); paintVals(); save(); }
         else field.classList.add('invalid');
       });
       field.addEventListener('blur', ()=>{
         let v = (field.value||'').trim(); if(v && v[0]!=='#') v='#'+v;
         if(hexRe.test(v)){ field.classList.remove('invalid'); field.value=normHex(v); }
         else { field.classList.remove('invalid'); paintVals(); } // reset to true value
       });
       };
       bindHex(fhex, ts.fcol); bindHex(bhex, ts.bcol);
       loadActiveProfile();
       paintVals();
   })();
  });
})();

// --- V4: ad-hoc własny tekst (swoje teksty) — zwijane okienko, autosave. ---
// Edytuje TEKST PIONOWEGO PROJEKTORA (nie profil): debiutuje z obecnym tekstem
// (snapshot custom_text), przy każdym keystroke (debounce 400 ms) trafia w
// POST /api/state/custom-text {text}.  Rozwinięte po starcie (przeciwnie niż
// #txtset); stan zapisywany (custom_open=1).
(function(){
  const wrap = document.getElementById('custom');
  const head = document.getElementById('customhead');
  const ta   = document.getElementById('custom-text');
  const out  = document.getElementById('custommsg');
  if (!head || !wrap || !ta) return;
  if (localStorage.getItem('custom_open') !== '0') wrap.classList.remove('collapsed');
  const reflect = () => head.setAttribute('aria-expanded', String(!wrap.classList.contains('collapsed')));
  reflect();
  const toggle = () => { wrap.classList.toggle('collapsed');
    localStorage.setItem('custom_open', wrap.classList.contains('collapsed') ? '0' : '1'); reflect(); };
  head.addEventListener('click', e => { e.stopPropagation(); toggle(); });
  head.addEventListener('keydown', e => { if (e.key==='Enter'||e.key===' '){ e.preventDefault(); e.stopPropagation(); toggle(); } });
  let t=null;
  function save(){
    clearTimeout(t);
    t=setTimeout(async ()=>{
      try {
        const r = await fetch('/api/state/custom-text', {method:'POST', credentials:'same-origin',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify({text: ta.value})});
        if (r.ok) out.textContent = '{{ lst_custom_saved }}';
        else {
          const j = await r.json().catch(()=>({}));
          out.textContent = '{{ lst_error }} ' + (j.detail || ('HTTP ' + r.status));
        }
      } catch(_) {
        out.textContent = '{{ lst_error_network_save }}';
      }
    }, 400);
  }
  ta.addEventListener('input', save);
  ta.addEventListener('change', save);
  // Hydrate from the live snapshot (the textarea debuts with whatever ad-hoc
  // text is already stored), then wire the #status toggle button to #txtset
  // off the persisted folded state.
  (async ()=>{
    try {
      const r = await fetch('/api/state', {credentials:'same-origin'});
      if (!r.ok) return;
      const st = await r.json();
      if (st && typeof st.custom_text === 'string' && st.custom_text.length) ta.value = st.custom_text;
    } catch(_) {}
  })();
})();

// --- G6.1 (V2): main operator screen — events + queue + search + preview ---
// Everything below is vanilla fetch + DOM, same style as /display and /reader.
// Selection follows the G3 "wybierz → {{ lst_confirm }}" workflow: clicking a song
// POSTs /api/state/pending (propose, nothing starts yet); the panel then
// shows „czeka: <title>" in #status.  Enter = POST /api/state/confirm,
// Esc = POST /api/state/cancel (both already in KEYMAP/ACTION_URL).
// liveSongId: the song_id currently on the projector — drives the "Na ekranie"
// badge in loadQueue.  Updated by paintStatus on every WS frame.
let liveSongId = null;

async function loadEvents() {
  try {
    const r = await fetch('/api/events', {credentials: 'same-origin'});
    const evts = await r.json();
    const sel = $('eventsel');
    sel.innerHTML = '';
    if (!evts.length) {
      sel.innerHTML = '<option value="">— brak —</option>';
      $('evtname').value = '';
      $('evtdt').value = '';
      return;
    }
    for (const e of evts) {
      const o = document.createElement('option');
      o.value = e.id;
      o.textContent = e.name + (e.date ? ' (' + e.date + ')' : '');
      sel.appendChild(o);
       }
    // Restore the active playlist from the DB (source of truth) so a
    // Ctrl+R reload always lands back on the previously selected playlist.
    // GET /api/state is public and carries the persisted event_id.
    let activeEvent = null;
    try {
      const sr = await fetch('/api/state', {credentials: 'same-origin'});
      if (sr.ok) {
        const st = await sr.json();
        if (st && st.event_id != null) activeEvent = String(st.event_id);
      }
    } catch (_) {}
    const rememberedEvent = sessionStorage.getItem('napisownia.activeEventId');
    const requestedEvent = new URLSearchParams(location.search).get('event_id');
    const restoreEvent = activeEvent || requestedEvent || rememberedEvent;
    if (restoreEvent && evts.some(e => String(e.id) === String(restoreEvent))) {
      sel.value = String(restoreEvent);
    }
    sel.onchange = () => { syncEventFields(); proposeEvent(sel.value); loadQueue(); };
    syncEventFields();
    // Skip the re-POST when the restored choice IS the DB's active event.
    if (sel.value && (activeEvent === null || String(sel.value) !== String(activeEvent))) proposeEvent(sel.value);
    loadQueue();
      } catch (_) {}
}

// Sync #evtname / #evtdt to the currently-selected event (name + date) so the
// operator edits what they see and {{ lst_rename }} persists back to it.
function syncEventFields() {
  var op = $('eventsel');
  if (!op) return;
  var opt = op.selectedOptions[0] || op.options[0];
  var text = (opt && opt.textContent) || '';
   // option text is name + ' (date)'; split on the last ' (' / ')'.
  var lp = text.indexOf(' (');
  var rp = text.lastIndexOf(')');
  var name = text, dt = '';
  if (lp > 0 && rp > lp && rp === text.length - 1) {
    name = text.slice(0, lp);
    dt = text.slice(lp + 2, rp);
  }
   $('evtname').value = name;
   $('evtdt').value = dt;
}

// G6.2 (V2): choosing an event in #eventsel commits it as the ACTIVE event
// through the gated POST /api/state/event (was: only reloaded the queue).
// The "Kolejka" button stays a local refresh; the dropdown's onchange is what
// mutates shared presentation state, exactly like clicking a song proposes it.
async function proposeEvent(eid) {
  if (!eid) return;
  try {
    await fetch('/api/state/event', {
      method: 'POST', credentials: 'same-origin',
      headers: {'content-type': 'application/json'},
      body: JSON.stringify({event_id: eid}),
     });
   } catch (_) {}
}

async function loadQueue() {
  const eid = ($('eventsel') && $('eventsel').value) || '';
  const out = $('songlist');
  const count = $('songlist-count');
  if (!eid) { out.textContent = ''; if (count) count.textContent = ''; return; }
  try {
    const r = await fetch('/api/events/' + encodeURIComponent(eid) + '/songs',
      {credentials: 'same-origin'});
    if (!r.ok) { out.textContent = 'Nie znaleziono zdarzenia.'; return; }
    const rows = await r.json();
    out.innerHTML = '';
    if (count) count.textContent = '(' + rows.length + ')';
    if (!rows.length) { out.innerHTML = '<div class="srow-empty">{{ lst_empty }}</div>'; return; }
    rows.forEach((row, i) => {
      const div = document.createElement('div');
      div.className = 'sgrid srow';
      // C1 — move buttons (▲▼), one cell.
      const move = document.createElement('span');
      move.className = 'scell-move';
      const up = document.createElement('button');
      up.textContent = '▲'; up.title = '{{ lst_move_up }}';
      up.style = 'width:auto;height:auto;margin:0;padding:2px 6px';
      up.addEventListener('click', (e) => { e.stopPropagation(); moveInQueue(i, -1); });
      const down = document.createElement('button');
      down.textContent = '▼'; down.title = '{{ lst_move_down }}';
      down.style = 'width:auto;height:auto;margin:0;padding:2px 6px';
      down.addEventListener('click', (e) => { e.stopPropagation(); moveInQueue(i, 1); });
      move.appendChild(up); move.appendChild(down);
      // C2 — ordinal number.
      const ord = document.createElement('span');
      ord.className = 'scell-ord';
      ord.textContent = String(row.link_order + 1);
      // C3 — title (click = preview).
      const title = document.createElement('span');
      title.className = 'scell-title';
      const live = row.song_id === liveSongId;
      if (live) title.classList.add('live');
      title.textContent = row.title || '—';
      if (live) {
        const badge = document.createElement('span');
        badge.className = 'live-badge';
        badge.textContent = 'Na ekranie';
        title.appendChild(badge);
      }
      // Flag songs whose slides carry >5 lines of text — they need bigger
      // text / a split, so the operator sees it at a glance on the list.
      if ((row.max_lines || 0) > 5) {
        const big = document.createElement('span');
        big.className = 'big-badge';
        big.textContent = '{{ lst_big_slides }}';
        big.title = (row.max_lines + '{{ lst_big_slide_lines }}');
        title.appendChild(big);
      }
      title.title = row.title ? '' : (row.author || '');
      title.addEventListener('click', () => showInfo(row.song_id));
      // C4 — slide count (numeric).
      const slides = document.createElement('span');
      slides.className = 'scell-slides';
      slides.textContent = String(row.slide_count);
      // C5 — action buttons (▶ edit ✕).
      const act = document.createElement('span');
      act.className = 'scell-act';
      const play = document.createElement('button');
      play.textContent = '▶'; play.title = '{{ lst_propose_display }}';
      play.style = 'width:auto;height:auto;margin:0;padding:2px 6px';
      play.addEventListener('click', (e) => { e.stopPropagation(); propose(row.song_id, eid); });
      const edit = document.createElement('button');
      edit.textContent = '✎'; edit.title = 'Edytuj tekst piosenki';
      edit.style = 'width:auto;height:auto;margin:0;padding:2px 6px';
      edit.addEventListener('click', (e) => {
        e.stopPropagation();
        sessionStorage.setItem('napisownia.activeEventId', String(eid));
        window.location.href = '/song/' + encodeURIComponent(row.song_id) + '/edit';
        });
      const rm = document.createElement('button');
      rm.innerHTML = '✕'; rm.title = '{{ lst_remove_from_list }}';
      rm.style = 'width:auto;height:auto;margin:0;padding:2px 6px';
      rm.addEventListener('click', (e) => { e.stopPropagation(); removeSong(eid, row.link_id, row.song_id); });
      act.appendChild(play); act.appendChild(edit); act.appendChild(rm);
      div.appendChild(move);
      div.appendChild(ord);
      div.appendChild(title);
      div.appendChild(slides);
      div.appendChild(act);
      out.appendChild(div);
      });
    } catch (_) { out.textContent = "{{ lst_error_network }}"; }
    // U11: reflect the newly-loaded list in the "which song" chooser.
  refreshChoice();
}

// V3: clicking a queue row is only a PREVIEW — it fetches /api/songs/{id}/full
// and renders the song's metadata (incl. new fields: lyricist/performer/key/
// tempo/notes) + the second slide's song text into the info sidebar (#songinfo).  It does
// NOT propose the song; that is the dedicated ▶ icon on the row (see loadQueue).
async function showInfo(songId) {
  window._selectedSongId = songId || null;
  const box = $('songinfo');
  if (!box || !songId) { if (box) box.textContent = ''; return; }
  box.textContent = 'Wczytywanie detali…';
  try {
    const r = await fetch('/api/songs/' + encodeURIComponent(songId) + '/full',
        {credentials: 'same-origin'});
    if (!r.ok) { box.textContent = '{{ lst_error_details_http }}' + r.status + ').'; return; }
    const d = await r.json();
    const description = (d.slides || []).slice(1)
      .map(function(slide) { return slide && slide.text || ''; })
      .filter(Boolean).join('\\n') || '';
    // Truncate the description to its first 20 words, appending "..." when
    // more words follow, so the sidebar stays compact.
    const describe = function(s) {
      const t = String(s).trim();
      const w = t.split(/\\s+/).filter(Boolean);
      if (w.length <= 20) return t;
      return w.slice(0, 20).join(' ') + '...';
    };
    // V4: `link` is the MOST important field — first, and a clickable URL when
    // it looks like one.  Spec §11: don't render empty labels in the preview,
    // so every non-core field is dropped when its value is empty.  Title is
    // the song's identity and always renders (falling back to '—').
    const isUrl = function(s) {
      return /^https?:\\/\\/\\S+/i.test(s) || /^(www\\.|youtu\\.be\\/|youtube\\.com\\/)/i.test(s);
    };
    // Spec §11: drop empty labels.  Title is the song's identity and always
    // renders (falling back to '—'); every other field is hidden when its
    // value is empty.  The description is truncated to 20 words.
    const fields = [
       ['{{ lst_label_title }}',        d.title    || '—'],
       ['Autor',        d.author   || ''],
       ['Link',         d.link     || ''],
       ['Autor tekstu', d.lyricist || ''],
       ['Wykonawca',    d.performer|| ''],
       ['Tonacja',      d.key      || ''],
       ['BPM',          d.tempo    || ''],
       ['Uwagi',        d.notes    || ''],
       ['Opis piosenki', describe(description)],
       ['Slajdy',       String((d.slides||[]).length)],
     ];
    const shown = fields.filter(function(kv) {
      return String(kv[1]).trim() !== '';
     });
    box.innerHTML = '';
    const frag = document.createDocumentFragment();
    shown.forEach(function(kv) {
     const line = document.createElement('div');
     line.style = 'margin-bottom:3px;font-size:12px;line-height:1.4;color:#e6eef7';
     const k = document.createElement('span');
     k.textContent = kv[0] + ': ';
     k.style = 'opacity:.55;font-size:10px;text-transform:uppercase;letter-spacing:.03em';
     line.appendChild(k);
     const raw = String(kv[1]);
     if (kv[0] === 'Link' && isUrl(raw)) {
      const a = document.createElement('a');
      a.href = raw;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.textContent = raw;
      a.style = 'color:#5cc8ff;text-decoration:underline;word-break:break-all';
      line.appendChild(a);
     } else {
      const v = document.createElement('span');
      v.textContent = raw;
      line.appendChild(v);
     }
     frag.appendChild(line);
      });
    box.appendChild(frag);
} catch (_) { box.textContent = "{{ lst_error_network_details }}"; }
}

// Catalog search (debounced): GET /api/songs then filter client-side by title
// / author (case-insensitive).  Empty query clears the list.
let songCache = null;
async function ensureSongs() {
  if (songCache !== null) return songCache;
  try {
    const r = await fetch('/api/songs', {credentials: 'same-origin'});
    songCache = await r.json();
  } catch (_) { songCache = []; }
  return songCache;
}

// Last search results (id + metadata); used by the Enter shortcut to confirm a
// single-hit selection without a mouse click.
let searchHits = [];

async function doSearch() {
  const raw = ($('q') && $('q').value || '').trim().toLowerCase();
  const list = await ensureSongs();
  const out = $('searchlist');
  out.innerHTML = '';
  if (!raw) { out.textContent = ''; searchHits = []; return; }
  const hits = list.filter(s =>
    (s.title || '').toLowerCase().includes(raw) ||
    (s.author || '').toLowerCase().includes(raw));
  searchHits = hits;
  if (!hits.length) { out.textContent = "{{ lst_no_results }}"; return; }
  for (const s of hits) {
    const div = document.createElement('div');
    div.textContent = '#' + s.id + ' ' + s.title +
      (s.author ? ' — ' + s.author : '') + ' · ' + s.slide_count + '{{ lst_slides_units }}';
    div.style = 'cursor:pointer;padding:3px 0;border-bottom:1px solid #1f2733';
    div.addEventListener('click', () => { addSongToCurrentList(s.id); clearSearch(); });
    out.appendChild(div);
  }
}

// After a song has been added (Enter shortcut or click), empty the query box
// and drop the results list so the operator can immediately search for the
// next song.
function clearSearch() {
  const q = $('q');
  if (q) { q.value = ''; q.focus(); }
  searchHits = [];
  const out = $('searchlist');
  if (out) out.innerHTML = '';
}

// Enter in the search box confirms the selection when exactly one song matches.
(function () {
  const q = $('q');
  if (!q) return;
  q.addEventListener('keydown', async (e) => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    if (searchHits.length === 1) {
      await addSongToCurrentList(searchHits[0].id);
      clearSearch();
    }
  });
})();

// "+" icon next to the catalog search: create a fresh (blank) song, then open
// the standalone text editor for it — the user fills in everything there.
async function addNewSong() {
  const r = await _post('/songs', { title: '', author: '' });
  if (!r.ok) { alert('{{ lst_create_song_fail }}' + r.status + ')'); return; }
  const d = await r.json();
  window.location.href = '/song/' + d.id + '/edit';
}
(function(){
  const btn = document.getElementById('new-song-btn');
  if (btn) btn.addEventListener('click', addNewSong);
})();

// Activate the selected queue song immediately on the display.
async function propose(songId, eventId) {
  if (!songId) return;
  try {
    const r = await fetch('/api/state/select', {
      method: 'POST', credentials: 'same-origin',
      headers: {'content-type': 'application/json'},
      body: JSON.stringify({song_id: songId, event_id: eventId})});
    if (!r.ok) return;
    const p = await r.json();
    paintStatus(p);
    paintPreview(p);
    await loadQueue();
  } catch (_) {}
}

// --- EVENT / PLAYLIST MANAGEMENT ----------------------------------------
// A "lista piosenek" in this app is an Event (a list of songs with its own
// ordering).  These handlers drive the four operations through the already-
// gated REST endpoints (mutations need the login cookie; 401 otherwise):
//   Nowa lista   -> POST    /api/events
//   Zmień nazwę  -> PUT     /api/events/{id}   (name + optional date)
//   Usuń listę   -> DELETE  /api/events/{id}
//   Add song     -> POST    /api/events/{id}/songs
//   Move / remove-> PUT/DELETE on the event's queue.

async function _post(path, body) {
  const r = await fetch('/api' + path, {
     method: 'POST', credentials: 'same-origin',
     headers: {'content-type': 'application/json'},
     body: JSON.stringify(body)});
  return r;
}
async function _put(path, body) {
  const r = await fetch('/api' + path, {
     method: 'PUT', credentials: 'same-origin',
     headers: {'content-type': 'application/json'},
     body: JSON.stringify(body)});
  return r;
}
async function _del(path) {
  const r = await fetch('/api' + path, {
     method: 'DELETE', credentials: 'same-origin',
     headers: {'content-type': 'application/json'}});
  return r;
}

// Create a new list (event) from #evtname + #evtdt.
async function createList() {
  const name = ($('evtname') && $('evtname').value || '').trim();
  if (!name) { alert("{{ lst_enter_list_name }}"); return; }
  const r = await _post('/events', { name: name,
     date: ($('evtdt') && $('evtdt').value || '').trim() });
  if (!r.ok) { alert('{{ lst_create_list_fail }}' + r.status + ').'); return; }
  await loadEvents();
}

// Rename the currently-selected list (and update its date if the field changed).
async function renameList() {
  const eid = ($('eventsel') && $('eventsel').value) || '';
  if (!eid) { alert("{{ lst_select_list_to_rename }}"); return; }
  const name = ($('evtname') && $('evtname').value || '').trim();
  if (!name) { alert("{{ lst_name_not_empty }}"); return; }
  const r = await _put('/events/' + encodeURIComponent(eid),
     { name: name, date: ($('evtdt') && $('evtdt').value || '').trim() });
  if (!r.ok) { alert('{{ lst_rename_fail }}' + r.status + ').'); return; }
  await loadEvents();
}

// Delete the currently-selected list (cascades its song links).
async function deleteList() {
  const eid = ($('eventsel') && $('eventsel').value) || '';
  if (!eid) { alert("{{ lst_select_list_to_delete }}"); return; }
  if (!confirm("{{ lst_confirm_delete_list }}")) return;
  const r = await _del('/events/' + encodeURIComponent(eid));
  if (!r.ok) { alert('{{ lst_delete_list_fail }}' + r.status + ').'); return; }
  await loadEvents();
}

// Add a catalog song (by id) to the currently-selected list.
async function addSongToCurrentList(songId) {
  const eid = ($('eventsel') && $('eventsel').value) || '';
  if (!eid) { alert("{{ lst_select_list_first }}"); return; }
  const r = await _post('/events/' + encodeURIComponent(eid) + '/songs',
     { song_id: songId });
  if (!r.ok) { alert('{{ lst_add_song_fail }}' + r.status + ').'); return; }
  await loadQueue();
}

// Move the song at index `i` up (-1) / down (+1) by rebuilding the whole
// queue order and PUTting it (the endpoint expects the full sequence).
async function moveInQueue(i, dir) {
  const eid = ($('eventsel') && $('eventsel').value) || '';
  if (!eid) return;
  const r = await fetch('/api/events/' + encodeURIComponent(eid) + '/songs',
     { credentials: 'same-origin' });
  if (!r.ok) return;
  const rows = await r.json();
  const j = i + dir;
  if (i < 0 || j < 0 || j >= rows.length) return;   // at an edge
  [rows[i], rows[j]] = [rows[j], rows[i]];
  // V4: carry each row's link_id (the per-occurrence position key) so when the
  // same song appears twice the reorder keys on the position, not the song_id.
  // Old payloads without link_id fall back to song_id on the server.
  const orders = rows.map((row, k) => {
     const o = {
       link_id: (row.link_id != null) ? row.link_id : null,
       song_id: row.song_id, order: k,
       title_override: row.title_override || '' };
     if (o.link_id == null) delete o.link_id;
     return o;
   });
  const p = await _put('/events/' + encodeURIComponent(eid) + '/songs',
     { orders: orders });
  if (!p.ok) { alert('{{ lst_reorder_fail }}' + p.status + ').'); return; }
  await loadQueue();
}

// Remove one row from the currently-selected list.  V4: key on the row's
// link_id (the per-occurrence position) so a duplicate song removes the right
// copy; fall back to song_id when link_id is absent (old payloads / direct
// callers).  The server maps both to a 404 when the row is not in the event.
async function removeSong(eid, linkId, songId) {
  if (!eid) return;
  if (!confirm("{{ lst_confirm_delete_song }}")) return;
  const key = (linkId != null) ? ('pos/' + encodeURIComponent(linkId))
                              : (''   + encodeURIComponent(songId || linkId));
  const r = await _del('/events/' + encodeURIComponent(eid) +
     '/songs/' + key);
  if (!r.ok) { alert('{{ lst_delete_song_fail }}' + r.status + ').'); return; }
  await loadQueue();
}

// 3-panel preview: paint prev / current / next from the last render payload.
// WS /ws/display already streams the new payload on every state change; we just
// mirror it to the preview boxes here.
function paintPreview(p) {
  const cur = p && p.current_slide;
  const prev = p && p.prev_slide;
  const next = p && p.next_slide;
  const text = (s) => (s && s.text) ? String(s.text) : '—';
  // Slide type -> Polish label (the "[tag]" the editor writes in brackets).
  const TYPE_LABEL = {verse:'Zwrotka', chorus:'Refren', bridge:'Most', other:'Inna'};
  const label = (s) => TYPE_LABEL[s && s.type] || (s && s.type ? String(s.type) : '');
  // Mirror the projector exactly: each preview box shows its slide text plus a
  // meta line (slide type) under it — pvcur bigger, pvprev/pvnext dimmer.
  const curEl = document.querySelector('.pvcur');
  const curText = curEl && curEl.querySelector('.pvtext');
  const curMeta = curEl && curEl.querySelector('.pvmeta');
  curText.textContent = text(cur);
  if (curMeta) curMeta.textContent = label(cur);
  const pv = document.querySelector('.pvprev');
  if (pv) {
    const t = pv.querySelector('.pvtext'); if (t) t.textContent = text(prev);
    const m = pv.querySelector('.pvmeta'); if (m) m.textContent = label(prev);
  }
  const nx = document.querySelector('.pvnext');
  if (nx) {
    const t = nx.querySelector('.pvtext'); if (t) t.textContent = text(next);
    const m = nx.querySelector('.pvmeta'); if (m) m.textContent = label(next);
  }
}

// wire up loadEvents() once the panel is visible (login); also bind p.4.
// G6.5 p.4: the "{{ lst_prev }}" / "{{ lst_next }}" PREVIEW TEXT doubles as the
// prev/next buttons — clicking a preview runs the SAME gated doAction the
// nav bar / arrow keys use (no new endpoint).  paintPreview() only rewrites
// textContent, never recreating the boxes, so we bind the click listeners
// once here.
(function(){
  var pp=document.querySelector('.pvprev'), pc=document.querySelector('.pvcur'), nx=document.querySelector('.pvnext');
  [pp, pc, nx].forEach(function(el){
    if(!el) return;
    el.style.cursor='pointer';
    el.title = el===pp ? '{{ lst_prev_slide_click }}' : el===pc ? '{{ lst_preview_current_slide }}' : '{{ lst_next_slide_click }}';
    el.addEventListener('click', function(){
      if (el===pc) return;
      doAction(el===pp ? 'prev' : 'next');
     });
  });
})();
// #status cover toggle: flip the black screen (czarny ekran) via the same
// gated 'cover' action Space/◼ use.  Colour/label is painted by paintStatus
// from the live snapshot, so no optimistic local flip is needed.
(function(){
  const b = document.getElementById('covertoggle');
  if (!b) return;
  b.addEventListener('click', function(){ doAction('cover'); });
})();
// #status QR toggle: flip the QR code on the projector via the same
// gated 'qr' action Q uses.  Colour/label is painted by paintStatus.
(function(){
  const b = document.getElementById('qrtoggle');
  if (!b) return;
  b.addEventListener('click', function(){ doAction('qr'); });
})();
// Wire up loadEvents() once the panel is visible (login).  This overrides the
// top-of-script onsubmit; after a successful login we populate the event list.
// loadEvents/loadQueue are function declarations, so they are hoisted and
// callable from here even though they are defined later in the script.
document.getElementById('f').onsubmit = async e => {
  e.preventDefault();
  const pw = new FormData(e.target).get('pw');
  const r = await fetch('/api/auth/login', {
    method: 'POST', credentials: 'same-origin', headers: {'content-type': 'application/json'},
    body: JSON.stringify({password: pw})});
  document.getElementById('msg').textContent = r.ok ? 'OK' : '{{ lst_msg_wrong_password }}';
  if (r.ok) {
    $('panel').style.display='block';
    $('f').style.display='none';
    $('msg').style.display='none';
    loadEvents();
    loadQueue();
    refreshChoice();
     }
};

// Wire up the playlist-management buttons (create / rename / delete / refresh).
(function(){
  var c=document.getElementById('evtcreate');
  if(c) c.addEventListener('click', createList);
  var rr=document.getElementById('evtrename');
  if(rr) rr.addEventListener('click', renameList);
  var d=document.getElementById('evtdelete');
  if(d) d.addEventListener('click', deleteList);
  // Queue refreshes automatically after playlist selection and mutations.
  // U16c: the list on this page is populated once (on login / create / rename /
  // delete) and is NOT re-fetched when the operator does an import on
  // /import-export and returns — so the freshly imported playlist is in the DB
  // and in the export selector, but the list here stays stale. Re-pull the list
  // whenever the tab regains focus (covers the import→back flow); no-op if not
  // logged in.
  const panel=document.getElementById('panel');
  function onWake(){ if(panel && panel.style.display==='block') loadEvents(); }
  document.addEventListener('visibilitychange', function(){ if(!document.hidden) onWake(); });
  window.addEventListener('focus', onWake);
})();

// --- U11: compact "which song to display" chooser -------------------------
// When a list is selected, no room to show every song, so the operator scrolls
// through the (already-loaded) queue with the ◀/▶ buttons — each step PROPOSES
// the song (pending, nothing shows on the display yet) via POST /api/state/step.
// The ✓ icon CONFIRMS the pending pick onto the display (POST /api/state/confirm);
// ✕ cancels (POST /api/state/cancel).  The buttons stopPropagation so the global
// ArrowLeft/ArrowRight slide-navigation (above) is never triggered by a mouse.
function currentChoice() { return window._choice; }
function setChooserMsg(msg) {
  const el = document.getElementById('chooser-msg');
  if (el) el.textContent = msg || '';
}
// Propose the pending pick (no display change yet) then refresh the chooser.
async function stepChoice(dir) {
  setChooserMsg("{{ lst_loading }}");
  try {
    await fetch('/api/state/step', {
      method: 'POST', credentials: 'same-origin',
      headers: {'content-type': 'application/json'},
      body: JSON.stringify({direction: dir})});
  } catch (_) { setChooserMsg("{{ lst_error_network }}"); }
  return refreshChoice();
}
// ✓ confirm: push the pending pick onto the live display.
async function confirmChoice() {
  try {
    await fetch('/api/state/confirm', {
      method: 'POST', credentials: 'same-origin', keepalive: true});
  } catch (_) {}
  setChooserMsg('{{ lst_chooser_confirmed }}');
  return refreshChoice();
}
// ✕ cancel: drop the pending pick, leave the display untouched.
async function cancelChoice() {
  try {
    await fetch('/api/state/cancel', {
      method: 'POST', credentials: 'same-origin', keepalive: true});
  } catch (_) {}
  return refreshChoice();
}
// Paint the chooser from a pending-browse snapshot: {event_name, event_id,
// count, index, current_song, prev_song, next_song}.  When event_id is null
// (no active event) the chooser is hidden.  When index is -1 (cold start —
// nothing proposed yet) the box shows the list name and a "choose next" prompt;
// the first ◀/▶ press triggers the server-side cold-start.
async function refreshChoice() {
  let snap = {pending: null};
  try {
    const r = await fetch('/api/state/pending-browse', {credentials: 'same-origin'});
    snap = await r.json();
   } catch (_) { return; }
  const box = document.getElementById('chooser');
  if (!box) return;
  const p = snap.pending;
  if (!p || p.event_id === null) {
    // No active event — chooser hidden
   box.style.display = 'none';
   return;
   }
  box.style.display = 'block';
  const evName  = p.event_name || '—';
  const cnt     = p.count || 0;
  const idx     = p.index;
  const cur     = p.current_song;
  document.getElementById('chooser-list').textContent = evName + '    (' + cnt + ' piosenek)';
  document.getElementById('chooser-cur').textContent =
    (cur && cur.title) || '{{ lst_chooser_press }}';
  const cntEl = document.getElementById('chooser-count');
  if (idx >= 0) {
   cntEl.textContent = 'nr ' + (idx + 1) + ' z ' + cnt +
    (cur && cur.slide_count ? '    ·    ' + cur.slide_count + '{{ lst_slides_units }}' : '') +
    '     (wybrana, jeszcze nie pokazana)';
   } else {
   cntEl.textContent = '{{ lst_in_this_list }} ' + cnt + '{{ lst_songs_unit_short }}';
   }
  const prevEl = document.getElementById('chooser-prev');
  const nextEl = document.getElementById('chooser-next');
  if (prevEl) prevEl.title = '{{ lst_prev_wrap }}';
  if (nextEl) nextEl.title = '{{ lst_next_wrap }}';
}
// Bind the chooser buttons.  stopPropagation guards the global arrow keys.
(function(){
  function bind(id, fn) {
    const b = document.getElementById(id);
    if (b) b.addEventListener('click', function(e){ e.stopPropagation(); return fn(); });
  }
  bind('chooser-prev',  () => stepChoice(-1));
  bind('chooser-next',  () => stepChoice(1));
  bind('chooser-confirm', () => confirmChoice());
  bind('chooser-cancel',  () => cancelChoice());
})();
// --- session-aware boot: skip login form if cookie is valid --------------
async function bootSession() {
 try {
  const r = await fetch('/api/auth/me', {credentials: 'same-origin'});
  const d = await r.json();
  if (!d.logged_in) return;
   $('panel').style.display='block';
   $('f').style.display='none';
   $('msg').style.display='none';
   loadEvents();
   loadQueue();
   refreshChoice();
 } catch(_) {}
}
bootSession();
// Logout button: delete cookie + reload to a fresh login.
(function(){
  var lo = document.getElementById('logout');
  if (lo) lo.addEventListener('click', async function(){
   await fetch('/api/auth/logout', {method:'POST', credentials:'same-origin'});
   location.reload();
   });
})();
</script></body></html>
"""


@router.get("/display", response_class=HTMLResponse)
def display_page(request: Request) -> HTMLResponse:
    return _page(_DISPLAY_HTML, get_settings().lang)


@router.get("/reader", response_class=HTMLResponse)
def reader_page(request: Request) -> HTMLResponse:
    return _page(_READER_HTML, get_settings().lang)


@router.get("/control", response_class=HTMLResponse)
def control_page(request: Request) -> HTMLResponse:
    # V4: one merged "Panel operatora" dashboard (nav + events + queue +
    # chooser + search + preview + status).  Serves the unified template.
    return _page(_LIST_HTML, get_settings().lang)


# Import / Export screen.  Three self-contained sections (Piosenki, Playlista,
# Zaślepki), each with a JSON download (export) and a file upload (import).
# Mirrors the panel's dark theme and the session-aware login wall.
_IMPORT_EXPORT_HTML = """<!doctype html><html lang="{{ lang }}"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="icon" type="image/svg+xml" href="/favicon.svg">
<title>{{ ie_title }}</title>
<style>
:root{--bg:#080f24;--panel:#111a3a;--panel-2:#0d1530;--line:#243458;--muted:#91a2c4;--text:#f4f7ff;--cyan:#38bdf8;--cyan-soft:rgba(56,189,248,.12);--green:#34d399;--amber:#fbbf24;--red:#f87171}
*{box-sizing:border-box}
html,body{margin:0;min-height:100%;background:radial-gradient(circle at 12% -10%,#172858 0,#080f24 42%);color:var(--text);font-family:Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif}
body{padding:0}
.wrap{width:min(1100px,100%);margin:0 auto;padding:0 14px}
#topbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:14px 18px;background:linear-gradient(180deg,#131d40 0,#0d1530 100%);border:1px solid var(--line);border-radius:16px 16px 0 0;margin-bottom:2px}
.brand{display:flex;align-items:center;gap:8px}
.brand-icon{font-size:24px;color:var(--cyan);line-height:1}
.brand-name{font-size:26px;font-weight:800;letter-spacing:-.04em;background:linear-gradient(90deg,var(--cyan),#a5f3fc);background-clip:text;-webkit-background-clip:text;color:transparent}
#topbar .back{margin-left:auto;text-decoration:none;font-size:13px;font-weight:600;color:var(--muted);border:1px solid var(--line);border-radius:8px;padding:8px 12px;background:var(--panel-2)}
#topbar .back:hover{color:var(--text);border-color:var(--cyan)}
#panel{display:none;background:var(--panel);border:1px solid var(--line);border-top:0;border-radius:0 0 16px 16px;padding:18px}
#panel.authenticated{display:block}
#f{margin:22px 0 4px;display:flex;gap:8px;align-items:center}
#f input{flex:1;background:var(--panel-2);color:var(--text);border:1px solid var(--line);padding:9px;border-radius:7px;font-size:14px}
#f button,#msg button{background:var(--cyan);color:#06121f;border:0;padding:9px 16px;border-radius:7px;font-weight:700;cursor:pointer}
#msg{font-size:13px;color:var(--muted);margin-bottom:12px}
h1{font-size:20px;margin:2px 0 2px}
.sub{color:var(--muted);font-size:13px;margin:0 0 16px}
.card{background:var(--panel-2);border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:14px}
.card h2{font-size:15px;margin:0 0 2px;display:flex;align-items:center;gap:8px}
.card p{color:var(--muted);font-size:12.5px;margin:0 0 12px}
.row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.btn{background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:9px 14px;font-weight:600;cursor:pointer;font-size:13px}
.btn:hover{border-color:var(--cyan);background:var(--cyan-soft)}
.btn.dn{border-color:var(--green)}
.btn.imp{border-color:var(--cyan)}
input[type=file]{font-size:12.5px;color:var(--muted)}
.status{font-size:12.5px;margin-top:10px;min-height:16px;line-height:1.5}
.status.ok{color:var(--green)} .status.warn{color:var(--amber)} .status.err{color:var(--red)}
.legend{margin-top:8px;font-size:11.5px;color:var(--muted);opacity:.85}
</style></head><body>
<div class="wrap">
  <div id="topbar">
    <div class="brand"><span class="brand-icon" aria-hidden="true">▣</span><span class="brand-name">Napisownia</span></div>
    <a class="back" href="/control">{{ ie2_back }}</a>
  </div>
  <form id="f" style="margin-top:16px"><input type="password" name="pw" placeholder="{{ ie2_pw }}" autocomplete="current-password"><button type="submit">{{ ie2_login }}</button></form>
  <p id="msg" style="font-size:13px;color:var(--muted)"></p>
  <div id="panel">
    <h1>{{ ie_title }}</h1>
    <p class="sub">{{ ie2_sub }}</p>

    <div class="card">
      <h2>{{ ie2_songs_title }}</h2>
      <p>{{ ie2_songs_desc }}</p>
      <div class="row">
        <button class="btn dn" id="exp-songs">{{ ie2_export_btn }}</button>
        <button class="btn imp" id="imp-songs-btn">{{ ie2_import_btn }}</button>
        <input type="file" id="imp-songs" accept="application/json,.json" hidden>
      </div>
      <div class="status" id="st-songs"></div>
    </div>

    <div class="card">
      <h2>{{ ie2_pl_title }}</h2>
      <p>{{ ie2_pl_desc }}</p>
      <div class="row">
        <select id="exp-pl-select" style="flex:1;min-width:160px;background:var(--panel);color:var(--text);border:1px solid var(--line);padding:9px;border-radius:8px;font-size:13px">
          <option value="">{{ ie2_all }}</option>
        </select>
        <button class="btn dn" id="exp-pl">⬇ Eksport JSON</button>
        <button class="btn imp" id="imp-pl-btn">⬆ Import</button>
        <input type="file" id="imp-pl" accept="application/json,.json" hidden>
      </div>
      <div class="status" id="st-pl"></div>
    </div>

    <div class="card">
      <h2>{{ ie2_ph_title }}</h2>
      <p>{{ ie2_ph_desc }}</p>
      <div class="row">
        <button class="btn dn" id="exp-ph">⬇ Eksport JSON</button>
        <button class="btn imp" id="imp-ph-btn">⬆ Import</button>
        <input type="file" id="imp-ph" accept="application/json,.json" hidden>
      </div>
      <div class="status" id="st-ph"></div>
      <div class="legend">{{ ie2_ph_legend }}</div>
    </div>

    <div class="card">
      <h2>{{ ie2_remote_title }}</h2>
      <p>{{ ie2_remote_desc }}</p>
      <div class="row">
        <input id="remote-url" type="text" placeholder="{{ ie2_remote_placeholder }}" style="flex:1;min-width:180px;background:var(--panel);color:var(--text);border:1px solid var(--line);padding:9px;border-radius:8px;font-size:13px">
        <button class="btn imp" id="imp-remote-btn">{{ ie2_remote_import }}</button>
      </div>
      <div class="status" id="st-remote"></div>
      <div class="legend">{{ ie2_remote_legend }}</div>
    </div>
  </div>
</div>
<script>
(function(){
const $=id=>document.getElementById(id);
// One canonical kind -> short-id map. The HTML uses short ids for the
// import button/input and status: songs, pl(aylists), ph(aceholders).
// Every wiring (export buttons, import loop, status) goes through this map —
// a missing element in the loop must never abort the rest of the script
// (it used to: an unmapped 'placeholders' -> imp-placeholders=null -> a
// thrown onclick crashed the IIFE before the login handler was wired).
const S={songs:'songs',playlists:'pl',placeholders:'ph'};
const KINDS=Object.keys(S);
function setStat(id,msg,cls){const el=$(id);el.textContent=msg;el.className='status '+(cls||'');}
function download(name,obj){const blob=new Blob([JSON.stringify(obj,null,2)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;document.body.appendChild(a);a.click();a.remove();}
async function doExport(key,name,fileName){
  const st=S[key];
  try{
    const url='/api/export/'+key+(name?'?name='+encodeURIComponent(name):'');
    const r=await fetch(url,{credentials:'same-origin'});
   if(!r.ok)throw new Error(r.status);
   const d=await r.json();download(fileName,d);
   setStat('st-'+st, '{{ ie2_export_status }}'+(d.count??0)+' pozycji → '+fileName,'ok');
  }catch(e){setStat('st-'+st,'{{ ie2_export_err }}'+e.message,'err');}
}
function playlistExportName(){ const sel=$('exp-pl-select'); if(!sel) return null;
  return sel.value||null; }
function playlistFileName(name){ return name
  ? 'pisownia-playlista-'+name.replace(/[^\\p{L}\\p{N}]+/gu,'-').replace(/^-+|-+$/g,'').toLowerCase()+'.json'
  : 'pisownia-playlisty.json'; }
// Fill the playlist export selector: „Wszystkie” + one option per playlist.
(async function(){
  const sel=$('exp-pl-select'); if(!sel) return;
  try{ const r=await fetch('/api/playlists/options',{credentials:'same-origin'});
   if(!r.ok) return;
   const d=await r.json();
   for(const n of (d.names||[])){ const o=document.createElement('option');
     o.value=n; o.textContent=n; sel.appendChild(o); }
  }catch(_){}
})();
async function doImport(kind,file){
  const st=S[kind];
  try{
   const text=await file.text();
   const data=JSON.parse(text);
   const r=await fetch('/api/import/'+kind,{method:'POST',credentials:'same-origin',
     headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
   const d=await r.json();
   if(!r.ok)throw new Error(d.detail||r.status);
   let m='{{ ie2_import_status }}'+d.added+' {{ ie2_added }}, '+d.updated+' {{ ie2_updated }}, '+(d.skipped||0)+' {{ ie2_skipped }}';
   if(d.missing_songs&&d.missing_songs.length)m+=' · '+d.missing_songs.join(', ');
   setStat('st-'+st,m,'ok');
  }catch(e){setStat('st-'+st,'{{ ie2_import_err }}'+e.message,'err');}
}
KINDS.forEach(k=>{
  const el=$('exp-'+S[k]); if(!el) return;
  el.onclick=()=>{
    if(k==='playlists'){ const n=playlistExportName(); doExport('playlists',n,playlistFileName(n)); }
    else doExport(k,null, k==='songs'?'pisownia-piosenki.json':'pisownia-zaslepki.json');
  };
});
KINDS.forEach(k=>{
  const fileInp=$('imp-'+S[k]), btn=$('imp-'+S[k]+'-btn');
  if(!fileInp||!btn) return;   // guard: a missing element must not abort the loop
  btn.onclick=()=>fileInp.click();
  fileInp.onchange=()=>{ if(fileInp.files[0]) doImport(k,fileInp.files[0]); fileInp.value=''; };
});
// Remote pull: operator points at another Napisownia on the LAN; the page
// fetches the remote's PUBLIC /api/export/* cross-origin (CORS already allows
// it) and posts each section into the local /api/import/* as-is.
async function fetchJson(url){ const r=await fetch(url,{credentials:'omit'});
  if(!r.ok)throw new Error(r.status); return r.json(); }
async function importSection(kind,data){
  const r=await fetch('/api/import/'+kind,{method:'POST',credentials:'same-origin',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  if(!r.ok){
    let msg=r.status;
    try{ const d=await r.json(); if(d&&d.detail)msg=d.detail; }catch(_){}
    throw new Error(msg);
  }
  return r.json();
}
async function doRemote(){
  const base=($('remote-url').value||'').replace(/\\/+$/,'');
  if(!base){ setStat('st-remote','{{ ie2_remote_no_url }}','err'); return; }
  const parts=[];
  try{
    const [songs,playlists,ph]=await Promise.all([
      fetchJson(base+'/api/export/songs'),
      fetchJson(base+'/api/export/playlists'),
      fetchJson(base+'/api/export/placeholders'),
    ]);
    const ds=await importSection('songs',songs);
    parts.push('{{ ie2_songs_short }}'+ds.added+' {{ ie2_added_short }} '+ds.updated+' {{ ie2_updated_short }}');
    const dp=await importSection('playlists',playlists);
    parts.push('{{ ie2_pl_short }}'+dp.added+' {{ ie2_added_short }} '+dp.updated+' {{ ie2_updated_short }}');
    const dh=await importSection('placeholders',ph);
    parts.push('{{ ie2_ph_short }}'+dh.added+' {{ ie2_added_short }} '+dh.updated+' {{ ie2_updated_short }}');
    setStat('st-remote','{{ ie2_remote_from }}'+base+' → '+parts.join(' · '),'ok');
  }catch(e){ setStat('st-remote','{{ ie2_remote_err }}'+e.message+' (CORS? obie instancje na tej samej sieci?)','err'); }
}
(async function(){ const b=$('imp-remote-btn'); if(b) b.onclick=doRemote; })();
// session-aware boot: skip login form if cookie is valid.
async function bootSession(){ try{
  const r=await fetch('/api/auth/me',{credentials:'same-origin'});
  const d=await r.json();
  if(!d.logged_in) return;
  $('panel').classList.add('authenticated');
  $('f').style.display='none';
  $('msg').style.display='none';
 }catch(_){} }
$('f').addEventListener('submit',async ev=>{ ev.preventDefault();
  const pw=$('f').pw.value;
  const r=await fetch('/api/auth/login',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:pw})});
  if(r.ok){ location.reload(); } else { $('msg').textContent='{{ ie2_bad_pw }}'; }
});
bootSession();
})();
</script></body></html>"""


@router.get("/import-export", response_class=HTMLResponse)
def import_export_page(request: Request) -> HTMLResponse:
    # Standalone screen: 3 sections (songs / playlists / placeholders), each
    # export-to-JSON and import-from-JSON, session-aware login wall.
    return _page(_IMPORT_EXPORT_HTML, lang=get_settings().lang)


# U6: separate editor screen for a song's text.
# GET /song/{id}/edit serves a standalone page:
# [Tytuł] [Autor] [Tonacja] [BPM] [Uwagi] [editor tekstu] [Zapisz] [Powrót].
# Zapisz -> PUT /api/songs/{id}/text (bulk replace slides + metadata).
# Powrót -> redirect to /control/list.

_SONG_EDITOR_HTML = """\
<!doctype html>
<html lang="{{ lang }}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<title>{{ list_song_editor_title }}</title>
</head>
<body style="margin:0;background:#f5f5f5;color:#333;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif">
<div id="wrap" style="max-width:880px;margin:0 auto;padding:20px">
     <h2 style="margin:0 0 4px 0">{{ list_song_editor }}</h2>

     <form id="editor-form" onsubmit="return saveText(event)">
         <label style="display:block;margin-bottom:6px">
             <b>{{ list_song_link_field }}</b>
             <input type="text" id="link" name="link" style="width:100%;padding:8px;box-sizing:border-box;margin-top:4px">
         </label>
         <label style="display:block;margin-bottom:6px">
             <b>{{ song_title_field }}</b>
             <input type="text" id="title" name="title" style="width:100%;padding:8px;box-sizing:border-box;margin-top:4px">
         </label>
         <label style="display:block;margin-bottom:12px">
             <b>{{ song_author_field }}</b>
             <input type="text" id="author" name="author" style="width:100%;padding:8px;box-sizing:border-box;margin-top:4px">
         </label>

         <label style="display:block;margin-bottom:6px">
             <b>{{ list_song_key_field }}</b>
             <input type="text" id="key" name="key" style="width:100%;padding:8px;box-sizing:border-box;margin-top:4px">
         </label>
         <label style="display:block;margin-bottom:6px">
             <b>{{ list_song_tempo_field }}</b>
             <input type="text" id="tempo" name="tempo" style="width:100%;padding:8px;box-sizing:border-box;margin-top:4px">
         </label>
         <label style="display:block;margin-bottom:12px">
             <b>{{ list_song_notes_field }}</b>
             <textarea id="notes" name="notes" rows="3" style="width:100%;padding:8px;box-sizing:border-box;margin-top:4px"></textarea>
         </label>

         <label style="display:block;margin-bottom:12px">
             <b>{{ list_text_label }}</b>
             <textarea id="text" name="text" rows="16" placeholder="{{ list_text_block_hint }}" style="width:100%;padding:8px;box-sizing:border-box;font-family:monospace;font-size:14px"></textarea>
             <div style="font-size:11px;color:var(--muted);margin-top:3px">{{ list_blocks_help }}</div>
         </label>

         <div style="margin-top:12px">
             <button type="submit" style="padding:8px 18px;background:#22d3ee;color:#fff;border:none;border-radius:6px;font-size:14px;cursor:pointer">{{ list_save_btn }}</button>
             <button type="button" onclick="cancelEdit()" style="padding:8px 18px;background:#ccc;color:#333;border:none;border-radius:6px;font-size:14px;cursor:pointer">{{ list_back_btn }}</button>
         </div>
     </form>

     <p id="status" style="margin-top:10px;font-size:13px"></p>
</div>

<script>
const SONG_ID = "__SONG_ID__";
const DEFAULTS = __DEFAULTS__;

function cancelEdit() {
  const eventId = sessionStorage.getItem('napisownia.activeEventId');
  window.location.href = eventId
    ? '/control?event_id=' + encodeURIComponent(eventId)
    : '/control';
}

// pre-fill from the initial song data
(function(){
  document.getElementById("link").value   = DEFAULTS.link   || "";
  document.getElementById("title").value  = DEFAULTS.title || "";
  document.getElementById("author").value = DEFAULTS.author || "";
  document.getElementById("key").value    = DEFAULTS.key    || "";
  document.getElementById("tempo").value  = DEFAULTS.tempo  || "";
  document.getElementById("notes").value  = DEFAULTS.notes  || "";
  document.getElementById("text").value   = DEFAULTS.text   || "";
})();

function saveText(ev) {
  ev.preventDefault();
  const st     = document.getElementById("status");
  const link   = document.getElementById("link").value;
  const title  = document.getElementById("title").value;
  const author = document.getElementById("author").value;
  const key    = document.getElementById("key").value;
  const tempo  = document.getElementById("tempo").value;
  const notes  = document.getElementById("notes").value;
  const text   = document.getElementById("text").value;

  // Block format: optional tag line ([zwrotka]/[refren]/[most]/[inna]) then
  // the slide's text; blocks separated by a line of only --- or ===.
  // Multi-line slides survive the round-trip (no more 1 line = 1 slide).
  const SEP = /^\\s*[-=]{3,}\\s*$/;
  const TAG = /^\\s*\\[([^\\]]+)\\]\\s*$/;
  const TYPE = { zwrotka: "verse", refren: "chorus", most: "bridge", inna: "other" };
  const norm = text.replace(/\\r\\n/g, "\\n").replace(/\\r/g, "\\n");
  const lines = norm.split("\\n");
  const slides = [];
  let cur = { tag: "", lns: [] };
  // Skip empty blocks (blank lines around a --- separator produce no slide).
  const push = function() {
    const body = cur.lns.join("\\n").replace(/^\\n+/, "").replace(/\\n+$/, "");
    if (body !== "") slides.push({ text: body, type: cur.tag || "other", order: 0 });
    cur = { tag: "", lns: [] };
  };
  for (const ln of lines) {
    if (SEP.test(ln)) { push(); continue; }
    const t = ln.match(TAG);
    if (t && TYPE[t[1].toLowerCase()]) {
      if (cur.lns.length === 0 && cur.tag === "") cur.tag = TYPE[t[1].toLowerCase()];
      else { push(); cur.tag = TYPE[t[1].toLowerCase()]; }
      continue;
    }
    cur.lns.push(ln);
  }
  push();
  slides.forEach(function(s, idx) { s.order = idx; });

  // The editor's intent is to save exactly what the textarea shows.  (The old
  // code clipped to DEFAULTS.slide_count, silently dropping any block the user
  // added — e.g. splitting one slide into two — and padding with blanks.  The
  // backend's preserve_slide_count is false here, so it honours the list we send.)
  const slidesOut = slides.map(function(s, idx) { s.order = idx; return s; });

  st.textContent = "{{ song_saving }}";
  fetch("/api/songs/" + SONG_ID + "/text", {
    method: "PUT",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({title: title, author: author, link: link, key: key, tempo: tempo, notes: notes, preserve_slide_count: false, slides: slidesOut})
   }).then(function(r) {
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
   }).then(function(d) {
    st.textContent = "{{ lst_saved_song }}".replace("#{id}", String(d.id)).replace("{slides}", String(d.slides));
   }).catch(function(e) {
    st.textContent = "{{ lst_error_generic }}".replace("{message}", e.message);
   });
  return false;
}
</script>
</body>
</html>
"""


@router.get("/song/{song_id}/edit", response_class=HTMLResponse)
def song_edit_page(song_id: int, request: Request) -> HTMLResponse:
    import json

    from ..core.config import get_settings
    from ..core.i18n import t

    lang = get_settings().lang
    sm = request.app.state.sessionmaker
    with sm() as s:
        from ..services import catalog as ct

        row = ct.get_song(s, song_id)
        if row is None:
            return HTMLResponse("<h2>" + t(lang, "song_not_found").format(id=song_id) + "</h2>")
        slides = sorted(row.slides, key=lambda sl: sl.order)
        # Render each slide as a tagged block (same format as the editor),
        # so the textarea round-trips multi-line slides and types.
        full_text = ct.blocks_text(slides)
    defaults = json.dumps(
        {
            "link": row.link or "",
            "title": row.title or "",
            "author": row.author or "",
            "key": row.key or "",
            "tempo": row.tempo or "",
            "notes": row.notes or "",
            "slide_count": len(slides),
            "text": full_text,
        },
        ensure_ascii=False,
    )
    html = _SONG_EDITOR_HTML.replace("__DEFAULTS__", defaults).replace("__SONG_ID__", str(song_id))
    return _page(html, lang)
