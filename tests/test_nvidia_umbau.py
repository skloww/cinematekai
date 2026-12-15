"""Test der NVIDIA-Nachbesserungen: Schluessel-Regel, Rueckfall fuer den Kurator,
Antwortbudget des Rueckfalls, Stille-Grenze im Chat-Strom, NVIDIA-Eintrag."""
import os
import sys
import tempfile

ordner = tempfile.mkdtemp(prefix="nvtest-")
os.environ["CINEMATEKAI_DATA"] = ordner
os.environ["CINEMATEKAI_CONFIG"] = os.path.join(ordner, "keine.yaml")
os.environ["ANONYMIZED_TELEMETRY"] = "False"
BACKEND = os.environ.get("CINEMATEKAI_TEST_BACKEND") or os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "backend")
sys.path.insert(0, BACKEND)

import anbieter  # noqa: E402
import llm_client  # noqa: E402
import settings  # noqa: E402

fehler = []


def pruefe(ok, text):
    print(("  ok    " if ok else "  FEHLER ") + text)
    if not ok:
        fehler.append(text)


NV = "https://integrate.api.nvidia.com/v1"
SCHLUESSEL = "nvapi-test-0123456789abcdefWXYZ"

print("[NVIDIA-Eintrag]")
p = anbieter.preset("nvidia")
pruefe(p and p["url"] == NV and p["chat"] and not p["einbettung"], "Preset nvidia vorhanden, nur Chat")

print("[Schluessel-Regel]")
settings.speichern("llm", {"provider": "custom", "url": NV, "api_key": SCHLUESSEL, "model": "m"})
settings.speichern("llm", {"provider": "nvidia", "url": NV})
pruefe(settings.get("llm")["api_key"] == SCHLUESSEL, "custom -> nvidia mit gleicher Adresse behaelt den Schluessel")
settings.speichern("llm", {"provider": "nvidia", "url": ""})
pruefe(settings.get("llm")["api_key"] == SCHLUESSEL, "Adresse leer (= Preset-Adresse, dieselbe) behaelt den Schluessel")
settings.speichern("llm", {"provider": "openai", "url": ""})
pruefe(settings.get("llm")["api_key"] == "", "nvidia -> openai (andere Adresse) verwirft den Schluessel")
settings.speichern("llm", {"provider": "custom", "url": NV, "api_key": SCHLUESSEL})
settings.speichern("llm", {"provider": "custom", "url": "https://boese.example/v1"})
pruefe(settings.get("llm")["api_key"] == "", "andere Adresse beim selben Anbieter verwirft den Schluessel")

print("[Rueckfall fuer den Kurator]")
settings.speichern("llm", {"provider": "nvidia", "url": NV, "api_key": SCHLUESSEL,
                           "model": "nvidia/nemotron", "context_tokens": 65536})
settings.speichern("llm_fallback", {"provider": "ollama", "url": "http://ollama:11434",
                                    "model": "hermes3", "context_tokens": 8192})
pruefe(llm_client.rueckfall_grosser_kontext() is False, "Hermes3 (8K) gilt nicht als grosser Rueckfall")
settings.speichern("llm_fallback", {"provider": "arliai", "url": "https://api.arliai.com/v1",
                                    "api_key": "arli-0123456789abcdef", "model": "DeepSeek",
                                    "context_tokens": 32768})
pruefe(llm_client.rueckfall_grosser_kontext() is True, "ArliAI (32K) gilt als grosser Rueckfall")

print("[Antwortbudget des Rueckfalls]")
aufrufe = []
original = llm_client._complete_mit


def nachgestellt(v, a, model, messages, **kw):
    aufrufe.append((v.anbieter, kw["max_tokens"]))
    if v.anbieter == "nvidia":
        raise TimeoutError("504 nachgestellt")
    return "{}"


llm_client._complete_mit = nachgestellt
llm_client.complete([{"role": "user", "content": "x"}], max_tokens=51223, allow_fallback=True)
pruefe(aufrufe == [("nvidia", 51223), ("arliai", 16384)],
       f"Hauptmodell mit 51223, Rueckfall auf 16384 begrenzt ({aufrufe})")
aufrufe.clear()
try:
    llm_client.complete([{"role": "user", "content": "x"}], max_tokens=51223, allow_fallback=False)
    pruefe(False, "ohne Rueckfall haette der Fehler durchkommen muessen")
except TimeoutError:
    pruefe(aufrufe == [("nvidia", 51223)], "allow_fallback=False: kein Rueckfall")
llm_client._complete_mit = original

print("[Stille-Grenze im Chat-Strom]")
gesehen = []


def strom_nachgestellt(v, a, model, messages, **kw):
    gesehen.append((v.anbieter, kw["read_timeout"]))
    return iter(["Hallo"])


llm_client._stream_mit = strom_nachgestellt
list(llm_client.stream([{"role": "user", "content": "x"}], read_timeout=480.0))
pruefe(gesehen[-1] == ("nvidia", 150.0), f"mit Rueckfall: Hauptmodell nach 150 s Stille ({gesehen[-1]})")
settings.speichern("llm_fallback", {"provider": ""})
list(llm_client.stream([{"role": "user", "content": "x"}], read_timeout=480.0))
pruefe(gesehen[-1] == ("nvidia", 480.0), f"ohne Rueckfall: volle Wartezeit ({gesehen[-1]})")

print("[Keine Namen in Prompts]")
for datei in ("curator.py", "missing.py"):
    text = open(os.path.join(BACKEND, datei), encoding="utf-8").read()
    pruefe("user.display_name or user.jellyfin_username" not in text and 'name = "Nutzer"' in text,
           f"{datei}: neutraler Name im Prompt")

print(f"\n{len(fehler)} Fehler")
sys.exit(1 if fehler else 0)
