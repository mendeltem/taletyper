// Gibt die Satzgrenzen eines Buchs aus, genau wie die Seite sie beim Tippen findet (splitSentences aus ../index.html).
// Aufruf: node buecher/saetze.js buecher/<id>.json  ->  JSON [{k, a, s: [[von, bis], ...]}, ...]
const fs = require("fs"), path = require("path");
const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const a = html.indexOf("const SATZ_ABK"), b = html.indexOf("const voiceLang");   // Abkürzungsliste + splitSentences
const splitSentences = new Function(html.slice(a, b) + "; return splitSentences;")();
const buch = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const out = [];
buch.kapitel.forEach((kap, k) => kap.abschnitte.forEach((t, i) => out.push({ k, a: i, s: splitSentences(t) })));
process.stdout.write(JSON.stringify(out));
