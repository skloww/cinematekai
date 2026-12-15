"""Nachgestelltes Sprachmodell fuer die Aufgaben "kurator" und "begruendung" (Demo)."""
import json
import re

_EN = "Antworte ausschliesslich auf ENGLISCH"


def _inhalt(messages, rolle):
    for m in messages or []:
        if m.get("role") == rolle:
            return m.get("content") or ""
    return ""


def _key(s):
    # identisch zu curator._title_key (curator.py:351-353)
    s = re.sub(r"\(\d{4}\)", " ", (s or "").lower())
    return " ".join(re.sub(r"[^\w]+", " ", s).split())


def aufgabe(messages):
    sys_, usr = _inhalt(messages, "system"), _inhalt(messages, "user")
    if (sys_.startswith("Du bist der Filmkurator von CinematekAI")
            and "UNGESEHENE FILME IN DER SAMMLUNG (Nr | Titel" in usr
            and '"film_des_tages"' in usr):
        return "kurator"
    if (sys_.startswith("Du bist ein freundlicher Film-Kurator.")
            and usr.startswith("Profil des Nutzers:\n")
            and "\nDer Titel:\n- " in usr and "\nAußerdem im Angebot:" in usr):
        return "begruendung"
    return None


# ---------------------------------------------------------------- kurator
_RE_KAND = re.compile(r"^(\d+) \| (.+?)(?: \| (.*))?$")
_RE_JAHR = re.compile(r"^(.*) \((\d{3,4})\)$")
_RE_GESPERRT = re.compile(r"(?m)^Film des Tages der letzten Tage \(nicht wiederholen\): (.+)$")
_RE_FAV = re.compile(r"(?m)^Lieblingsfilme \(Herz = mag ich, neueste zuerst\)"
                     r"(?: \[\d+ insgesamt\])?: (.+)$")
_RE_ZULETZT = re.compile(r"(?m)^Zuletzt gesehene Filme \(neueste zuerst\): (.+)$")
_RE_HEUTE = re.compile(r"(?m)^Heute: \w+, (\d{2})\.(\d{2})\.(\d{4})$")


def _kandidaten(usr):
    teil = usr.split("UNGESEHENE FILME IN DER SAMMLUNG", 1)[1]
    teil = teil.split("\n", 1)[1] if "\n" in teil else ""      # Legende weg
    teil = teil.split("\n\nAUFGABE\n", 1)[0]
    out = []
    for zeile in teil.split("\n"):
        if zeile.startswith("    "):
            if out:
                out[-1]["plot"] = zeile.strip()
            continue
        m = _RE_KAND.match(zeile)
        if not m:
            continue
        label = m.group(2).strip()
        mj = _RE_JAHR.match(label)
        k = {"nr": int(m.group(1)), "label": label,
             "name": mj.group(1) if mj else label, "genres": [], "regie": "", "plot": ""}
        for f in (m.group(3) or "").split(" | "):
            if f.startswith("Regie: "):
                k["regie"] = f[7:]
            elif (f and not f.startswith(("TMDB ", "Fans von: "))
                  and not re.fullmatch(r"\d+ min", f) and not k["genres"]):
                k["genres"] = [g.strip() for g in f.split(",") if g.strip()]
        out.append(k)
    return out


def _liste(rx, usr):
    m = rx.search(usr)
    if not m:
        return []
    return [re.sub(r" \(\d{4}\)$", "", re.sub(r" ★\d+/5$", "", t.strip()))
            for t in m.group(1).split("; ") if t.strip()]


def _g(k, en):
    g = k["genres"][:2]
    if not g:
        return "a story with its own pull" if en else "eine Geschichte mit eigenem Sog"
    return (" and " if en else " und ").join(g)


def _grund(rolle, k, fav, en):
    n, g = k["name"], _g(k, en)
    r = (f", directed by {k['regie']}" if en else f", inszeniert von {k['regie']}") if k["regie"] else ""
    if en:
        if rolle == "fod":
            return (f"{n} is your film tonight: {g}{r}, with a tone that carries the whole evening. "
                    + (f"If you liked “{fav}”, you will feel at home here." if fav
                       else "A safe bet you can genuinely look forward to."))
        if rolle == "them":
            return f"{n} brings a different mood: {g} at its own pace, for an evening when you want a change."
        if rolle == "aus":
            return f"{n} sits outside your usual genres, but {g} handled this carefully could surprise you."
        return f"{n}: {g}, well made and close to what you usually enjoy."
    if rolle == "fod":
        return (f"{n} ist heute dein Film: {g}{r}, mit einem Ton, der den ganzen Abend trägt. "
                + (f"Wenn dir „{fav}“ gefallen hat, fühlst du dich hier schnell zu Hause." if fav
                   else "Ein Abend, auf den du dich wirklich freuen kannst."))
    if rolle == "them":
        return f"{n} schlägt eine andere Stimmung an: {g} in eigenem Tempo, für einen Abend, an dem du Abwechslung suchst."
    if rolle == "aus":
        return f"{n} liegt abseits deiner üblichen Genres, aber {g} mit dieser Sorgfalt könnte dich überraschen."
    return f"{n}: {g}, sorgfältig gemacht und nah an dem, was du sonst gern schaust."


def _kurator(sys_, usr):
    en = _EN in sys_
    gesperrt = {_key(t) for t in _liste(_RE_GESPERRT, usr)}
    frei = [k for k in _kandidaten(usr) if _key(k["label"]) and _key(k["label"]) not in gesperrt]
    if not frei:
        return "{}"            # -> curator: kein_json -> mechanische Auswahl
    favs = _liste(_RE_FAV, usr) or _liste(_RE_ZULETZT, usr)
    fav = favs[0] if favs else ""
    h = _RE_HEUTE.search(usr)
    off = (int(h.group(1)) % min(3, len(frei))) if h else 0
    fod = frei.pop(off)
    them, gs = [], {(fod["genres"] or [""])[0]}
    for k in list(frei):
        if len(them) == 3:
            break
        if (k["genres"] or [""])[0] not in gs:
            them.append(k); gs.add((k["genres"] or [""])[0]); frei.remove(k)
    while len(them) < 3 and frei:
        them.append(frei.pop(0))
    belegt = set(fod["genres"]).union(*[set(k["genres"]) for k in them])
    aus = next((k for k in frei if k["genres"] and not set(k["genres"]) & belegt),
               frei[-1] if frei else None)
    if aus:
        frei.remove(aus)
    e = lambda rolle, k: {"nr": k["nr"], "titel": k["name"], "grund": _grund(rolle, k, fav, en)}
    data = {"film_des_tages": e("fod", fod),
            "thematisch": [e("them", k) for k in them],
            "ausreisser": e("aus", aus) if aus else None,
            "rangliste": [e("rang", k) for k in frei[:10]]}
    return json.dumps(data, ensure_ascii=False)


# ---------------------------------------------------------------- begruendung
_RE_TITEL = re.compile(r"\nDer Titel:\n- ([^\n]+) \(([^()\n]*)\) — Genre: ([^\n]*)\n")


def _begruendung(sys_, usr):
    en = _EN in sys_
    m = _RE_TITEL.search(usr)
    name = m.group(1).strip() if m else ("This film" if en else "Dieser Film")
    genres = [g.strip() for g in (m.group(3) if m else "").split(",") if g.strip()]
    profil = usr.split("Profil des Nutzers:\n", 1)[1].split("\n\nDer Titel:\n", 1)[0]

    def zeile(p):
        mm = re.search(rf"(?m)^{re.escape(p)}: (.+)$", profil)
        return [x.strip() for x in mm.group(1).split(", ") if x.strip()] if mm else []

    lieb = zeile("Lieblings-Genres")
    regie = zeile("Bevorzugte Regisseure")
    fav = (zeile("Favoriten") or zeile("Zuletzt gesehen") or [""])[0]
    treffer = [g for g in genres if g in lieb]
    if en:
        s1 = (f"{name} suits you because you clearly enjoy {treffer[0]}, and this film delivers it with real care."
              if treffer else
              (f"{name} suits you: {genres[0]} told with patience and a clear tone, without cheap effects."
               if genres else f"{name} suits you because it tells its story with patience and a clear tone."))
        s2 = (f"If you liked “{fav}”, you will recognise the same atmosphere here." if fav
              else (f"Your interest in {regie[0]} also shows you value a strong directorial hand." if regie
                    else "It is an honest pick rather than an obvious one."))
    else:
        s1 = (f"{name} passt zu dir, weil du {treffer[0]} magst und der Film genau das mit Sorgfalt liefert."
              if treffer else
              (f"{name} passt zu dir: {genres[0]} mit Ruhe und klarem Ton, ohne billige Effekte."
               if genres else f"{name} passt zu dir, weil er seine Geschichte mit Geduld und klarem Ton erzählt."))
        s2 = (f"Wer „{fav}“ mochte, findet hier eine verwandte Atmosphäre." if fav
              else (f"Deine Vorliebe für {regie[0]} zeigt, dass dir eine klare Handschrift wichtig ist." if regie
                    else "Eine ehrliche Wahl statt einer naheliegenden."))
    text = f"{s1} {s2}"
    if len(text) > 400:
        text = s1 if len(s1) <= 400 else s1[:390].rsplit(" ", 1)[0] + "."
    return text


def antwort(messages):
    sys_, usr = _inhalt(messages, "system"), _inhalt(messages, "user")
    a = aufgabe(messages)
    if a == "kurator":
        return _kurator(sys_, usr)
    if a == "begruendung":
        return _begruendung(sys_, usr)
    return None
