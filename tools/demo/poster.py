"""Typografische Poster und Hintergrundbilder fuer die erfundene Bibliothek.

Keine fremden Bilder: Jedes Poster ist Schrift auf einem Farbverlauf mit einem
einfachen geometrischen Motiv, gerendert mit den Schriften, die CinematekAI
selbst mitbringt (frontend/static/fonts, SIL Open Font License). Gerendert
wird einmal mit Edge/Chrome headless; die PNGs landen in einem
Zwischenspeicher und werden beim naechsten Start wiederverwendet.

    python poster.py [de|en]     # nur rendern (zum Ansehen: Ordner wird ausgegeben)
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

HIER = Path(__file__).resolve().parent
REPO = HIER.parent.parent
SCHRIFTEN = REPO / "frontend" / "static" / "fonts"
VERSION = "3"
POSTER = (500, 750)
HINTERGRUND = (1280, 720)

SEITE = r"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face{font-family:Corm;font-weight:600;src:url(cormorant-garamond-600-latin.woff2) format('woff2')}
@font-face{font-family:Corm;font-weight:600;src:url(cormorant-garamond-600-latin-ext.woff2) format('woff2');unicode-range:U+0100-024F,U+1E00-1EFF}
@font-face{font-family:Corm;font-weight:500;src:url(cormorant-garamond-500-latin.woff2) format('woff2')}
@font-face{font-family:Sans;font-weight:500;src:url(dm-sans-500-latin.woff2) format('woff2')}
@font-face{font-family:Sans;font-weight:400;src:url(dm-sans-400-latin.woff2) format('woff2')}
html,body{margin:0;background:#000}
#b{position:relative;overflow:hidden}
.motiv{position:absolute;inset:0}
.korn{position:absolute;inset:0;opacity:.18;mix-blend-mode:overlay;
 background-image:repeating-linear-gradient(0deg,rgba(255,255,255,.06) 0 1px,transparent 1px 3px),
 repeating-linear-gradient(90deg,rgba(0,0,0,.08) 0 1px,transparent 1px 4px)}
.text{position:absolute;left:8%;right:8%;bottom:9%;color:#f4ecdf}
.oben{position:absolute;left:8%;right:8%;top:6.5%;font:500 15px/1 Sans;letter-spacing:.32em;
 text-transform:uppercase;color:rgba(244,236,223,.72)}
h1{margin:0 0 18px;font:600 58px/1.02 Corm;letter-spacing:.005em;text-wrap:balance;hyphens:auto}
.unten{font:400 15px/1.4 Sans;letter-spacing:.18em;text-transform:uppercase;color:rgba(244,236,223,.7)}
.linie{width:56px;height:2px;background:#d6b26e;margin:0 0 18px}
</style></head><body><div id="b"></div><script>
function rnd(seed){let s=seed>>>0;return()=>{s=(s*1664525+1013904223)>>>0;return s/4294967296}}
function hex(h,f){const n=parseInt(h,16);let r=(n>>16)&255,g=(n>>8)&255,b=n&255;
 r=Math.round(Math.min(255,r*f));g=Math.round(Math.min(255,g*f));b=Math.round(Math.min(255,b*f));
 return `rgb(${r},${g},${b})`}
function motiv(d,w,h){const r=rnd(d.nr*7919+13),art=d.nr%5;let s='';
 const hell=hex(d.farbe,1.9),mittel=hex(d.farbe,1.35);
 if(art===0){for(let i=0;i<7;i++){const rr=(0.12+i*0.09)*Math.max(w,h);
   s+=`<circle cx="${w*0.62}" cy="${h*0.38}" r="${rr}" fill="none" stroke="${hell}" stroke-opacity="${0.34-i*0.04}" stroke-width="${1.5+i*0.4}"/>`}
   s+=`<circle cx="${w*0.62}" cy="${h*0.38}" r="${0.07*Math.max(w,h)}" fill="#d6b26e" fill-opacity=".85"/>`}
 else if(art===1){for(let i=0;i<14;i++){const y=h*(0.08+i*0.045);
   s+=`<line x1="0" y1="${y+r()*20}" x2="${w}" y2="${y-40+r()*20}" stroke="${hell}" stroke-opacity="${0.08+r()*0.25}" stroke-width="${1+r()*3}"/>`}}
 else if(art===2){for(let i=0;i<60;i++){s+=`<circle cx="${r()*w}" cy="${r()*h*0.72}" r="${0.6+r()*2.4}" fill="#f4ecdf" fill-opacity="${0.25+r()*0.7}"/>`}
   s+=`<path d="M0 ${h*0.66} Q ${w*0.35} ${h*0.54} ${w*0.6} ${h*0.62} T ${w} ${h*0.58} V ${h} H 0 Z" fill="${mittel}" fill-opacity=".55"/>`}
 else if(art===3){const n=5;for(let i=0;i<n;i++){const x=w*(0.15+i*0.18),hh=h*(0.25+r()*0.35);
   s+=`<rect x="${x}" y="${h*0.62-hh}" width="${w*0.11}" height="${hh}" fill="${hell}" fill-opacity="${0.12+r()*0.2}"/>`}
   s+=`<rect x="0" y="${h*0.62}" width="${w}" height="2" fill="#d6b26e" fill-opacity=".7"/>`}
 else{s+=`<polygon points="${w*0.5},${h*0.08} ${w*0.92},${h*0.62} ${w*0.08},${h*0.62}" fill="none" stroke="${hell}" stroke-opacity=".45" stroke-width="2"/>`;
   s+=`<polygon points="${w*0.5},${h*0.2} ${w*0.78},${h*0.56} ${w*0.22},${h*0.56}" fill="${mittel}" fill-opacity=".35"/>`}
 return `<svg class="motiv" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}">${s}</svg>`}
async function zeichne(d){const b=document.getElementById('b');const w=d.w,h=d.h;
 b.style.width=w+'px';b.style.height=h+'px';
 b.style.background=`radial-gradient(120% 90% at 70% 25%, ${hex(d.farbe,1.25)} 0%, ${hex(d.farbe,0.75)} 45%, ${hex(d.farbe,0.28)} 100%)`;
 let html=motiv(d,w,h)+'<div class="korn"></div>';
 if(d.art==='poster'){html+=`<div class="oben">${d.oben}</div><div class="text"><div class="linie"></div><h1 lang="${d.sprache}">${d.titel}</h1><div class="unten">${d.unten}</div></div>`}
 b.innerHTML=html;
 if(d.art==='poster'){const h1=b.querySelector('h1');let g=58;while(h1.scrollHeight>h*0.42&&g>30){g-=2;h1.style.fontSize=g+'px'}}
 await document.fonts.ready;return true}
</script></body></html>"""


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def auftraege(sprache: str) -> list[dict]:
    import katalog
    out = []
    oben_film = "Ein Film von" if sprache == "de" else "A film by"
    for f in katalog.FILME:
        titel = f[sprache]
        out.append({"nr": f["nr"], "farbe": f["farbe"], "titel": _esc(titel), "sprache": sprache,
                    "oben": _esc(f"{oben_film} {f['regie']}"), "unten": f"{f['jahr']}", "art": "poster"})
    for s in katalog.SERIEN:
        staffeln = len(s["staffeln"])
        unten = (f"{s['jahr']} · {staffeln} Staffel{'n' if staffeln > 1 else ''}" if sprache == "de"
                 else f"{s['jahr']} · {staffeln} season{'s' if staffeln > 1 else ''}")
        out.append({"nr": s["nr"], "farbe": s["farbe"], "titel": _esc(s[sprache]), "sprache": sprache,
                    "oben": "Serie" if sprache == "de" else "Series", "unten": unten, "art": "poster"})
    return out


def rendern(sprache: str, ziel: Path | None = None) -> Path:
    """Rendert alle Poster und Hintergruende (falls noch nicht im Zwischenspeicher)
    und gibt den Ordner zurueck: poster-<nr>.png, hintergrund-<nr>.png."""
    jobs = auftraege(sprache)
    schluessel = hashlib.sha256(json.dumps([VERSION, jobs], sort_keys=True).encode()).hexdigest()[:16]
    ziel = ziel or Path(tempfile.gettempdir()) / f"cinematekai-demo-poster-{sprache}-{schluessel}"
    fertig = ziel / "fertig.txt"
    if fertig.exists():
        return ziel
    ziel.mkdir(parents=True, exist_ok=True)
    for p in SCHRIFTEN.glob("*.woff2"):
        shutil.copy(p, ziel / p.name)
    (ziel / "seite.html").write_text(SEITE, encoding="utf-8")

    from cdp import Browser
    b = Browser(port=9342)
    try:
        b.groesse(1400, 900)
        b.gehe((ziel / "seite.html").resolve().as_uri(), warten=0.3)
        for job in jobs:
            for art, (w, h) in (("poster", POSTER), ("hintergrund", HINTERGRUND)):
                d = dict(job, art=art, w=w, h=h)
                b.js(f"zeichne({json.dumps(d, ensure_ascii=False)})")
                b.bild(ziel / f"{art}-{job['nr']}.png", clip={"x": 0, "y": 0, "width": w, "height": h})
    finally:
        b.schliessen()
    fertig.write_text("ok", encoding="utf-8")
    return ziel


if __name__ == "__main__":
    sys.path.insert(0, str(HIER))
    print(rendern(sys.argv[1] if len(sys.argv) > 1 else "de"))
