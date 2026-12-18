# Holt Geräusche für die Hörspiel-Fassungen von Freesound, nur unter CC0 (gemeinfrei, keine Namensnennung nötig).
# Aufruf:  python3 buecher/geraeusche.py            (alle aus LISTE, vorhandene bleiben)
# Ausgabe: buecher/geraeusche/<name>.ogg (Opus, über ffmpeg aus PATH) und buecher/geraeusche/QUELLEN.md
# Je Name wird gesucht (CC0, beste Bewertung), die Seite des Geräuschs geprüft (Lizenz CC0, Länge im Rahmen)
# und die Vorschau in hoher Qualität geladen. Nur die Python-Standardbibliothek und ffmpeg.
import json
import pathlib
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request

ORDNER = pathlib.Path(__file__).resolve().parent / "geraeusche"
AGENT = "Mozilla/5.0 (book-audio-drama; sound effects)"
CC0 = "creativecommons.org/publicdomain/zero/1.0"

# name: (Suchbegriff oder "#Nummer" eines von Hand gewählten Geräuschs, kürzeste und längste Dauer in Sekunden, Art: "loop" Hintergrund oder "fx" einzelnes Geräusch)
LISTE = {
    "kaminfeuer": ("fireplace crackling", 30, 300, "loop"),
    "standuhr": ("grandfather clock ticking", 20, 200, "loop"),
    "landschaft-voegel": ("countryside birds morning", 30, 300, "loop"),
    "ballsaal-stimmen": ("#480724", 30, 300, "loop"),          # Dinner Party or Restaurant (von Hand gewählt)
    "tuer-auf": ("wooden door open", 1, 6, "fx"),
    "tuer-zu": ("wooden door close", 1, 5, "fx"),
    "klopfen": ("door knock", 1, 5, "fx"),
    "schritte-holz": ("footsteps wooden floor", 2, 10, "fx"),
    "kutsche": ("horse carriage", 5, 40, "fx"),
    "teetasse": ("tea cup saucer", 1, 6, "fx"),
    "zeitung": ("newspaper rustle", 1, 6, "fx"),
    "lachen-gruppe": ("#764074", 2, 10, "fx"),                 # Sparse Chatter And Laughter (von Hand gewählt)
    "brief": ("paper rustle", 1, 5, "fx"),
    "seufzer-frau": ("woman sigh", 1, 4, "fx"),
    "husten": ("woman cough", 1, 3, "fx"),
    # Hintergründe je Schauplatz (TaleTyper)
    "regen-fenster": ("#483114", 30, 300, "loop"),        # By the window rain
    "strasse-pferde": ("horse carriage cobblestones street", 20, 300, "loop"),
        "nebelhorn": ("#795709", 10, 300, "loop"),            # Fog horn as heard from shore
    "fluss-wasser": ("water lapping boat", 20, 300, "loop"),
    "zug-fahrt": ("#438769", 20, 300, "loop"),            # Steam Train Int Ambience
    "bahnhof-dampf": ("steam locomotive station", 15, 300, "loop"),
    "wind": ("wind countryside", 30, 300, "loop"),
    "bach": ("stream brook", 30, 300, "loop"),
    "gasthaus": ("tavern ambience", 30, 300, "loop"),
    "kutsche-fahrt": ("horse carriage ride", 20, 300, "loop"),
    "hund-heulen": ("#479618", 2, 40, "fx"),                # Hound Dog Baying and Howling (von Hand gewählt, Hound of the Baskervilles)
}

def holen(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    for versuch in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r: return r.read()
        except Exception:
            if versuch == 3: raise
            time.sleep(5 * (versuch + 1))

def suchen(begriff):
    q = urllib.parse.urlencode({"q": begriff, "f": 'license:"Creative Commons 0"', "s": "Rating (highest first)"})
    html = holen(f"https://freesound.org/search/?{q}").decode("utf-8", "replace")
    return list(dict.fromkeys(re.findall(r'/people/[^/"]+/sounds/\d+/', html)))

def pruefen(pfad, kurz, lang):
    html = holen("https://freesound.org" + pfad).decode("utf-8", "replace"); time.sleep(1)
    if CC0 not in html: return None
    dauer = re.search(r'data-duration="([\d.]+)"', html)
    vorschau = re.search(r'https://cdn\.freesound\.org/previews/[^"]+-hq\.mp3', html)
    titel = re.search(r"<title>Freesound - (.+?) by (.+?)</title>", html)
    if not (dauer and vorschau and titel) or not kurz <= float(dauer.group(1)) <= lang: return None
    echt = re.search(r'/people/[^/"]+/sounds/\d+/', html)
    return {"url": "https://freesound.org" + (echt.group(0) if echt else pfad), "vorschau": vorschau.group(0), "titel": titel.group(1), "von": titel.group(2), "dauer": float(dauer.group(1))}

def main():
    ff = shutil.which("ffmpeg") or SystemExit("ffmpeg fehlt im PATH")
    ORDNER.mkdir(exist_ok=True)
    liste = ORDNER / "quellen.json"
    quellen = json.loads(liste.read_text(encoding="utf-8")) if liste.exists() else {}
    for name, (begriff, kurz, lang, art) in LISTE.items():
        ziel = ORDNER / f"{name}.ogg"
        if ziel.exists() and name in quellen: continue
        treffer = None
        for pfad in ([f"/s/{begriff[1:]}/"] if begriff.startswith("#") else suchen(begriff)[:12]):
            treffer = pruefen(pfad, kurz, lang)
            if treffer: break
        if not treffer: print(f"{name}: nichts Passendes unter CC0 gefunden"); continue
        roh = holen(treffer["vorschau"])
        kanal = "2" if art == "loop" else "1"
        subprocess.run([ff, "-v", "error", "-i", "-", "-ac", kanal, "-c:a", "libopus", "-b:a", "48k" if art == "loop" else "32k", "-y", str(ziel)],
                       input=roh, check=True)
        quellen[name] = {**treffer, "art": art, "suche": begriff, "lizenz": "CC0 1.0 (https://creativecommons.org/publicdomain/zero/1.0/)"}
        print(f"{name}: {treffer['titel']} von {treffer['von']}, {treffer['dauer']:.0f} s")
    liste.write_text(json.dumps(quellen, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    z = ["# Geräusche der Hörspiel-Fassungen", "", "Alle von Freesound unter CC0 1.0 (gemeinfrei). Namensnennung ist nicht nötig, steht hier trotzdem.",
         "Erzeugt von `buecher/geraeusche.py`; die Dateien sind die Vorschauen in hoher Qualität, als Opus neu kodiert.", ""]
    for name, q in sorted(quellen.items()):
        z.append(f"- `{name}.ogg`: [{q['titel']}]({q['url']}) von {q['von']}, {q['dauer']:.0f} s, {q['lizenz']}")
    (ORDNER / "QUELLEN.md").write_text("\n".join(z) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()
