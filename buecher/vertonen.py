# Spricht die Sätze eines Buchs vorab als Audiodateien ein: Erzähler und wörtliche Rede mit verschiedenen Stimmen.
# Die Seite spielt beim Vorlesen die Datei des fertig getippten Satzes; fehlt sie, spricht die Stimme des Browsers.
#
# Aufruf (lokal, CPU genügt; Python mit numpy, dazu piper-tts für Deutsch oder kokoro für Englisch, ffmpeg mit libopus):
#   deutsch  (Piper):  python buecher/vertonen.py grimm-maerchen --piper-ordner ORDNER_MIT_DEN_ONNX_STIMMEN
#   englisch (Kokoro): python buecher/vertonen.py doyle-sherlock --kapitel 0
#   Optionen: --kapitel 0,1 (nur diese Kapitel, Zählung ab 0)   --probe N (nur die ersten N Sätze, zum Anhören)
#             --ffmpeg PFAD (sonst aus PATH)   --piper-ordner ORDNER (de_DE-thorsten-high.onnx, de_DE-kerstin-low.onnx;
#             sonst Umgebungsvariable PIPER_VOICES)   --nur-index (nichts sprechen, Index aus vorhandenen Dateien)
# Ausgabe:   buecher/ton/<id>/<schlüssel>.ogg  (Opus, mono, 24 kbit/s)  und  buecher/ton/<id>/index.json
#            Schlüssel = FNV-1a-Prüfsumme des Satzes (UTF-16, wie in index.html) und seine Länge; vorhandene Dateien
#            werden nicht neu gesprochen, ein Abbruch kann also einfach wiederholt werden.
# Stimmen:   deutsch Piper thorsten-high und kerstin-low (Datensätze CC0), englisch Kokoro-82M (Apache-2.0).
# Wer spricht, wird geraten: aus dem Satz um die wörtliche Rede ("sprach der Wolf", "said Holmes") und einer Liste
# von Figurenwörtern; ohne Hinweis wechseln sich die letzten zwei Sprecher ab. Das irrt sich manchmal.
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import numpy as np

ORDNER = pathlib.Path(__file__).resolve().parent
SR = 24000
PAUSE = 0.14            # Sekunden Stille zwischen Erzähler und Rede im selben Satz

# ---------- Rollen ----------
# Rolle -> (Stimme, Tonhöhe, Tempo). Tonhöhe < 1 tiefer, Tempo < 1 langsamer.
ROLLEN = {
    "de": {
        "erzaehler": ("thorsten", 1.00, 1.00),
        "mann":      ("thorsten", 0.90, 1.00),
        "tief":      ("thorsten", 0.80, 0.92),   # Wolf, Riese, König
        "kobold":    ("thorsten", 1.18, 1.08),   # Männchen, Zwerg, Frosch, Tiere
        "frau":      ("kerstin",  1.00, 1.00),
        "alt":       ("kerstin",  0.90, 0.92),   # Großmutter, Hexe, Stiefmutter
        "kind":      ("kerstin",  1.12, 1.04),
    },
    "en": {
        "erzaehler": ("bm_george", 1.00, 1.00),  # Watson erzählt
        "holmes":    ("bm_lewis",  1.00, 1.00),
        "mann":      ("bm_daniel", 1.00, 1.00),
        "frau":      ("bf_emma",   1.00, 1.00),
    },
}
WOERTER = {
    "de": {
        "kind": "rothkäppchen rotkäppchen grethel gretel hänsel kind kinder kindlein geislein geißlein schwesterchen brüderchen "
                "mädchen mädchens dirne sneewittchen aschenputtel rapunzel rehkälbchen kleine jüngste",
        "alt": "großmutter alte hexe stiefmutter königin holle zauberin weib",
        "frau": "mutter frau königstochter prinzessin jungfrau tochter schwester müllerstochter wirthin wirtin köchin taube tauben",
        "tief": "wolf riese könig vater bär",
        "kobold": "männchen zwerg zwerge frosch esel hund katze hahn thiere tiere spiegel fischlein vöglein rumpelstilzchen",
        "mann": "jäger hans prinz königssohn müller mann bauer bruder brüder koch holzhacker schneider wirth wirt bursche jüngling "
                "knecht diener soldat gesell geselle reiter heinrich",
    },
    "en": {
        "holmes": "holmes sherlock",
        "erzaehler": "i watson",
        "frau": "she woman lady miss mrs madam girl wife mother sister daughter irene adler mary helen violet alice hunter "
                "elizabeth lizzy eliza jane lydia kitty catherine charlotte georgiana gardiner phillips",
        "mann": "he man gentleman sir king majesty fellow inspector lestrade wilson hosmer windibank mccarthy turner openshaw "
                "st simon holder rucastle stoner roylott hatherley clair ryder baker jones merryweather client visitor "
                "mr darcy bingley collins wickham william father uncle colonel fitzwilliam denny",
    },
}
LEX = {l: {w: r for r, ws in d.items() for w in ws.split()} for l, d in WOERTER.items()}
VERBEN = {
    "de": r"sprach|sprachen|sagte|sagten|rief|riefen|antwortete|fragte|schrie|dachte|erwiderte|versetzte|sang|sangen|jammerte|"
          r"bat|lachte|weinte|flüsterte|befahl|meinte|fuhr|klagte|seufzte|redete",
    "en": r"said|cried|asked|answered|remarked|observed|continued|returned|replied|exclaimed|shouted|whispered|murmured|"
          r"added|began|went on|repeated|interrupted|said he|remarked he",
}
STANDARD = {"de": "mann", "en": "mann"}
# Bücher mit eigener Besetzung: Austen erzählt mit einer Frauenstimme, es gibt keinen Holmes
# Austen: nur die acht britischen Kokoro-Stimmen, Isabella erzählt; jede Hauptfigur hat ihre feste Stimme (Nutzerwahl 06.12.)
# Jede Figur eines Buchs hat ihre eigene Stimme. Acht britische Grundstimmen; weitere entstehen als Mischung zweier
# Stimmen ("a,b": Kokoro mittelt die Stimmvektoren) und durch Tonhöhe. Erzählt eine Figur selbst (Watson), ist es ihre Stimme.
BESETZUNG = {"austen-pride": {"erzaehler": ("bf_isabella", 1.00, 0.98), "holmes": ("bm_daniel,bm_lewis", 1.00, 1.00),
                              "mann": ("bm_daniel,bm_lewis", 1.00, 1.00), "frau": ("bf_alice,bf_isabella", 1.00, 1.00),
                              "elizabeth": ("bf_lily", 1.00, 1.02), "jane": ("bf_alice", 0.98, 0.98),
                              "mrsbennet": ("bf_emma", 1.05, 1.06), "lydia": ("bf_alice,bf_lily", 1.10, 1.08),
                              "kitty": ("bf_lily,bf_emma", 1.08, 1.05), "mary": ("bf_isabella,bf_alice", 0.95, 0.94),
                              "charlotte": ("bf_emma,bf_isabella", 0.98, 0.98), "missbingley": ("bf_emma,bf_lily", 1.00, 1.00),
                              "ladycatherine": ("bf_isabella,bf_emma", 0.90, 0.90), "mrbennet": ("bm_george", 0.95, 0.92),
                              "darcy": ("bm_daniel", 0.92, 0.90), "bingley": ("bm_lewis", 1.03, 1.08),
                              "collins": ("bm_fable", 1.05, 1.06), "wickham": ("bm_fable,bm_lewis", 0.97, 1.00),
                              "gardiner": ("bm_george,bm_daniel", 0.94, 0.96)},
             "doyle-sherlock": {"erzaehler": ("bm_george", 1.00, 1.00), "holmes": ("bm_lewis", 1.00, 1.00),
                                "mann": ("bm_daniel", 1.00, 1.00), "frau": ("bf_emma", 1.00, 1.00),
                                "lestrade": ("bm_fable", 1.00, 1.04), "irene": ("bf_lily", 1.00, 1.00),
                                "maryw": ("bf_alice", 1.00, 1.00), "koenig": ("bm_george,bm_daniel", 0.92, 0.95),
                                "helen": ("bf_isabella", 1.00, 1.00), "violet": ("bf_alice,bf_lily", 1.02, 1.02),
                                "mrshudson": ("bf_emma,bf_isabella", 0.97, 0.98)}}
# Namen je Buch (Wortpaare vorher zusammengezogen, z. B. "mrs. bennet" -> "mrsbennet")
NAMEN = {"austen-pride": {
    "paare": [("mrs. bennet", "mrsbennet"), ("mr. bennet", "mrbennet"), ("miss bingley", "missbingley"), ("lady catherine", "ladycatherine"),
              ("miss bennet", "jane"), ("mr. darcy", "darcy"), ("mr. bingley", "bingley"), ("mr. collins", "collins"), ("mr. wickham", "wickham"),
              ("mr. gardiner", "gardiner"), ("mrs. gardiner", "frau"), ("miss lucas", "charlotte"), ("sir william", "mann"), ("her mother", "mrsbennet"),
              ("her father", "mrbennet"), ("his wife", "mrsbennet")],
    "woerter": {"elizabeth": "elizabeth lizzy eliza", "jane": "jane", "mrsbennet": "mrsbennet", "lydia": "lydia",
                "mary": "mary", "charlotte": "charlotte", "missbingley": "missbingley caroline", "ladycatherine": "ladycatherine",
                "mrbennet": "mrbennet", "darcy": "darcy", "bingley": "bingley", "collins": "collins", "wickham": "wickham",
                "gardiner": "gardiner", "kitty": "kitty"},
    "maennlich": {"mrbennet", "darcy", "bingley", "collins", "wickham", "gardiner"}},
  "doyle-sherlock": {
    "paare": [("mrs. hudson", "mrshudson"), ("irene adler", "irene"), ("miss stoner", "helen"), ("miss hunter", "violet"),
              ("violet hunter", "violet"), ("helen stoner", "helen"), ("mary sutherland", "frau"), ("your majesty", "koenig"),
              ("the king", "koenig"), ("mrs. watson", "maryw"), ("my wife", "maryw")],
    "woerter": {"lestrade": "lestrade", "irene": "irene adler", "helen": "helen", "violet": "violet", "mrshudson": "mrshudson",
                "koenig": "koenig majesty", "maryw": "maryw"},
    "maennlich": {"lestrade", "koenig"}, "ich_erzaehler": True}}
# Emma (Jane Austen): dieselbe Erzählerin wie in Pride and Prejudice, jede Hauptfigur mit fester Stimme
BESETZUNG["austen-emma"] = {
    "erzaehler": ("bf_isabella", 1.00, 0.98), "holmes": ("bm_fable,bm_lewis", 1.00, 1.00),
    "mann": ("bm_fable,bm_lewis", 1.00, 1.00), "frau": ("bf_alice,bf_isabella", 1.00, 1.00),
    "emma": ("bf_lily", 1.00, 1.02), "harriet": ("bf_alice,bf_lily", 1.08, 1.04), "missbates": ("bf_emma", 1.05, 1.12),
    "mrsweston": ("bf_emma,bf_isabella", 0.98, 0.98), "mrselton": ("bf_emma,bf_lily", 1.02, 1.05),
    "janefairfax": ("bf_alice", 0.98, 0.96), "isabella": ("bf_isabella,bf_alice", 1.00, 1.00),
    "mrwoodhouse": ("bm_george", 1.00, 0.88), "knightley": ("bm_daniel", 0.92, 0.94), "frank": ("bm_lewis", 1.03, 1.06),
    "elton": ("bm_fable", 1.03, 1.04), "mrweston": ("bm_george,bm_daniel", 0.96, 1.02),
    "johnknightley": ("bm_daniel,bm_lewis", 0.96, 0.98)}
NAMEN["austen-emma"] = {
    "paare": [("mr. john knightley", "johnknightley"), ("mrs. john knightley", "isabella"), ("mr. knightley", "knightley"),
              ("mr. woodhouse", "mrwoodhouse"), ("miss woodhouse", "emma"), ("miss bates", "missbates"), ("mrs. weston", "mrsweston"),
              ("miss taylor", "mrsweston"), ("mr. weston", "mrweston"), ("mrs. elton", "mrselton"), ("mr. elton", "elton"),
              ("frank churchill", "frank"), ("mr. frank churchill", "frank"), ("miss fairfax", "janefairfax"), ("jane fairfax", "janefairfax"),
              ("miss smith", "harriet"), ("her father", "mrwoodhouse"), ("mrs. goddard", "frau"), ("mrs. cole", "frau"), ("mrs. bates", "frau"),
              ("mr. cole", "mann"), ("mr. martin", "mann"), ("mr. perry", "mann")],
    "woerter": {"emma": "emma", "harriet": "harriet", "missbates": "missbates", "mrsweston": "mrsweston", "mrselton": "mrselton",
                "janefairfax": "janefairfax", "isabella": "isabella", "mrwoodhouse": "mrwoodhouse", "knightley": "knightley",
                "frank": "frank", "elton": "elton", "mrweston": "mrweston", "johnknightley": "johnknightley"},
    "maennlich": {"mrwoodhouse", "knightley", "frank", "elton", "mrweston", "johnknightley"}}
BESETZUNG["austen-emma-de"] = {   # 12.12.: Erzählerin Eva statt Ramona (Nutzerwahl nach Hörprobe; Ramona wird am schlechtesten verstanden: 0,89 gegen 0,97)
    "erzaehler": ("eva", 1.00, 1.00), "mann": ("emo:neutral", 1.00, 0.95), "frau": ("kerstin", 1.05, 1.00),
    "emma": ("kerstin", 1.00, 1.03), "harriet": ("eva", 1.10, 1.10), "missbates": ("kerstin", 1.10, 1.14),
    "mrsweston": ("kerstin", 0.94, 0.93), "mrselton": ("eva", 0.96, 0.92), "janefairfax": ("kerstin", 0.93, 0.98),
    "isabella": ("eva", 1.08, 1.06), "mrwoodhouse": ("thorsten-m", 0.95, 0.88), "knightley": ("thorsten", 0.92, 0.94),
    "frank": ("emo:neutral", 1.05, 1.04), "elton": ("emo:amused", 1.03, 1.04), "mrweston": ("thorsten-m", 1.00, 1.00),
    "johnknightley": ("emo:neutral", 0.96, 0.97), "holmes": ("emo:neutral", 0.95, 0.95), "tief": ("thorsten-m", 0.85, 0.94),
    "kobold": ("emo:neutral", 1.10, 1.04), "alt": ("kerstin", 0.88, 0.92), "kind": ("eva", 1.14, 1.12)}
NAMEN["austen-emma-de"] = {**NAMEN["austen-emma"], "paare": NAMEN["austen-emma"]["paare"] + [("ihr vater", "mrwoodhouse"),
    ("herr knightley", "knightley"), ("herr woodhouse", "mrwoodhouse"), ("herr elton", "elton"), ("herr weston", "mrweston"),
    ("frau weston", "mrsweston"), ("frau elton", "mrselton"), ("fräulein bates", "missbates"), ("fräulein woodhouse", "emma")]}
# Sense and Sensibility (Jane Austen): Erzählerin wie in den anderen Austen-Büchern, jede Hauptfigur mit fester Stimme
BESETZUNG["austen-sense"] = {
    "erzaehler": ("bf_isabella", 1.00, 0.98), "holmes": ("bm_fable,bm_lewis", 1.00, 1.00),
    "mann": ("bm_daniel,bm_lewis", 1.00, 1.00), "frau": ("bf_alice,bf_isabella", 1.00, 1.00),
    "elinor": ("bf_alice", 0.98, 0.98), "marianne": ("bf_lily", 1.02, 1.04), "mrsdashwood": ("bf_emma,bf_isabella", 0.98, 0.98),
    "mrsjennings": ("bf_emma", 1.05, 1.10), "lucy": ("bf_alice,bf_lily", 1.06, 1.04), "fanny": ("bf_emma,bf_lily", 1.00, 0.98),
    "mrspalmer": ("bf_lily,bf_emma", 1.10, 1.10), "misssteele": ("bf_alice,bf_emma", 1.08, 1.08),
    "ladymiddleton": ("bf_isabella,bf_alice", 0.95, 0.94),
    "edward": ("bm_lewis", 0.98, 0.96), "brandon": ("bm_daniel", 0.92, 0.92), "willoughby": ("bm_fable,bm_lewis", 1.02, 1.04),
    "johndashwood": ("bm_george,bm_daniel", 0.98, 1.00), "sirjohn": ("bm_george", 1.02, 1.08), "mrpalmer": ("bm_fable", 0.95, 0.94)}
NAMEN["austen-sense"] = {
    "paare": [("mrs. john dashwood", "fanny"), ("mr. john dashwood", "johndashwood"), ("john dashwood", "johndashwood"),
              ("mrs. dashwood", "mrsdashwood"), ("miss dashwood", "elinor"), ("mrs. jennings", "mrsjennings"), ("lady middleton", "ladymiddleton"),
              ("sir john", "sirjohn"), ("colonel brandon", "brandon"), ("mrs. palmer", "mrspalmer"), ("mr. palmer", "mrpalmer"),
              ("miss steele", "misssteele"), ("lucy steele", "lucy"), ("mrs. ferrars", "frau"), ("robert ferrars", "mann"),
              ("mr. ferrars", "edward"), ("edward ferrars", "edward"), ("her mother", "mrsdashwood"), ("their mother", "mrsdashwood")],
    "woerter": {"elinor": "elinor", "marianne": "marianne", "mrsdashwood": "mrsdashwood", "mrsjennings": "mrsjennings", "lucy": "lucy",
                "fanny": "fanny", "mrspalmer": "mrspalmer charlotte", "misssteele": "misssteele", "ladymiddleton": "ladymiddleton",
                "edward": "edward", "brandon": "brandon", "willoughby": "willoughby", "johndashwood": "johndashwood", "sirjohn": "sirjohn",
                "mrpalmer": "mrpalmer"},
    "maennlich": {"edward", "brandon", "willoughby", "johndashwood", "sirjohn", "mrpalmer"}}
BESETZUNG["austen-sense-de"] = {   # Erzählerin Eva (Nutzerwahl 12.12. für Emma, hier von Anfang an)
    "erzaehler": ("eva", 1.00, 1.00), "mann": ("emo:neutral", 1.00, 0.95), "frau": ("kerstin", 1.05, 1.00),
    "elinor": ("kerstin", 1.00, 1.00), "marianne": ("eva", 1.08, 1.06), "mrsdashwood": ("kerstin", 0.93, 0.95),
    "mrsjennings": ("kerstin", 1.08, 1.12), "lucy": ("eva", 1.12, 1.08), "fanny": ("eva", 0.95, 0.94),
    "mrspalmer": ("eva", 1.14, 1.14), "misssteele": ("kerstin", 1.12, 1.10), "ladymiddleton": ("kerstin", 0.90, 0.94),
    "edward": ("emo:neutral", 1.00, 0.97), "brandon": ("thorsten", 0.92, 0.94), "willoughby": ("emo:amused", 1.03, 1.04),
    "johndashwood": ("thorsten-m", 1.00, 1.00), "sirjohn": ("thorsten-m", 0.95, 1.06), "mrpalmer": ("emo:neutral", 0.94, 0.95),
    "holmes": ("emo:neutral", 0.95, 0.95), "tief": ("thorsten-m", 0.85, 0.94),
    "kobold": ("emo:neutral", 1.10, 1.04), "alt": ("kerstin", 0.88, 0.92), "kind": ("eva", 1.14, 1.12)}
NAMEN["austen-sense-de"] = {**NAMEN["austen-sense"], "paare": NAMEN["austen-sense"]["paare"] + [("ihre mutter", "mrsdashwood"),
    ("oberst brandon", "brandon")]}
# Persuasion (Jane Austen)
BESETZUNG["austen-persuasion"] = {
    "erzaehler": ("bf_isabella", 1.00, 0.98), "holmes": ("bm_fable,bm_lewis", 1.00, 1.00),
    "mann": ("bm_daniel,bm_lewis", 1.00, 1.00), "frau": ("bf_alice,bf_isabella", 1.00, 1.00),
    "anne": ("bf_alice", 0.98, 0.98), "mary": ("bf_lily,bf_emma", 1.06, 1.06), "elizabeth": ("bf_emma,bf_lily", 0.98, 0.96),
    "ladyrussell": ("bf_isabella,bf_emma", 0.92, 0.92), "mrssmith": ("bf_emma,bf_isabella", 1.00, 1.02), "mrsclay": ("bf_alice,bf_emma", 1.04, 1.02),
    "louisa": ("bf_lily", 1.06, 1.08), "henrietta": ("bf_alice,bf_lily", 1.08, 1.04), "mrsmusgrove": ("bf_emma", 1.00, 1.04),
    "mrscroft": ("bf_isabella,bf_alice", 0.98, 1.02),
    "sirwalter": ("bm_fable", 1.02, 0.98), "wentworth": ("bm_daniel", 0.95, 0.96), "charles": ("bm_lewis", 1.03, 1.06),
    "mrelliot": ("bm_fable,bm_lewis", 0.98, 1.00), "admiral": ("bm_george", 1.00, 1.06), "harville": ("bm_george,bm_daniel", 0.96, 0.98)}
NAMEN["austen-persuasion"] = {
    "paare": [("sir walter", "sirwalter"), ("lady russell", "ladyrussell"), ("captain wentworth", "wentworth"), ("captain harville", "harville"),
              ("captain benwick", "mann"), ("admiral croft", "admiral"), ("the admiral", "admiral"), ("mrs. croft", "mrscroft"), ("mrs. clay", "mrsclay"),
              ("mrs. smith", "mrssmith"), ("mrs. musgrove", "mrsmusgrove"), ("mr. elliot", "mrelliot"), ("miss elliot", "elizabeth"),
              ("charles musgrove", "charles"), ("charles hayter", "mann"), ("mr. shepherd", "mann"), ("mr. musgrove", "mann"), ("mrs. harville", "frau"),
              ("lady dalrymple", "frau")],
    "woerter": {"anne": "anne", "mary": "mary", "elizabeth": "elizabeth", "ladyrussell": "ladyrussell", "mrssmith": "mrssmith", "mrsclay": "mrsclay",
                "louisa": "louisa", "henrietta": "henrietta", "mrsmusgrove": "mrsmusgrove", "mrscroft": "mrscroft", "sirwalter": "sirwalter",
                "wentworth": "wentworth", "charles": "charles", "mrelliot": "mrelliot", "admiral": "admiral", "harville": "harville"},
    "maennlich": {"sirwalter", "wentworth", "charles", "mrelliot", "admiral", "harville"}}
BESETZUNG["austen-persuasion-de"] = {
    "erzaehler": ("eva", 1.00, 1.00), "mann": ("emo:neutral", 1.00, 0.95), "frau": ("kerstin", 1.05, 1.00),
    "anne": ("kerstin", 1.00, 1.00), "mary": ("eva", 1.10, 1.08), "elizabeth": ("eva", 0.95, 0.94), "ladyrussell": ("kerstin", 0.90, 0.93),
    "mrssmith": ("kerstin", 1.06, 1.04), "mrsclay": ("eva", 1.04, 1.02), "louisa": ("eva", 1.14, 1.12), "henrietta": ("kerstin", 1.12, 1.08),
    "mrsmusgrove": ("kerstin", 0.95, 1.06), "mrscroft": ("eva", 0.92, 1.00),
    "sirwalter": ("emo:amused", 1.00, 0.97), "wentworth": ("thorsten", 0.94, 0.96), "charles": ("emo:neutral", 1.04, 1.04),
    "mrelliot": ("emo:neutral", 0.95, 0.96), "admiral": ("thorsten-m", 0.95, 1.06), "harville": ("thorsten-m", 1.00, 0.98),
    "holmes": ("emo:neutral", 0.95, 0.95), "tief": ("thorsten-m", 0.85, 0.94),
    "kobold": ("emo:neutral", 1.10, 1.04), "alt": ("kerstin", 0.88, 0.92), "kind": ("eva", 1.14, 1.12)}
NAMEN["austen-persuasion-de"] = {**NAMEN["austen-persuasion"], "paare": NAMEN["austen-persuasion"]["paare"] + [("der admiral", "admiral"), ("kapitän wentworth", "wentworth")]}
# Mansfield Park (Jane Austen)
BESETZUNG["austen-mansfield"] = {
    "erzaehler": ("bf_isabella", 1.00, 0.98), "holmes": ("bm_fable,bm_lewis", 1.00, 1.00),
    "mann": ("bm_daniel,bm_lewis", 1.00, 1.00), "frau": ("bf_alice,bf_isabella", 1.00, 1.00),
    "fanny": ("bf_alice", 0.97, 1.02), "marycrawford": ("bf_emma,bf_lily", 1.04, 1.00), "mrsnorris": ("bf_isabella,bf_emma", 1.08, 1.06),
    "ladybertram": ("bf_emma", 0.88, 0.96), "maria": ("bf_lily,bf_emma", 1.00, 0.98), "julia": ("bf_lily", 1.06, 1.06), "mrsgrant": ("bf_isabella,bf_alice", 1.00, 1.02),
    "mrsprice": ("bf_emma,bf_isabella", 1.04, 1.04), "susan": ("bf_lily,bf_alice", 1.08, 1.08),
    "edmund": ("bm_daniel", 0.98, 1.00), "sirthomas": ("bm_george", 0.92, 0.96), "henrycrawford": ("bm_fable", 1.02, 1.02), "tom": ("bm_lewis", 1.04, 1.04),
    "rushworth": ("bm_lewis,bm_george", 0.96, 1.08), "yates": ("bm_fable,bm_lewis", 1.08, 1.06), "william": ("bm_daniel,bm_lewis", 1.06, 1.06),
    "mrprice": ("bm_george,bm_lewis", 1.04, 0.94), "drgrant": ("bm_george,bm_fable", 0.96, 1.00)}
NAMEN["austen-mansfield"] = {
    "paare": [("sir thomas", "sirthomas"), ("lady bertram", "ladybertram"), ("mrs. norris", "mrsnorris"), ("miss crawford", "marycrawford"), ("mary crawford", "marycrawford"),
              ("mr. crawford", "henrycrawford"), ("henry crawford", "henrycrawford"), ("mrs. grant", "mrsgrant"), ("dr. grant", "drgrant"), ("mr. rushworth", "rushworth"),
              ("mrs. rushworth", "maria"), ("miss bertram", "maria"), ("mr. bertram", "tom"), ("mr. yates", "yates"), ("mrs. price", "mrsprice"), ("mr. price", "mrprice"),
              ("miss price", "fanny"), ("tom bertram", "tom")],
    "woerter": {"fanny": "fanny", "edmund": "edmund", "maria": "maria", "julia": "julia", "susan": "susan", "william": "william", "tom": "tom", "mary": "marycrawford",
                "henry": "henrycrawford", "crawford": "henrycrawford", "rushworth": "rushworth", "yates": "yates", "marycrawford": "marycrawford", "henrycrawford": "henrycrawford",
                "mrsnorris": "mrsnorris", "ladybertram": "ladybertram", "mrsgrant": "mrsgrant", "mrsprice": "mrsprice", "sirthomas": "sirthomas", "mrprice": "mrprice", "drgrant": "drgrant"},
    "maennlich": {"edmund", "sirthomas", "henrycrawford", "tom", "rushworth", "yates", "william", "mrprice", "drgrant"}}
BESETZUNG["austen-mansfield-de"] = {
    "erzaehler": ("eva", 1.00, 1.00), "mann": ("emo:neutral", 1.00, 0.95), "frau": ("kerstin", 1.05, 1.00),
    "fanny": ("kerstin", 1.04, 1.02), "marycrawford": ("eva", 1.06, 1.04), "mrsnorris": ("eva", 1.12, 1.08), "ladybertram": ("kerstin", 0.86, 0.94),
    "maria": ("eva", 0.97, 0.96), "julia": ("kerstin", 1.12, 1.08), "mrsgrant": ("kerstin", 0.96, 1.00), "mrsprice": ("eva", 0.94, 1.06), "susan": ("eva", 1.14, 1.12),
    "edmund": ("thorsten", 0.98, 1.00), "sirthomas": ("thorsten-m", 0.88, 0.95), "henrycrawford": ("emo:amused", 1.00, 1.00), "tom": ("emo:neutral", 1.06, 1.04),
    "rushworth": ("thorsten-m", 1.00, 1.08), "yates": ("emo:amused", 1.10, 1.08), "william": ("thorsten", 1.08, 1.06), "mrprice": ("thorsten-m", 1.06, 0.92),
    "drgrant": ("emo:neutral", 0.92, 0.96),
    "holmes": ("emo:neutral", 0.95, 0.95), "tief": ("thorsten-m", 0.85, 0.94),
    "kobold": ("emo:neutral", 1.10, 1.04), "alt": ("kerstin", 0.88, 0.92), "kind": ("eva", 1.14, 1.12)}
NAMEN["austen-mansfield-de"] = NAMEN["austen-mansfield"]
# Northanger Abbey (Jane Austen)
BESETZUNG["austen-northanger"] = {
    "erzaehler": ("bf_isabella", 1.00, 0.98), "holmes": ("bm_fable,bm_lewis", 1.00, 1.00),
    "mann": ("bm_daniel,bm_lewis", 1.00, 1.00), "frau": ("bf_alice,bf_isabella", 1.00, 1.00),
    "catherine": ("bf_lily,bf_alice", 1.04, 1.06), "isabella": ("bf_emma,bf_lily", 1.06, 1.08), "mrsallen": ("bf_emma", 0.96, 1.00),
    "eleanor": ("bf_alice", 0.98, 0.98), "mrsthorpe": ("bf_isabella,bf_emma", 1.00, 1.04), "mrsmorland": ("bf_isabella,bf_alice", 0.95, 1.00),
    "henry": ("bm_daniel,bm_fable", 1.00, 1.02), "johnthorpe": ("bm_lewis", 1.02, 1.10), "general": ("bm_george", 0.92, 0.98),
    "james": ("bm_daniel,bm_lewis", 1.05, 1.04), "mrallen": ("bm_fable", 0.96, 0.96), "captaintilney": ("bm_fable,bm_daniel", 0.95, 1.00)}
NAMEN["austen-northanger"] = {
    "paare": [("general tilney", "general"), ("the general", "general"), ("captain tilney", "captaintilney"), ("miss tilney", "eleanor"), ("mr. tilney", "henry"),
              ("henry tilney", "henry"), ("mrs. allen", "mrsallen"), ("mr. allen", "mrallen"), ("mrs. thorpe", "mrsthorpe"), ("miss thorpe", "isabella"),
              ("john thorpe", "johnthorpe"), ("mr. thorpe", "johnthorpe"), ("mrs. morland", "mrsmorland"), ("mr. morland", "james"), ("miss morland", "catherine"),
              ("mrs. hughes", "frau")],
    "woerter": {"catherine": "catherine", "isabella": "isabella", "eleanor": "eleanor", "henry": "henry", "thorpe": "johnthorpe", "james": "james",
                "mrsallen": "mrsallen", "mrallen": "mrallen", "mrsthorpe": "mrsthorpe", "mrsmorland": "mrsmorland", "general": "general",
                "captaintilney": "captaintilney", "johnthorpe": "johnthorpe"},
    "maennlich": {"henry", "johnthorpe", "general", "james", "mrallen", "captaintilney"}}
BESETZUNG["austen-northanger-de"] = {
    "erzaehler": ("eva", 1.00, 1.00), "mann": ("emo:neutral", 1.00, 0.95), "frau": ("kerstin", 1.05, 1.00),
    "catherine": ("kerstin", 1.10, 1.06), "isabella": ("eva", 1.10, 1.10), "mrsallen": ("kerstin", 0.95, 1.00), "eleanor": ("kerstin", 1.00, 0.98),
    "mrsthorpe": ("eva", 0.94, 1.04), "mrsmorland": ("eva", 0.92, 0.98),
    "henry": ("emo:amused", 1.00, 1.00), "johnthorpe": ("emo:neutral", 1.06, 1.10), "general": ("thorsten-m", 0.90, 0.98),
    "james": ("thorsten", 1.04, 1.02), "mrallen": ("thorsten-m", 1.00, 0.96), "captaintilney": ("thorsten", 0.94, 0.98),
    "holmes": ("emo:neutral", 0.95, 0.95), "tief": ("thorsten-m", 0.85, 0.94),
    "kobold": ("emo:neutral", 1.10, 1.04), "alt": ("kerstin", 0.88, 0.92), "kind": ("eva", 1.14, 1.12)}
NAMEN["austen-northanger-de"] = {**NAMEN["austen-northanger"], "paare": NAMEN["austen-northanger"]["paare"] + [("der general", "general"), ("hauptmann tilney", "captaintilney")]}
BESETZUNG["austen-pride-de"] = {
    "erzaehler": ("ramona", 1.00, 0.98), "mann": ("emo:neutral", 1.00, 0.95), "frau": ("ramona", 1.05, 1.02),
    "elizabeth": ("eva", 1.00, 1.02), "jane": ("kerstin", 0.97, 0.98), "mrsbennet": ("kerstin", 1.08, 1.08),
    "lydia": ("eva", 1.12, 1.08), "kitty": ("ramona", 1.10, 1.06), "mary": ("kerstin", 0.92, 0.94),
    "charlotte": ("ramona", 0.95, 0.98), "missbingley": ("eva", 0.95, 1.00), "ladycatherine": ("kerstin", 0.86, 0.90),
    "mrbennet": ("thorsten-m", 0.95, 0.92), "darcy": ("thorsten", 0.92, 0.92), "bingley": ("emo:neutral", 1.05, 1.02),
    "collins": ("emo:amused", 1.03, 1.06), "wickham": ("emo:neutral", 0.96, 0.97), "gardiner": ("thorsten-m", 1.00, 0.96),
    "holmes": ("emo:neutral", 0.95, 0.95), "tief": ("thorsten-m", 0.85, 0.94), "kobold": ("emo:neutral", 1.10, 1.04),
    "alt": ("kerstin", 0.88, 0.92), "kind": ("eva", 1.12, 1.04)}   # Männer: thorsten_emotional neutral statt karlsson (Nutzerwahl 07.12.)
BESETZUNG["doyle-sherlock-de"] = {
    "erzaehler": ("thorsten", 1.00, 1.00), "holmes": ("karlsson", 1.00, 1.00), "mann": ("thorsten-m", 0.92, 1.00),
    "frau": ("kerstin", 1.00, 1.00), "lestrade": ("emo:neutral", 1.05, 1.04), "irene": ("eva", 1.00, 1.00),
    "maryw": ("ramona", 1.00, 1.00), "koenig": ("thorsten-m", 0.85, 0.95), "helen": ("kerstin", 1.04, 1.00),
    "violet": ("eva", 1.04, 1.02), "mrshudson": ("ramona", 0.92, 0.98), "tief": ("thorsten-m", 0.85, 0.94),
    "kobold": ("karlsson", 1.10, 1.04), "alt": ("kerstin", 0.88, 0.92), "kind": ("eva", 1.12, 1.04)}
DE_PAARE = [("seine gemahlin", "mrsbennet"), ("ihr gemahl", "mrbennet"), ("ihr gatte", "mrbennet"), ("ihre mutter", "mrsbennet"), ("ihr vater", "mrbennet"), ("seine frau", "mrsbennet"), ("frau bennet", "mrsbennet"), ("herr bennet", "mrbennet"),
            ("herr darcy", "darcy"), ("herr bingley", "bingley"), ("herr collins", "collins"), ("herr wickham", "wickham"), ("herr gardiner", "gardiner")]
NAMEN["austen-pride-de"] = {**NAMEN["austen-pride"], "paare": NAMEN["austen-pride"]["paare"] + DE_PAARE}
NAMEN["doyle-sherlock-de"] = {**NAMEN["doyle-sherlock"], "paare": NAMEN["doyle-sherlock"]["paare"] + [("meine frau", "maryw"), ("der könig", "koenig"),
    ("eure majestät", "koenig"), ("ihre majestät", "koenig"), ("frau hudson", "mrshudson"), ("fräulein stoner", "helen"), ("fräulein hunter", "violet")]}
# The Hound of the Baskervilles (Arthur Conan Doyle, 16.12.): Watson erzählt mit seiner Stimme wie in den Adventures, jede Figur mit eigener Stimme
BESETZUNG["doyle-hound"] = {
    "erzaehler": ("bm_george", 1.00, 1.00), "holmes": ("bm_lewis", 1.00, 1.00), "mann": ("bm_daniel", 1.00, 1.00), "frau": ("bf_emma", 1.00, 1.00),
    "lestrade": ("bm_fable", 1.00, 1.04), "henry": ("bm_daniel,bm_fable", 1.02, 1.05), "mortimer": ("bm_fable", 1.06, 1.08),
    "stapleton": ("bm_daniel,bm_lewis", 0.97, 1.00), "barrymore": ("bm_george,bm_daniel", 0.90, 0.92), "frankland": ("bm_george,bm_fable", 1.03, 1.08),
    "beryl": ("bf_lily", 1.00, 1.00), "mrsbarrymore": ("bf_emma,bf_isabella", 0.95, 0.95), "lauralyons": ("bf_alice", 1.00, 1.00)}
NAMEN["doyle-hound"] = {
    "paare": [("sir henry baskerville", "henry"), ("sir henry", "henry"), ("dr. mortimer", "mortimer"), ("dr. james mortimer", "mortimer"),
              ("miss stapleton", "beryl"), ("mrs. stapleton", "beryl"), ("mr. stapleton", "stapleton"), ("mrs. barrymore", "mrsbarrymore"),
              ("mrs. laura lyons", "lauralyons"), ("laura lyons", "lauralyons"), ("mrs. lyons", "lauralyons"), ("mr. frankland", "frankland"),
              ("mrs. hudson", "frau"), ("the baronet", "henry"), ("the butler", "barrymore"), ("his wife", "mrsbarrymore"), ("my wife", "mrsbarrymore")],
    "woerter": {"henry": "henry", "mortimer": "mortimer", "stapleton": "stapleton", "beryl": "beryl", "barrymore": "barrymore",
                "mrsbarrymore": "mrsbarrymore", "lauralyons": "lauralyons", "frankland": "frankland", "lestrade": "lestrade"},
    "maennlich": {"henry", "mortimer", "stapleton", "barrymore", "frankland", "lestrade"}, "ich_erzaehler": True}
BESETZUNG["doyle-hound-de"] = {   # Watson und Holmes wie in doyle-sherlock-de; keine Ramona (wird am schlechtesten verstanden), kein pavoque (NC)
    "erzaehler": ("thorsten", 1.00, 1.00), "holmes": ("karlsson", 1.00, 1.00), "mann": ("thorsten-m", 0.92, 1.00), "frau": ("kerstin", 1.00, 1.00),
    "lestrade": ("emo:neutral", 1.08, 1.06), "henry": ("emo:neutral", 1.00, 1.02), "mortimer": ("thorsten-m", 1.06, 1.06),
    "stapleton": ("emo:amused", 0.97, 1.00), "barrymore": ("thorsten-m", 0.86, 0.92), "frankland": ("karlsson", 0.90, 1.08),
    "beryl": ("eva", 1.00, 1.00), "mrsbarrymore": ("kerstin", 0.92, 0.95), "lauralyons": ("eva", 0.95, 0.98),
    "tief": ("thorsten-m", 0.85, 0.94), "kobold": ("karlsson", 1.10, 1.04), "alt": ("kerstin", 0.88, 0.92), "kind": ("eva", 1.12, 1.04)}
NAMEN["doyle-hound-de"] = {**NAMEN["doyle-hound"], "paare": NAMEN["doyle-hound"]["paare"] + [("frau barrymore", "mrsbarrymore"), ("fräulein stapleton", "beryl"),
    ("frau lyons", "lauralyons"), ("frau laura lyons", "lauralyons"), ("herr frankland", "frankland"), ("herr stapleton", "stapleton"), ("seine frau", "mrsbarrymore"), ("meine frau", "mrsbarrymore")]}
PAARE = []
SPRECHER = {}
ICH_ERZAEHLER = [True]
ER_HOLMES = [False]                   # deutsche Sherlock-Fassung: "sagte er" ohne Namen ist meist Holmes                # Sherlock: Watson erzählt und redet mit

MAENNLICH = {"mann", "tief", "kobold", "holmes"}
PRONOMEN = {"de": {"er": "m", "sie": "f", "ich": "ich"}, "en": {"he": "m", "she": "f", "i": "ich"}}

def klein(text):
    t = text.lower()
    for a, b in PAARE: t = t.replace(a, b)
    return t

def erwaehnt(text, lang, zustand):
    """Merkt die zuletzt im Erzähltext genannte männliche und weibliche Figur (für "sprach er", "said he")."""
    for w in re.findall(r"[\wäöüß]+", klein(text)):
        r = LEX[lang].get(w)
        if r and r != "erzaehler" and w not in PRONOMEN[lang]:
            zustand["m" if r in MAENNLICH else "f"] = r

def sprecher_in(text, lang, nach, zustand):
    """Rolle aus Erzähltext neben der Rede; nach=True: Text steht nach der Rede (Hinweis vorn), sonst vor ihr (Hinweis hinten)."""
    t = klein(text)
    vb = list(re.finditer(rf"\b(?:{VERBEN[lang]})\b", t))
    if not vb: return None
    v = vb[0] if nach else vb[-1]
    vor = re.findall(r"[\wäöüß]+", t[max(0, v.start() - 40):v.start()])[-3:]
    hinter = re.findall(r"[\wäöüß]+", t[v.end():v.end() + 50])[:4]
    for w in hinter[:3] + vor[::-1]:          # das Wort nach dem Verb zuerst ("sprach der Wolf", "said Holmes")
        p = PRONOMEN[lang].get(w)
        if p == "ich": return "erzaehler"
        if p == "m": return zustand.get("m") or ("holmes" if lang == "en" or ER_HOLMES[0] else "mann")
        if p == "f": return zustand.get("f") or "frau"
        if w in LEX[lang]: return LEX[lang][w]
    return None

ZEICHEN = '"„“”»«'      # Anführungszeichen, deutsche eingeschlossen
def laeufe(text, offen):
    """Teilt einen Abschnitt in Erzähl- und Redestücke: [(ist_rede, von, bis)]. Ein Anführungszeichen nach Leerzeichen
    oder am Anfang öffnet, sonst schließt es; steht das erste schließende vor jedem öffnenden, begann der Abschnitt in einer Rede."""
    out, von = [], 0
    # öffnend: am Anfang oder nach Leerzeichen/Klammer/Strich UND vor einem Zeichen; sonst schließend ('gown -"' schließt)
    art = ["auf" if (i == 0 or text[i - 1] in " (-") and i + 1 < len(text) and text[i + 1] != " " else "zu"
           for i, c in enumerate(text) if c in ZEICHEN]
    drin = art[0] == "zu" if art else offen
    j = 0
    for i, c in enumerate(text):
        if c not in ZEICHEN: continue
        if i > von: out.append((drin, von, i))
        drin = art[j] == "auf"; j += 1; von = i + 1
    if von < len(text): out.append((drin, von, len(text)))
    return out, drin

def rollen_fuer(text, lang, zustand):
    """Rolle je Redestück eines Abschnitts; zustand reicht über die Abschnitte eines Kapitels."""
    L, ende_drin = laeufe(text, zustand.get("offen") is not None)
    rollen, letzte = {}, zustand.setdefault("letzte", [])
    for j, (rede, a, b) in enumerate(L):
        if not rede:
            erwaehnt(text[a:b], lang, zustand); continue
        r = None
        if j == 0 and a == 0 and zustand.get("offen"): r = zustand["offen"]
        if not r and j + 1 < len(L) and not L[j + 1][0]: r = sprecher_in(text[L[j + 1][1]:L[j + 1][2]][:90], lang, True, zustand)
        if not r and j > 0 and not L[j - 1][0]: r = sprecher_in(text[L[j - 1][1]:L[j - 1][2]][-90:], lang, False, zustand)
        if not r:                                     # ohne Hinweis: Wechselrede der letzten zwei Sprecher
            if len(letzte) >= 2: r = letzte[-2]
            elif letzte: r = "erzaehler" if lang == "en" and letzte[-1] != "erzaehler" else letzte[-1]
            else: r = STANDARD[lang]
        if r == "erzaehler" and not ICH_ERZAEHLER[0]: r = "frau"     # Er-/Sie-Erzählung (Austen): die Erzählerin spricht keine Rede
        rollen[j] = r
        if not letzte or letzte[-1] != r: letzte.append(r)
        del letzte[:-4]
    zustand["offen"] = (rollen.get(len(L) - 1) or (letzte[-1] if letzte else None)) if ende_drin else None
    return L, rollen

def stuecke(text, von, bis, L, rollen):
    """Stücke eines Satzes [(rolle, text)], benachbarte gleiche Rollen zusammengelegt."""
    out = []
    for j, (rede, a, b) in enumerate(L):
        a2, b2 = max(a, von), min(b, bis)
        if a2 >= b2: continue
        t = text[a2:b2].strip(" ,;:-")
        if not re.search(r"[\wäöüÄÖÜß]", t): continue
        r = rollen.get(j, "erzaehler") if rede else "erzaehler"
        if out and out[-1][0] == r: out[-1] = (r, out[-1][1] + " " + t)
        else: out.append((r, t))
    return out

def schluessel_schnell(s):
    b = s.encode("utf-16-le"); h = 0x811C9DC5
    for i in range(0, len(b), 2):
        h ^= b[i] | (b[i + 1] << 8); h = (h * 0x01000193) & 0xFFFFFFFF
    return f"{h:08x}_{len(s)}"

# ---------- Aussprache ----------
# Was die Stimme spricht, weicht an wenigen Stellen vom getippten Text ab (der Schlüssel der Datei bleibt der getippte Satz):
# Zeichen, die keine Wörter sind ("/" als Zeilenwechsel in Briefen, "&"), und im Deutschen englische Anreden und Namen.
# Die deutsche Stimme buchstabiert sonst "Mr." als "Em-Er" und liest "Jane" als "Jahne", "Bingley" als "Binglai".
# Die Schreibweisen rechts sind mit der Lautschrift der Stimme geprüft (PiperVoice.phonemize).
AUSSPRACHE_DE = {
    "Jane": "Dschäin", "Bingley": "Bingli", "Pemberley": "Pemberli", "Sir": "Sör", "Elizabeth": "Elisabeth", "Eliza": "Eleisa", "Lizzy": "Lissi",
    "Wickham": "Wickem", "Lydia": "Lidia", "Catherine": "Käthrin", "Longbourn": "Longborn", "Netherfield": "Nesserfield", "Meryton": "Merriten",
    "Colonel": "Körnel", "William": "Williäm", "Hertfordshire": "Hartfordschir", "Derbyshire": "Darbischir", "Bourgh": "Börg",
    "Fitzwilliam": "Fitzwilliäm", "Philips": "Fillips", "Hunsford": "Hansford", "Caroline": "Kärolain", "Georgiana": "Dschordschiana",
    "Gracechurch": "Gräistschörtsch", "Charles": "Tscharls", "James": "Dschehms", "Lewis": "Luis", "Ramsgate": "Rämsgeht", "Captain": "Käpten",
    "Lambton": "Lämten", "Mary": "Märi", "Jones": "Dschohns", "Grosvenor": "Grohvner", "Clapham": "Kläpem",
    "Holmes": "Hohms", "Sherlock": "Schörlock", "Watson": "Wottsen", "Baker": "Bäiker", "Lestrade": "Lestrehd", "Rucastle": "Rukassel",
    "Hunter": "Hanter", "Turner": "Törner", "Wilson": "Willsen", "Holder": "Hohlder", "Arthur": "Arther", "Road": "Rohd", "Openshaw": "Ohpenscho",
    "Roylott": "Reulott", "Boscombe": "Boskomm", "Bradstreet": "Brädstriet", "Briony": "Braioni", "Alice": "Älis", "Ryder": "Raider", "Stoke": "Stohk",
    "Sutherland": "Satherländ", "Winchester": "Wintschester", "Spaulding": "Spohlding", "Waterloo": "Wohterlu", "Lane": "Läin", "Boone": "Buhn",
    "Hatherley": "Hätherli",
    "Woodhouse": "Wuddhaus", "Harriet": "Härriet", "Churchill": "Tschörtschill", "Fairfax": "Färfäx", "Bates": "Bäits", "Randalls": "Rändels",
    "Cole": "Kohl", "Campbell": "Kämbel", "Taylor": "Tehler", "Abbey": "Äbbi", "Weymouth": "Wäimeth", "Hawkins": "Hohkins",
    "Dashwood": "Däschwudd", "Willoughby": "Willobi", "Brandon": "Brändon", "Jennings": "Dschennings", "Middleton": "Middelten",
    "Ferrars": "Ferrers", "Edward": "Edwerd", "Steele": "Stiel", "Elinor": "Ellinor", "Charlotte": "Scharlet", "Robert": "Robbert", "Harris": "Härris", "Palmer": "Pahmer", "Barton": "Barten", "Norland": "Norländ",
    "Cleveland": "Klievländ", "Devonshire": "Devvenschir", "Delaford": "Dellaford", "Combe": "Kuhm", "Allenham": "Ällenäm", "Margaret": "Margret",
    "Fanny": "Fänni", "Grey": "Greh", "Gray": "Greh", "Harley": "Harli", "Berkeley": "Barkli", "Morton": "Morten", "Pratt": "Prätt",
    "Plymouth": "Plimmes", "Somersetshire": "Sammersetschir", "Dorsetshire": "Dorsetschir", "Anne": "Änn", "Nancy": "Nänssi", "Cottage": "Kottidsch",
    "Harry": "Härri", "Sussex": "Sassex", "Careys": "Kärris", "Longstaple": "Longstäipel", "Bath": "Bahs",
    "Russell": "Rassel", "Kellynch": "Kellintsch", "Harville": "Harwill", "Benwick": "Bennick", "Clay": "Kleh", "Place": "Plehs", "Wallis": "Wollis",
    "Hall": "Hohl", "Shepherd": "Schepperd", "Frederick": "Fredrick", "Shirley": "Schörli", "Westgate": "Westgeht", "Rooke": "Ruck",
    "Musgrove": "Masgrohv", "Uppercross": "Apperkross", "Lyme": "Leim", "Hayter": "Hehter", "Dalrymple": "Dälrimpel", "Camden": "Kämden",
    "Monkford": "Mankford", "Milsom": "Milsem", "Taunton": "Tohnten", "Portsmouth": "Portsmes", "Buildings": "Bildings", "Crescent": "Kressent",
    "Lodge": "Lodsch",
    "Morland": "Morländ", "Tilney": "Tillni", "Thorpe": "Thorp", "Eleanor": "Ellenor", "Northanger": "Norssänger", "Fullerton": "Fullerten",
    "Woodston": "Wuddsten", "Pulteney": "Paltni", "Radcliffe": "Rädkliff", "Hughes": "Juhs", "Wiltshire": "Wiltschir", "Gloucestershire": "Glosterschir",
    "Salisbury": "Solsbri", "Clifton": "Kliften", "Beechen": "Bietschen", "Blaize": "Blehs", "Claverton": "Kläwerten", "Tetbury": "Tettbri",
    "Mitchell": "Mitschel", "Cecilia": "Sessilia", "Dorothy": "Dorroti", "Richmond": "Ritschmend", "Alice": "Ällis", "Walcot": "Wolket", "Bristol": "Bristel",
    "Devizes": "Diweises",
    "Edmund": "Edmend", "Crawford": "Krohferd", "Mansfield": "Mänsfield", "Rushworth": "Raschwörss", "Bertram": "Börtrem", "Julia": "Dschulia", "Grant": "Grahnt",
    "Susan": "Suhsen", "Yates": "Jehts", "Sotherton": "Sasserten", "Price": "Preis", "Betsey": "Bettsi", "Thornton": "Thornten", "Lacey": "Lehssi",
    "Everingham": "Everingäm", "Northamptonshire": "Norssämptenschir", "Northampton": "Norssämpten", "Ecclesford": "Eckelsford", "Wimpole": "Wimpohl",
    "Maddox": "Mäddox", "Ravenshaw": "Rehvenschoh", "Baddeley": "Bäddli", "Chapman": "Tschäpmen", "Owen": "Ohen", "Fraser": "Frehser", "Twickenham": "Twickenäm",
    "Thrush": "Thrasch", "Lee": "Lie", "Thomas": "Tommes",
    "Baskerville": "Bäskerwill", "Baskervilles": "Bäskerwills", "Stapleton": "Stehpelten", "Beryl": "Berril", "Barrymore": "Bärrimor", "Frankland": "Fränklend",
    "Lyons": "Laiens", "Laura": "Lohra", "Coombe": "Kuhm", "Tracey": "Trehssi", "Merripit": "Merripitt", "Princetown": "Prinstaun", "Clayton": "Klehten",
    "Cartwright": "Kartrait", "Northumberland": "Norssamberländ", "Paddington": "Päddingten", "Perkins": "Pörkins", "Yorkshire": "Jorkschir",
    "Charing": "Tschäring", "Oxford": "Oxferd", "Jack": "Dschäck", "Hudson": "Hadsen", "Vandeleur": "Wändelör", "Desmond": "Desmend", "Rodger": "Rodscher",
    "Anthony": "Äntoni", "Mire": "Maier", "Times": "Taims", "Gentleman": "Dschentelmen"}
_AUS_RE = re.compile(r"\b(" + "|".join(sorted(AUSSPRACHE_DE, key=len, reverse=True)) + r")(s?)\b")
def sprechtext(t, lang):
    """Der Text, den die Stimme bekommt."""
    t = re.sub(r"\s*/\s*", " ", t)                                  # Zeilenwechsel-Strich nicht als "slash" vorlesen
    t = t.replace(" & ", " und " if lang == "de" else " and ")
    if lang == "de":
        t = re.sub(r"\bMrs\.", "Missis", t); t = re.sub(r"\bMr\.", "Mister", t); t = re.sub(r"\bDr\.", "Doktor", t)
        t = re.sub(r"\bSt\. (?=[A-ZÄÖÜ])", "Sankt ", t); t = re.sub(r"\bNr\. ", "Nummer ", t); t = re.sub(r"\bMc(?=[A-Z])", "Mäc", t)
        t = re.sub(r"\bMiss Steele(s?)\b", r"Miss-tiel\1", t)             # sonst "Schtiel": die Stimme spricht st am Wortanfang deutsch
        t = re.sub(r"\b(Mister|Missis|Miss) Stapleton(s?)\b", lambda m: {"Mister": "Misters", "Missis": "Mississ", "Miss": "Miss"}[m.group(1)] + "-tehpelten" + m.group(2), t)   # sonst "Schteh-": st am Wortanfang
        t = re.sub(r"\bRegent Street\b", "Riedschent Street", t); t = re.sub(r"\b(\w+) Street\b", r"\1s-triet", t)   # "Street" sonst "Schtreet"
        t = re.sub(r"\b(Mister|Missis) Allen(s?)\b", r"\1 Ällen\2", t); t = re.sub(r"\bAllens\b", "Ällens", t)   # nicht das deutsche Wort "allen"
        t = _AUS_RE.sub(lambda m: AUSSPRACHE_DE[m.group(1)] + m.group(2), t)
    return t

# ---------- Stimmen ----------
PIPER_DATEI = {"thorsten": "de_DE-thorsten-high", "thorsten-m": "de_DE-thorsten-medium", "kerstin": "de_DE-kerstin-low",
               "eva": "de_DE-eva_k-x_low", "karlsson": "de_DE-karlsson-low", "ramona": "de_DE-ramona-low", "emo": "de_DE-thorsten_emotional-medium"}
def in_stuecken(text, hoechstens=180):
    """Teilt einen langen Satz an Satzpausen (; : , Gedankenstrich) in Stücke von höchstens etwa so vielen Zeichen."""
    out = []
    while len(text) > hoechstens:
        cut = -1
        for m in re.finditer(r"[;:,] | - ", text):
            e = m.end()
            if 60 <= e <= hoechstens and len(text) - e >= 40: cut = e
        if cut < 0: break
        out.append(text[:cut].strip()); text = text[cut:].strip()
    out.append(text)
    return out

class Piper:
    def __init__(self, ordner):
        self.ordner, self.v = ordner, {}
    def sprich(self, stimme, text, tempo):
        from piper import PiperVoice, SynthesisConfig
        name, _, sprecher = stimme.partition(":")
        if name not in self.v: self.v[name] = PiperVoice.load(str(self.ordner / f"{PIPER_DATEI[name]}.onnx"))
        v = self.v[name]
        sid = v.config.speaker_id_map.get(sprecher) if sprecher and getattr(v.config, "speaker_id_map", None) else None
        teile = []
        for stueck in in_stuecken(text):                    # lange Sätze verschluckt die Stimme sonst (zu schnell, Wörter fehlen)
            teile += [c.audio_float_array for c in v.synthesize(stueck, SynthesisConfig(length_scale=1 / tempo, speaker_id=sid))]
        return np.concatenate(teile) if teile else np.zeros(1, np.float32), v.config.sample_rate

class Kokoro:
    def __init__(self):
        from kokoro import KPipeline
        self.p = KPipeline(lang_code="b", device=os.environ.get("KOKORO_DEVICE", "cpu"))   # KOKORO_DEVICE=cuda: Grafikkarte
    def sprich(self, stimme, text, tempo):
        teile = [r.audio.numpy() for r in self.p(text, voice=stimme, speed=tempo) if r.audio is not None]
        return np.concatenate(teile) if teile else np.zeros(1, np.float32), 24000

def ffmpeg_pfad(arg):
    for p in (arg, shutil.which("ffmpeg")):
        if p and os.path.exists(p): return p
    raise SystemExit("ffmpeg fehlt (--ffmpeg PFAD)")

def filter_kette(sr, hoehe):
    f = [f"aresample={SR}"] if sr != SR else []
    if abs(hoehe - 1) > 0.01: f = [f"asetrate={int(sr * hoehe)}", f"aresample={SR}", f"atempo={1 / hoehe:.4f}"]
    return ",".join(f) or "anull"

def ffmpeg(ff, audio, sr, filt, ziel=None):
    """float32 mono rein; ohne Ziel float32 mit SR zurück, mit Ziel als Opus-Datei schreiben."""
    cmd = [ff, "-v", "error", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "-", "-af", filt]
    cmd += ["-c:a", "libopus", "-b:a", "40k", "-application", "audio",   # 40k audio statt 24k voip (Nutzer 07.12.: besserer Klang; 64k sprengt die 1-GB-Grenze von GitHub Pages)
            "-y", str(ziel)] if ziel else ["-f", "f32le", "-ar", str(SR), "-"]
    r = subprocess.run(cmd, input=audio.astype(np.float32).tobytes(), capture_output=True, check=True)
    return None if ziel else np.frombuffer(r.stdout, np.float32)

def main():
    arg = sys.argv[1:]
    opt = lambda n, d=None: arg[arg.index(n) + 1] if n in arg else d
    bid = arg[0]
    buch = json.loads((ORDNER / f"{bid}.json").read_text(encoding="utf-8"))
    lang = buch["sprache"]
    ROLLEN[lang] = {**ROLLEN[lang], **BESETZUNG.get(bid, {})}
    if bid in NAMEN:
        PAARE[:] = NAMEN[bid]["paare"]; MAENNLICH.update(NAMEN[bid]["maennlich"]); ICH_ERZAEHLER[0] = NAMEN[bid].get("ich_erzaehler", False)
        LEX[lang].update({w: r for r, ws in NAMEN[bid]["woerter"].items() for w in ws.split()})
    ER_HOLMES[0] = bid.startswith("doyle-sherlock")
    sp = ORDNER / "sprecher" / f"{bid}.json"            # Sprecher je Rede, aus dem Zusammenhang bestimmt (Sprachmodell); fehlt sie, gelten die Wortregeln
    SPRECHER.update(json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {})
    nur_kap = {int(x) for x in opt("--kapitel").split(",")} if opt("--kapitel") else None
    probe = int(opt("--probe", 0))
    ff = None if "--nur-index" in arg else ffmpeg_pfad(opt("--ffmpeg"))
    grenzen = json.loads(subprocess.run(["node", str(ORDNER / "saetze.js"), str(ORDNER / f"{bid}.json")], capture_output=True, check=True, text=True).stdout)
    ziel = ORDNER / "ton" / bid; ziel.mkdir(parents=True, exist_ok=True)
    idx_datei = ziel / "index.json"
    idx = json.loads(idx_datei.read_text(encoding="utf-8")) if idx_datei.exists() else {}
    dateien = {k: v for k, v in idx.get("saetze", {}).items() if (ziel / v).exists()}   # nur Einträge, deren Datei es gibt
    nur_index = "--nur-index" in arg
    piper_ordner = opt("--piper-ordner", os.environ.get("PIPER_VOICES"))
    if lang == "de" and not piper_ordner and not nur_index: raise SystemExit("Piper-Stimmen fehlen: --piper-ordner ORDNER oder PIPER_VOICES")
    motor = None if nur_index else Piper(pathlib.Path(piper_ordner)) if lang == "de" else Kokoro()
    neu = n = 0
    zustand = {}
    for g in grenzen:
        if nur_kap is not None and g["k"] not in nur_kap: continue
        text = buch["kapitel"][g["k"]]["abschnitte"][g["a"]]
        if g["k"] != zustand.get("kap"): zustand.clear(); zustand["kap"] = g["k"]
        L, rollen = rollen_fuer(text, lang, zustand)
        for j in rollen:                                   # vom Sprachmodell zugeordnete Sprecher (sprecher/<buch>.json) gehen vor
            r = SPRECHER.get(f"{g['k']}.{g['a']}.{j}")
            if r in ROLLEN[lang]: rollen[j] = r
        for von, bis in g["s"]:
            n += 1
            if probe and n > probe: break
            satz = text[von:bis]
            key = schluessel_schnell(satz)
            datei = ziel / f"{key}.ogg"
            if datei.exists(): dateien[key] = datei.name; continue
            if nur_index: continue
            stille = np.zeros(int(SR * PAUSE), np.float32)
            teile = []
            for rolle, t in stuecke(text, von, bis, L, rollen):
                stimme, hoehe, tempo = ROLLEN[lang][rolle]
                a, sr = motor.sprich(stimme, sprechtext(t, lang), tempo)
                a = ffmpeg(ff, a, sr, filter_kette(sr, hoehe))
                if teile: teile.append(stille)
                teile.append(a / max(1e-3, float(np.abs(a).max())) * 0.9)
            if not teile: continue
            halb = datei.with_name(datei.stem + ".tmp.ogg")              # erst fertig schreiben, dann umbenennen
            ffmpeg(ff, np.concatenate(teile), SR, "anull", halb); halb.replace(datei)
            dateien[key] = datei.name; neu += 1
            if neu % 50 == 0:
                print(f"{neu} neu gesprochen ({n} Sätze gesehen)", flush=True)
                idx_datei.write_text(json.dumps({**idx, "saetze": dateien}, ensure_ascii=False) + "\n", encoding="utf-8")   # Hörspiel-Angaben (atmo) bleiben
        if probe and n > probe: break
    stimmen = {r: v[0] for r, v in ROLLEN[lang].items()}
    idx_datei.write_text(json.dumps({**idx, "stimmen": {**idx.get("stimmen", {}), **stimmen}, "saetze": dateien}, ensure_ascii=False) + "\n", encoding="utf-8")
    liste = ORDNER / "index.json"                                 # Bücherliste: dieses Buch hat Ton
    eintraege = json.loads(liste.read_text(encoding="utf-8"))
    for e in eintraege:
        if e["id"] == bid: e["ton"] = len(dateien)
    liste.write_text(json.dumps(eintraege, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    groesse = sum(f.stat().st_size for f in ziel.glob("*.ogg"))
    print(f"{bid}: {neu} neu, {len(dateien)} Sätze vertont, {groesse / 1e6:.1f} MB")

if __name__ == "__main__":
    main()
