# TaleTyper

Zehn-Finger-Schreiben als Hörspiel: Man hört einen Abschnitt aus einem gemeinfreien Roman und tippt ihn ab.
Wer den Abschnitt schafft, hört den nächsten.

**Online:** https://mendeltem.github.io/taletyper/

- Bücher: *Pride and Prejudice* / *Stolz und Vorurteil* (Jane Austen) und *The Adventures of Sherlock Holmes* / *Die Abenteuer des Sherlock Holmes* (Arthur Conan Doyle), jeweils Englisch und Deutsch
- jede Rede mit der Stimme ihrer Figur, dazu Geräusche und Bilder je Ort
- Herzen als Fehler-Toleranz, zehn Stufen von Kleinbuchstaben bis zu allen Satzzeichen
- „Fehler üben“: kurze Übung mit Wörtern aus dem Buch, die die zuletzt oft falsch getippten Tasten enthalten
- Neu beim Zehn-Finger-Schreiben? Erst die Tasten lernen im [Tastatur-Trainer](https://mendeltem.github.io/defy-tipptrainer/klassisch/)

Der Fortschritt bleibt nur im eigenen Browser (localStorage).

## Lokal starten

```
python3 -m http.server 8000
```

dann http://localhost:8000/ öffnen. Die Bücher und Aufnahmen brauchen einen Webserver, `file://` reicht nicht.

## Inhalt

- `index.html`: das ganze Spiel in einer Datei
- `buecher/*.json`: die Texte, `buecher/ton/<buch>/`: eine Aufnahme je Satz (Piper für Deutsch, Kokoro für Englisch), `buecher/sprecher/`: wer welche Rede spricht
- `buecher/vertonen.py`, `buecher/saetze.js`: Werkzeuge, mit denen die Aufnahmen entstehen
- Quellen und Lizenzen der Texte, Bilder und Geräusche: [buecher/QUELLEN.md](buecher/QUELLEN.md), [buecher/bilder/QUELLEN.md](buecher/bilder/QUELLEN.md), [buecher/geraeusche/QUELLEN.md](buecher/geraeusche/QUELLEN.md)

Von Uchralt Temuulen. Zuerst entstanden im Repo [defy-tipptrainer](https://github.com/mendeltem/defy-tipptrainer).
