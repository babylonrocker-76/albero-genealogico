#!/usr/bin/env python3
"""
server.py - Web app dell'albero genealogico (solo libreria standard).

  GET  /                 pagina dell'albero
  GET  /api/albero       albero ricostruito (albero.json)
  GET  /api/manuali      dati inseriti a mano
  PUT  /api/manuali      salva i dati inseriti a mano
  POST /api/ricerca      avvia raccolta in rete + analisi  {cognome, nome, luogo, dal, al, urls}
  POST /api/rianalizza   rifà solo l'analisi (dopo modifiche manuali)
  GET  /api/stato        avanzamento della ricerca in corso
  POST /api/gedcom?nome=file.ged   carica un file GEDCOM (corpo = contenuto del file)
  GET  /albero_offline.html        copia della pagina che funziona senza server

Avvio:  python3 server.py   (variabili: PORTA=5050, DATI=./dati)
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import antenati  # noqa: E402

QUI = os.path.dirname(os.path.abspath(__file__))
DATI = os.path.abspath(os.environ.get("DATI", os.path.join(QUI, "dati")))
PORTA = int(os.environ.get("PORTA", "5050"))
os.makedirs(os.path.join(DATI, "gedcom"), exist_ok=True)

F_ALBERO = os.path.join(DATI, "albero.json")
F_MANUALI = os.path.join(DATI, "manuali.json")
F_RACCOLTA = os.path.join(DATI, "raccolta.json")
F_PARAMETRI = os.path.join(DATI, "ultima_ricerca.json")
# profilo della famiglia: cognome, varianti, luoghi e fonti già impostati (si può sostituire con PROFILO=...)
F_PROFILO = os.environ.get("PROFILO", os.path.join(QUI, "famiglia.json"))
PROFILO = {}
if os.path.exists(F_PROFILO):
    with open(F_PROFILO, encoding="utf-8") as _f:
        PROFILO = json.load(_f)


def parametri_profilo():
    return {"cognome": PROFILO.get("cognome", ""), "luogo": PROFILO.get("luogo_ricerca", ""), "urls": ""}
stato = {"in_corso": False, "fase": "", "log": [], "inizio": None, "fine": None, "errore": None,
         "progresso": None, "esiti": []}
blocco = threading.Lock()


def leggi(percorso, predefinito):
    try:
        with open(percorso, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return predefinito


def scrivi(percorso, dati):
    tmp = percorso + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dati, f, ensure_ascii=False, indent=1)
    os.replace(tmp, percorso)


def esegui(cmd):
    stato["log"].append("$ " + " ".join(os.path.basename(c) if c.endswith(".py") else c for c in cmd[1:]))
    p = subprocess.Popen(cmd, stderr=subprocess.STDOUT, stdout=subprocess.PIPE, text=True, cwd=DATI)
    for riga in p.stdout:
        if riga.startswith("##P "):
            try:
                stato["progresso"] = json.loads(riga[4:])
            except ValueError:
                pass
            continue
        if riga.startswith("##E "):
            try:
                stato["esiti"].append(json.loads(riga[4:]))
            except ValueError:
                pass
            continue
        stato["log"].append(riga.rstrip())
        del stato["log"][:-400]
    if p.wait() != 0:
        raise RuntimeError(f"comando terminato con errore ({p.returncode})")


def lavoro(parametri, solo_analisi):
    try:
        if not solo_analisi:
            stato["fase"] = "raccolta in rete"
            cmd = [sys.executable, os.path.join(QUI, "raccolta.py"), "--cognome", parametri["cognome"],
                   "--out", F_RACCOLTA, "--io", F_MANUALI]
            if PROFILO and os.path.exists(F_PROFILO):
                cmd += ["--profilo", F_PROFILO]
                if parametri["cognome"].lower() == PROFILO.get("cognome", "").lower() and PROFILO.get("varianti"):
                    cmd += ["--varianti", ",".join(PROFILO["varianti"])]
            for k in ("nome", "luogo", "dal", "al"):
                if parametri.get(k):
                    cmd += [f"--{k}", str(parametri[k])]
            urls = [u.strip() for u in parametri.get("urls", "").splitlines() if u.strip().startswith("http")]
            if urls:
                f = os.path.join(DATI, "urls.txt")
                open(f, "w", encoding="utf-8").write("\n".join(urls))
                cmd += ["--urls", f]
            gdir = os.path.join(DATI, "gedcom")
            for g in sorted(os.listdir(gdir)):
                cmd += ["--gedcom", os.path.join(gdir, g)]
            esegui(cmd)
        if not os.path.exists(F_RACCOLTA):
            scrivi(F_RACCOLTA, {"cognome": parametri.get("cognome", ""), "persone": [], "testi": []})
        stato["fase"] = "analisi delle parentele"
        pr = stato.get("progresso") or {"passo": 0, "totale": 0}
        stato["progresso"] = {"passo": pr["totale"], "totale": pr["totale"], "fonte": "Analisi delle parentele",
                              "richiesta": "confronto e incrocio dei dati", "dettaglio": ""}
        esegui([sys.executable, os.path.join(QUI, "analisi.py"), F_RACCOLTA, "--io", F_MANUALI,
                "--out", F_ALBERO, "--html", os.path.join(DATI, "albero_offline.html")]
               + (["--profilo", F_PROFILO] if PROFILO else []))
        stato["fase"] = "completata"
    except Exception as e:
        stato["errore"] = str(e)
        stato["fase"] = "errore"
    finally:
        stato["in_corso"] = False
        stato["fine"] = time.time()


FONTI_TEST = [
    ("WikiTree", "https://api.wikitree.com/api.php?action=searchPerson&LastName=Rossi&limit=1&format=json"),
    ("Wikidata (ricerca)", "https://www.wikidata.org/w/api.php?action=query&list=search&srsearch=Rossi&srlimit=1&format=json"),
    ("Wikidata (SPARQL)", "https://query.wikidata.org/sparql?format=json&query=ASK%7B%7D"),
    ("Wikipedia", "https://it.wikipedia.org/w/api.php?action=query&list=search&srsearch=Rossi&srlimit=1&format=json"),
    ("Internet Archive", "https://archive.org/advancedsearch.php?q=Rossi&fl%5B%5D=identifier&rows=1&output=json"),
    ("Portale Antenati", "https://antenati.cultura.gov.it/"),
    ("Anthropic (lettura AI)", "https://api.anthropic.com/"),
]


def test_connessione():
    import urllib.error
    import urllib.request
    out = []
    for nome, url in FONTI_TEST:
        t0 = time.time()
        voce = {"fonte": nome, "url": url.split("?")[0]}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "AlberoGenealogicoPersonale/1.0 (test)"})
            with urllib.request.urlopen(req, timeout=12) as r:
                r.read(2000)
                voce.update(ok=True, codice=r.status)
        except urllib.error.HTTPError as e:
            # il sito risponde (anche con un errore HTTP): la rete funziona
            voce.update(ok=e.code < 500 or e.code in (503,), codice=e.code, errore=f"HTTP {e.code}")
        except Exception as e:
            voce.update(ok=False, errore=str(getattr(e, "reason", e))[:200])
        voce["ms"] = round((time.time() - t0) * 1000)
        out.append(voce)
    proxy = {k: v for k, v in os.environ.items() if k.lower() in ("http_proxy", "https_proxy", "no_proxy")}
    return {"risultati": out, "proxy": proxy}


def avvia(parametri, solo_analisi=False):
    with blocco:
        if stato["in_corso"]:
            return False
        stato.update(in_corso=True, fase="avvio", log=[], inizio=time.time(), fine=None, errore=None,
                     progresso=None, esiti=[])
    if not os.path.exists(F_MANUALI):
        scrivi(F_MANUALI, {"persone": [], "legami": []})
    if THREAD_OK:
        threading.Thread(target=lavoro, args=(parametri, solo_analisi), daemon=True).start()
    else:
        lavoro(parametri, solo_analisi)  # modalità ridotta: la richiesta attende la fine del lavoro
    return True


class Gestore(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        pass

    def rispondi(self, codice, corpo, tipo="application/json; charset=utf-8"):
        if not isinstance(corpo, bytes):
            corpo = (corpo if isinstance(corpo, str) else json.dumps(corpo, ensure_ascii=False)).encode()
        self.send_response(codice)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def corpo(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self.rispondi(200, open(os.path.join(QUI, "albero_modello.html"), "rb").read(), "text/html; charset=utf-8")
        if u.path == "/api/albero":
            a = leggi(F_ALBERO, None) or {"cognome": "", "persone": [], "genitori": [], "coniugi": [],
                                           "ipotesi": [], "avvisi": [], "fonti_manuali": {}}
            a["ultima_ricerca"] = leggi(F_PARAMETRI, {}) or parametri_profilo()
            a["profilo"] = PROFILO
            a["gedcom_caricati"] = sorted(os.listdir(os.path.join(DATI, "gedcom")))
            return self.rispondi(200, a)
        if u.path == "/api/profilo":
            return self.rispondi(200, PROFILO)
        if u.path == "/api/manuali":
            return self.rispondi(200, leggi(F_MANUALI, {"persone": [], "legami": []}))
        if u.path == "/api/config":
            return self.rispondi(200, {"ai": bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")),
                                       "scrivibile": prova_scrittura(), "dati": DATI})
        if u.path == "/api/antenati/link":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            return self.rispondi(200, antenati.link_ricerca(q.get("cognome", ""), q.get("nome", ""), q.get("luogo", "")))
        if u.path == "/api/antenati/registro":
            url = parse_qs(u.query).get("url", [""])[0]
            if not url.startswith("http"):
                return self.rispondi(400, {"errore": "indirizzo non valido"})
            cache = os.path.join(DATI, "antenati_cache")
            os.makedirs(cache, exist_ok=True)
            f = os.path.join(cache, re.sub(r"[^\w]", "_", url)[-150:] + ".json")
            if os.path.exists(f):
                return self.rispondi(200, open(f, "rb").read())
            try:
                r = antenati.registro(url)
            except Exception as e:
                return self.rispondi(502, {"errore": str(e)})
            scrivi(f, r)
            return self.rispondi(200, r)
        if u.path == "/api/test-connessione":
            return self.rispondi(200, test_connessione())
        if u.path == "/api/stato":
            return self.rispondi(200, stato)
        if u.path == "/albero_offline.html":
            f = os.path.join(DATI, "albero_offline.html")
            if os.path.exists(f):
                return self.rispondi(200, open(f, "rb").read(), "text/html; charset=utf-8")
        if u.path in ("/raccolta.json", "/albero.json"):
            f = os.path.join(DATI, u.path[1:])
            if os.path.exists(f):
                return self.rispondi(200, open(f, "rb").read())
        self.rispondi(404, {"errore": "non trovato"})

    def do_PUT(self):
        if urlparse(self.path).path == "/api/manuali":
            try:
                dati = json.loads(self.corpo())
                assert isinstance(dati.get("persone"), list)
            except Exception:
                return self.rispondi(400, {"errore": "dati non validi"})
            try:
                scrivi(F_MANUALI, dati)
            except OSError as e:
                return self.rispondi(500, {"errore": f"cartella dati non scrivibile: {e}"})
            return self.rispondi(200, {"ok": True})
        self.rispondi(404, {"errore": "non trovato"})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/ricerca":
            try:
                p = json.loads(self.corpo() or b"{}")
            except Exception:
                p = {}
            if not (p.get("cognome") or "").strip():
                return self.rispondi(400, {"errore": "manca il cognome"})
            p["cognome"] = p["cognome"].strip()
            scrivi(F_PARAMETRI, p)
            ok = avvia(p)
            return self.rispondi(200 if ok else 409, {"avviata": ok})
        if u.path == "/api/antenati/leggi":
            try:
                p = json.loads(self.corpo() or b"{}")
                return self.rispondi(200, antenati.leggi_atto(p["immagine"], p.get("indicazioni", "")))
            except Exception as e:
                return self.rispondi(502, {"errore": str(e)})
        if u.path == "/api/rianalizza":
            return self.rispondi(200 if avvia(leggi(F_PARAMETRI, {}), solo_analisi=True) else 409, {"ok": True})
        if u.path == "/api/gedcom":
            nome = re.sub(r"[^\w.-]", "_", parse_qs(u.query).get("nome", ["albero.ged"])[0])
            if not nome.lower().endswith(".ged"):
                nome += ".ged"
            open(os.path.join(DATI, "gedcom", nome), "wb").write(self.corpo())
            return self.rispondi(200, {"ok": True, "file": nome})
        self.rispondi(404, {"errore": "non trovato"})

    def do_DELETE(self):
        u = urlparse(self.path)
        if u.path == "/api/gedcom":
            nome = os.path.basename(parse_qs(u.query).get("nome", [""])[0])
            f = os.path.join(DATI, "gedcom", nome)
            if nome and os.path.exists(f):
                os.remove(f)
            return self.rispondi(200, {"ok": True})
        self.rispondi(404, {"errore": "non trovato"})


def prova_scrittura():
    """os.access non vede i blocchi di SELinux: si prova davvero a scrivere."""
    try:
        f = os.path.join(DATI, ".prova_scrittura")
        with open(f, "w") as x:
            x.write("ok")
        os.remove(f)
        return True
    except OSError:
        return False


def thread_disponibili():
    try:
        t = threading.Thread(target=lambda: None)
        t.start()
        t.join()
        return True
    except RuntimeError:
        return False


THREAD_OK = True


if __name__ == "__main__":
    THREAD_OK = thread_disponibili()
    if THREAD_OK:
        server = ThreadingHTTPServer(("0.0.0.0", PORTA), Gestore)
    else:
        # Docker vecchio con immagine recente: niente thread. Il server risponde a una richiesta
        # alla volta e la ricerca blocca la pagina finché non finisce. Avvia il container con
        # --security-opt seccomp=unconfined (o aggiorna Docker) per la modalità normale.
        print("ATTENZIONE: impossibile creare thread (Docker troppo vecchio?). Modalità ridotta: "
              "avvia con --security-opt seccomp=unconfined o aggiorna Docker.", flush=True)
        server = HTTPServer(("0.0.0.0", PORTA), Gestore)
    if not prova_scrittura():
        print(f"ATTENZIONE: impossibile scrivere in {DATI}. Con SELinux monta il volume con :Z "
              "(es. -v $PWD/dati:/dati:Z) oppure controlla i permessi della cartella.", flush=True)
    seed = os.path.join(QUI, "dati_iniziali.json")
    marc_seed = os.path.join(DATI, ".dati_iniziali_importati")
    if os.path.exists(seed) and not os.path.exists(marc_seed) and prova_scrittura():
        # aggiunge i dati di famiglia di partenza senza toccare quello che è già stato inserito
        base = leggi(F_MANUALI, {"persone": [], "legami": []})
        s_ = leggi(seed, {})
        ids = {p["id"] for p in base.get("persone", [])}
        nuovi = [p for p in s_.get("persone", []) if p["id"] not in ids]
        base.setdefault("persone", []).extend(nuovi)
        base.setdefault("legami", []).extend(l for l in s_.get("legami", []) if l not in base["legami"])
        base.setdefault("coniugi", []).extend(c for c in s_.get("coniugi", []) if c not in base["coniugi"])
        scrivi(F_MANUALI, base)
        open(marc_seed, "w").write(time.strftime("%Y-%m-%d %H:%M"))
        print(f"Dati di famiglia iniziali importati: {len(nuovi)} persone", flush=True)
    marcatore = os.path.join(DATI, ".profilo_" + re.sub(r"\W", "_", PROFILO.get("cognome", "")) + "_v2_avviato")
    if PROFILO.get("cognome") and THREAD_OK and not os.path.exists(marcatore) and prova_scrittura():
        open(marcatore, "w").write(time.strftime("%Y-%m-%d %H:%M"))
        # primo avvio dell'app dedicata: la ricerca parte da sola con i dati del profilo
        print(f"Primo avvio: avvio la ricerca per {PROFILO['cognome']} ({PROFILO.get('sottotitolo', '')})", flush=True)
        scrivi(F_PARAMETRI, parametri_profilo())
        avvia(parametri_profilo())
    print(f"Albero genealogico in ascolto su http://0.0.0.0:{PORTA}  (dati in {DATI})", flush=True)
    server.serve_forever()
