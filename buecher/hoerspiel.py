# Macht aus einem Buch und seinem Hörspiel-Skript (buecher/hoerspiel/<id>.json) eine Hörspiel-Fassung: je Satz eine
# Datei mit Erzählerin, Figurenstimmen mit Emotion und Geräuschen; dazu je Kapitel die Atmosphäre für die Seite.
# Der getippte Text bleibt der Romantext; die Dateien liegen dort, wo die Seite sie sucht (buecher/ton/<id>/).
#
# Aufruf (Python mit numpy und kokoro, ffmpeg mit libopus im PATH):
#   python buecher/hoerspiel.py austen-pride               alle Kapitel, die das Skript beschreibt
#   python buecher/hoerspiel.py austen-pride --probe 10    nur die ersten 10 Sätze (zum Anhören)
#   python buecher/hoerspiel.py austen-pride --pruefen     nichts sprechen: zeigen, welche Rede-Stelle wer spricht
# Emotionen: Kokoro kennt keine Gefühlssteuerung; das Skript übersetzt jedes Gefühl in Tempo, Tonhöhe und Lautstärke.
# Ein Modell mit echter Gefühlssteuerung (Qwen3-TTS, Chatterbox) kann später denselben Ablauf übernehmen (Motor-Klasse).
import json
import pathlib
import subprocess
import sys

import numpy as np

import vertonen as V

ORDNER = pathlib.Path(__file__).resolve().parent
SR = V.SR

def rolle_der_rede(text, a, skript):
    """Figur und Gefühl einer Rede-Stelle, die bei text[a] beginnt: der längste passende Anfang aus dem Skript."""
    rest = text[a:]
    treffer = [r for r in skript if rest.startswith(r[0])]
    return max(treffer, key=lambda r: len(r[0]))[1:] if treffer else None

def lade_fx(name, ff):
    datei = ORDNER / "geraeusche" / f"{name}.ogg"
    r = subprocess.run([ff, "-v", "error", "-i", str(datei), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True)
    a = np.frombuffer(r.stdout, np.float32)
    a = a[: SR * 4]                                          # einzelne Geräusche höchstens 4 s
    fade = min(len(a), SR // 5)
    if fade: a = a.copy(); a[-fade:] *= np.linspace(1, 0, fade)
    return a / max(1e-3, float(np.abs(a).max())) * 0.5

def main():
    arg = sys.argv[1:]
    opt = lambda n, d=None: arg[arg.index(n) + 1] if n in arg else d
    bid = arg[0]
    buch = json.loads((ORDNER / f"{bid}.json").read_text(encoding="utf-8"))
    skript = json.loads((ORDNER / "hoerspiel" / f"{bid}.json").read_text(encoding="utf-8"))
    besetzung, gefuehle = skript["besetzung"], skript["gefuehle"]
    probe, nur_pruefen = int(opt("--probe", 0)), "--pruefen" in arg
    ff = None if nur_pruefen else V.ffmpeg_pfad(opt("--ffmpeg"))
    grenzen = json.loads(subprocess.run(["node", str(ORDNER / "saetze.js"), str(ORDNER / f"{bid}.json")], capture_output=True, check=True, text=True).stdout)
    ziel = ORDNER / "ton" / bid; ziel.mkdir(parents=True, exist_ok=True)
    idx_datei = ziel / "index.json"
    idx = json.loads(idx_datei.read_text(encoding="utf-8")) if idx_datei.exists() else {}
    dateien = idx.get("saetze", {})
    motor = None if nur_pruefen else V.Kokoro()
    fx_cache, offen, n, neu, fehlt = {}, None, 0, 0, []
    for g in grenzen:
        kap = skript["kapitel"].get(str(g["k"]))
        if not kap: continue
        text = buch["kapitel"][g["k"]]["abschnitte"][g["a"]]
        if g["a"] == 0: offen = None
        L, ende_drin = V.laeufe(text, offen is not None)
        rollen = {}
        for j, (rede, a, b) in enumerate(L):
            if not rede: continue
            r = rolle_der_rede(text, a, kap["rede"]) or (offen if j == 0 and a == 0 else None)
            if not r: fehlt.append(f"Kapitel {g['k'] + 1}, Abschnitt {g['a']}: \"{text[a:a + 50]}\""); r = ("erzaehlerin", "neutral")
            rollen[j] = r
        offen = rollen.get(len(L) - 1) if ende_drin and L and L[-1][0] else None
        for von, bis in g["s"]:
            n += 1
            if probe and n > probe: break
            satz = text[von:bis]
            stuecke = []
            for j, (rede, a, b) in enumerate(L):
                a2, b2 = max(a, von), min(b, bis)
                t = text[a2:b2].strip(" ,;:-") if a2 < b2 else ""
                if not t or not any(c.isalnum() for c in t): continue
                wer, gef = rollen[j] if rede else ("erzaehlerin", "neutral")
                if stuecke and stuecke[-1][0] == (wer, gef): stuecke[-1] = ((wer, gef), stuecke[-1][1] + " " + t)
                else: stuecke.append(((wer, gef), t))
            if nur_pruefen:
                if any(w != "erzaehlerin" for (w, _), _ in stuecke): print(" | ".join(f"{w}/{e}: {t[:40]}" for (w, e), t in stuecke))
                continue
            key = V.schluessel_schnell(satz)
            datei = ziel / f"{key}.ogg"
            if datei.exists() and idx.get("hoerspiel"): dateien[key] = datei.name; continue
            fx = next((v for k, v in kap.get("fx", {}).items() if satz.startswith(k)), None)
            stille = np.zeros(int(SR * V.PAUSE), np.float32)
            teile = []
            for (wer, gef), t in stuecke:
                c, e = besetzung[wer], gefuehle[gef]
                a, sr = motor.sprich(c["stimme"], t, c["tempo"] * e["tempo"])
                a = V.ffmpeg(ff, a, sr, V.filter_kette(sr, c["hoehe"] * e["hoehe"]))
                a = a / max(1e-3, float(np.abs(a).max())) * 0.8 * 10 ** (e["laut"] / 20)
                if teile: teile.append(stille)
                teile.append(a)
            if not teile: continue
            sprache = np.concatenate(teile)
            if fx:
                name, wann = (fx.split("@") + ["vor"])[:2]
                if name not in fx_cache: fx_cache[name] = lade_fx(name, ff)
                f = fx_cache[name]
                if wann == "nach": sprache = np.concatenate([sprache, np.zeros(int(SR * 0.2), np.float32), f])
                else:                                         # Geräusch zuerst, die Stimme setzt ein, während es ausklingt
                    start = max(0, len(f) - int(SR * 0.6))
                    mix = np.zeros(max(len(f), start + len(sprache)), np.float32)
                    mix[: len(f)] += f; mix[start:start + len(sprache)] += sprache; sprache = mix
            sprache = np.clip(sprache, -0.98, 0.98)
            halb = datei.with_name(datei.stem + ".tmp.ogg")
            V.ffmpeg(ff, sprache, SR, "anull", halb); halb.replace(datei)
            dateien[key] = datei.name; neu += 1
            if neu % 25 == 0: print(f"{neu} Sätze gesprochen", flush=True)
        if probe and n > probe: break
    if fehlt:
        print("Rede-Stellen ohne Eintrag im Skript (gesprochen von der Erzählerin):"); [print("  " + f) for f in fehlt]
    if nur_pruefen: return
    atmo = {k: v["atmo"] for k, v in skript["kapitel"].items() if v.get("atmo")}
    besetzt = {w: c["stimme"] for w, c in besetzung.items()}
    idx_datei.write_text(json.dumps({"hoerspiel": True, "stimmen": besetzt, "atmo": atmo, "saetze": dateien}, ensure_ascii=False) + "\n", encoding="utf-8")
    liste = ORDNER / "index.json"
    eintraege = json.loads(liste.read_text(encoding="utf-8"))
    for e in eintraege:
        if e["id"] == bid: e["ton"] = len(dateien); e["hoerspiel"] = True
    liste.write_text(json.dumps(eintraege, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{bid}: {neu} neu, {len(dateien)} Sätze als Hörspiel, {sum(f.stat().st_size for f in ziel.glob('*.ogg')) / 1e6:.1f} MB")

if __name__ == "__main__":
    main()
