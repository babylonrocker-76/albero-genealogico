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
  GET  /api/famiglie               elenco delle famiglie (alberi separati)
  POST /api/famiglie               nuova famiglia  {cognome, luogo, varianti}

Più famiglie: ogni chiamata accetta ?famiglia=<id>. La famiglia principale (quella di
famiglia.json) usa la cartella dei dati com'era prima; le altre stanno in dati/famiglie/<id>/.

Avvio:  python3 server.py   (variabili: PORTA=5050, DATI=./dati)
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
from http.server import HTTPServer, ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import antenati  # noqa: E402

QUI = os.path.dirname(os.path.abspath(__file__))
VERSIONE = "2026-12-07 · v3 (elimina, fratelli)"   # mostrata nella pagina: serve a capire se il container è aggiornato
DATI = os.path.abspath(os.environ.get("DATI", os.path.join(QUI, "dati")))
PORTA = int(os.environ.get("PORTA", "5050"))
os.makedirs(os.path.join(DATI, "gedcom"), exist_ok=True)

# profilo della famiglia principale: cognome, varianti, luoghi e fonti già impostati (si può sostituire con PROFILO=...)
F_PROFILO = os.environ.get("PROFILO", os.path.join(QUI, "famiglia.json"))
PROFILO = {}
if os.path.exists(F_PROFILO):
    with open(F_PROFILO, encoding="utf-8") as _f:
        PROFILO = json.load(_f)
F_FAMIGLIE = os.path.join(DATI, "famiglie.json")
D_FAMIGLIE = os.path.join(DATI, "famiglie")


def slug(testo):
    t = unicodedata.normalize("NFKD", testo).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-") or "famiglia"


ID_PRINCIPALE = slug(PROFILO.get("cognome", "")) if PROFILO.get("cognome") else "principale"


def indice_famiglie():
    """famiglie.json: elenco delle famiglie e ultima aperta. La principale c'è sempre."""
    ind = leggi(F_FAMIGLIE, None) or {}
    elenco = [f for f in ind.get("elenco", []) if f.get("id") and f["id"] != ID_PRINCIPALE]
    princ = {"id": ID_PRINCIPALE, "titolo": PROFILO.get("titolo") or "Albero genealogico",
             "sottotitolo": PROFILO.get("sottotitolo", ""), "cognome": PROFILO.get("cognome", ""), "principale": True}
    ind["elenco"] = [princ] + elenco
    if ind.get("attiva") not in {f["id"] for f in ind["elenco"]}:
        ind["attiva"] = ID_PRINCIPALE
    return ind


def famiglia(fid=None):
    """Percorsi e profilo di una famiglia. Senza id (o con un id sconosciuto) l'ultima aperta."""
    ind = indice_famiglie()
    ids = {f["id"] for f in ind["elenco"]}
    fid = fid if fid in ids else ind["attiva"]
    if fid == ID_PRINCIPALE:
        cartella, f_prof, prof = DATI, F_PROFILO, PROFILO
    else:
        cartella = os.path.join(D_FAMIGLIE, fid)
        f_prof = os.path.join(cartella, "profilo.json")
        prof = leggi(f_prof, {})
    os.makedirs(os.path.join(cartella, "gedcom"), exist_ok=True)
    return {"id": fid, "cartella": cartella, "profilo": prof,
            "f_profilo": f_prof if prof and os.path.exists(f_prof) else None,
            "albero": os.path.join(cartella, "albero.json"), "manuali": os.path.join(cartella, "manuali.json"),
            "raccolta": os.path.join(cartella, "raccolta.json"),
            "parametri": os.path.join(cartella, "ultima_ricerca.json"), "gedcom": os.path.join(cartella, "gedcom")}


def parametri_profilo(prof=None):
    prof = PROFILO if prof is None else prof
    return {"cognome": prof.get("cognome", ""), "luogo": prof.get("luogo_ricerca", ""), "urls": ""}


def profilo_nuovo(cognome, luogo, varianti):
    """Profilo di partenza per una famiglia nuova, con le fonti generiche già pronte."""
    c, cl = urllib.parse.quote(cognome), urllib.parse.quote(luogo)
    fonti = [
        {"gruppo": "Atti di stato civile (dal 1866)", "nome": f"Portale Antenati: cerca «{cognome}» per nome",
         "descrizione": "Atti indicizzati di tutta Italia (nascite, matrimoni, morti). Da qui si aprono anche le immagini dei registri.",
         "url": f"https://antenati.cultura.gov.it/search-nominative/?cognome={c}"},
        {"gruppo": "Atti di stato civile (dal 1866)", "nome": f"FamilySearch: {cognome}" + (f" a {luogo}" if luogo else ""),
         "descrizione": "Atti indicizzati per nome, gratis con un account. Se trovi poco, togli il luogo dalla ricerca.",
         "url": f"https://www.familysearch.org/search/record/results?q.surname={c}" + (f"&q.anyPlace={cl}" if luogo else "")},
        {"gruppo": "Atti di stato civile (dal 1866)", "nome": f"FamilySearch: {cognome} in tutti gli archivi",
         "descrizione": "Stessa ricerca su tutte le raccolte, utile se la famiglia si è spostata.",
         "url": f"https://www.familysearch.org/search/record/results?q.surname={c}"},
        {"gruppo": "Alberi pubblicati da altri", "nome": "Geni",
         "url": f"https://www.geni.com/search?names=last_name&search_type=people&last_name={c}",
         "descrizione": "Alberi condivisi da altri utenti: utili come traccia, da verificare sugli atti."},
        {"gruppo": "Alberi pubblicati da altri", "nome": "MyHeritage (cognome)",
         "url": f"https://www.myheritage.it/names/{c.lower()}", "descrizione": "Nomi e alberi pubblici con questo cognome."},
        {"gruppo": "Dove vive il cognome", "nome": "Cognomix (diffusione del cognome in Italia)",
         "url": f"https://www.cognomix.it/mappe-dei-cognomi-italiani/{c.upper()}",
         "descrizione": "Mappa dei comuni dove il cognome è più diffuso: aiuta a capire da dove viene la famiglia."},
        {"gruppo": "Dove vive il cognome", "nome": "Necrologi (ricerca web)",
         "url": "https://www.google.com/search?q=" + urllib.parse.quote(f'necrologio "{cognome}"' + (f" {luogo}" if luogo else "")),
         "descrizione": "Necrologi e annunci funebri: danno date, luoghi e nomi dei parenti."},
    ]
    if luogo:
        fonti.insert(1, {"gruppo": "Atti di stato civile (dal 1866)", "nome": f"Portale Antenati: registri di {luogo}",
                         "descrizione": "Cerca il comune e sfoglia i registri anno per anno.",
                         "url": f"https://antenati.cultura.gov.it/search-registry/?localita={cl}"})
        fonti.append({"gruppo": "Prima del 1866: registri parrocchiali", "nome": f"Parrocchie e archivio storico di {luogo}",
                      "descrizione": "Prima dello stato civile gli atti sono nei registri parrocchiali: chiedi all'archivio storico del comune o alla diocesi.",
                      "url": "https://www.google.com/search?q=" + urllib.parse.quote(f"archivio storico comune {luogo} registri parrocchiali")})
    return {
        "titolo": f"Albero dei {cognome}",
        "sottotitolo": f"originari di {luogo}" if luogo else "",
        "cognome": cognome,
        "varianti": varianti,
        "luogo_ricerca": luogo,
        "luoghi_origine": [l.strip() for l in luogo.split(",") if l.strip()],
        "nota_luoghi": "",
        "fonti": fonti,
        "siti_ricerca": [],
        "creata": time.strftime("%Y-%m-%d %H:%M"),
    }


def crea_famiglia(cognome, luogo="", varianti=()):
    ind = indice_famiglie()
    base = slug(cognome + (" " + luogo.split(",")[0] if luogo else ""))
    fid, n, ids = base, 2, {f["id"] for f in ind["elenco"]}
    while fid in ids or os.path.exists(os.path.join(D_FAMIGLIE, fid)):
        fid, n = f"{base}-{n}", n + 1
    prof = profilo_nuovo(cognome, luogo, [v for v in varianti if v and v.lower() != cognome.lower()])
    cartella = os.path.join(D_FAMIGLIE, fid)
    os.makedirs(os.path.join(cartella, "gedcom"), exist_ok=True)
    scrivi(os.path.join(cartella, "profilo.json"), prof)
    scrivi(os.path.join(cartella, "manuali.json"), {"persone": [], "legami": []})
    ind["elenco"].append({"id": fid, "titolo": prof["titolo"], "sottotitolo": prof["sottotitolo"], "cognome": cognome})
    ind["attiva"] = fid
    ind["elenco"] = [f for f in ind["elenco"] if not f.get("principale")]
    scrivi(F_FAMIGLIE, ind)
    return fid


def segna_attiva(fid):
    ind = indice_famiglie()
    if ind["attiva"] != fid and fid in {f["id"] for f in ind["elenco"]}:
        ind["attiva"] = fid
        ind["elenco"] = [f for f in ind["elenco"] if not f.get("principale")]
        try:
            scrivi(F_FAMIGLIE, ind)
        except OSError:
            pass


stato = {"in_corso": False, "famiglia": None, "fase": "", "log": [], "inizio": None, "fine": None, "errore": None,
         "progresso": None, "esiti": [], "mirata": False, "pianificato": None, "storico": [],
         "versione": "", "automatica": True}
blocco = threading.Lock()
_timer = {}   # id famiglia -> threading.Timer dell'aggiornamento automatico
ATTESA_AGGIORNAMENTO = float(os.environ.get("ATTESA_AGGIORNAMENTO", "20"))   # secondi dopo l'ultima modifica


def pianifica_aggiornamento(fam_id, attesa=None):
    """Dopo ogni modifica dei dati a mano: ricerca mirata sui nomi nuovi e nuova analisi.
    Si aspetta che le modifiche si fermino per qualche secondo, così una serie di inserimenti
    fa partire un solo aggiornamento."""
    if not THREAD_OK:
        return
    vecchio = _timer.pop(fam_id, None)
    if vecchio:
        vecchio.cancel()
    attesa = ATTESA_AGGIORNAMENTO if attesa is None else attesa

    def parti():
        _timer.pop(fam_id, None)
        fam = famiglia(fam_id)
        if fam["id"] != fam_id:
            return
        if stato["in_corso"]:
            return pianifica_aggiornamento(fam_id, 30)   # c'è già un lavoro: riprovo dopo
        par = leggi(fam["parametri"], {}) or parametri_profilo(fam["profilo"])
        if not par.get("cognome"):
            par = dict(par, cognome=fam["profilo"].get("cognome", ""))
        if not par.get("cognome"):
            if stato.get("pianificato") == fam_id:
                stato["pianificato"] = None
            return
        print(f"Aggiornamento automatico: ricerca mirata sui nomi aggiunti ({fam_id})", flush=True)
        avvia(fam, par, mirata=True)
    t = threading.Timer(attesa, parti)
    t.daemon = True
    _timer[fam_id] = t
    stato["pianificato"] = fam_id
    t.start()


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


def esegui(cmd, cwd=DATI):
    stato["log"].append("$ " + " ".join(os.path.basename(c) if c.endswith(".py") else c for c in cmd[1:]))
    p = subprocess.Popen(cmd, stderr=subprocess.STDOUT, stdout=subprocess.PIPE, text=True, cwd=cwd)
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


def lavoro(fam, parametri, solo_analisi, mirata=False):
    prof, f_prof, cart = fam["profilo"], fam["f_profilo"], fam["cartella"]
    prima = len(leggi(fam["albero"], {}).get("persone", []))
    _r = leggi(fam["raccolta"], {})
    trovate_prima = len(_r.get("persone", [])) + len(_r.get("testi", []))
    try:
        if not solo_analisi:
            stato["fase"] = "ricerca mirata sui nomi aggiunti" if mirata else "raccolta in rete"
            cmd = [sys.executable, os.path.join(QUI, "raccolta.py"), "--cognome", parametri["cognome"],
                   "--out", fam["raccolta"], "--io", fam["manuali"]] + (["--solo-nuovi"] if mirata else [])
            if f_prof:
                cmd += ["--profilo", f_prof]
                if parametri["cognome"].lower() == prof.get("cognome", "").lower() and prof.get("varianti"):
                    cmd += ["--varianti", ",".join(prof["varianti"])]
            for k in ("nome", "luogo", "dal", "al"):
                if parametri.get(k):
                    cmd += [f"--{k}", str(parametri[k])]
            urls = [u.strip() for u in parametri.get("urls", "").splitlines() if u.strip().startswith("http")]
            if urls:
                f = os.path.join(cart, "urls.txt")
                open(f, "w", encoding="utf-8").write("\n".join(urls))
                cmd += ["--urls", f]
            for g in sorted(os.listdir(fam["gedcom"])):
                cmd += ["--gedcom", os.path.join(fam["gedcom"], g)]
            esegui(cmd, cart)
        if not os.path.exists(fam["raccolta"]):
            scrivi(fam["raccolta"], {"cognome": parametri.get("cognome", ""), "persone": [], "testi": []})
        stato["fase"] = "analisi delle parentele"
        pr = stato.get("progresso") or {"passo": 0, "totale": 0}
        stato["progresso"] = {"passo": pr["totale"], "totale": pr["totale"], "fonte": "Analisi delle parentele",
                              "richiesta": "confronto e incrocio dei dati", "dettaglio": ""}
        esegui([sys.executable, os.path.join(QUI, "analisi.py"), fam["raccolta"], "--io", fam["manuali"],
                "--out", fam["albero"], "--html", os.path.join(cart, "albero_offline.html")]
               + (["--profilo", f_prof] if f_prof else []), cart)
        stato["fase"] = "completata"
    except Exception as e:
        stato["errore"] = str(e)
        stato["fase"] = "errore"
    finally:
        stato["in_corso"] = False
        stato["fine"] = time.time()
        dopo = len(leggi(fam["albero"], {}).get("persone", []))
        _r = leggi(fam["raccolta"], {})
        trovate_dopo = len(_r.get("persone", [])) + len(_r.get("testi", []))
        es = stato.get("esiti") or []
        voce = {"famiglia": fam["id"], "tipo": "analisi" if solo_analisi else "mirata" if mirata else "completa",
                "inizio": stato["inizio"], "fine": stato["fine"], "errore": stato["errore"],
                "richieste": [e["fonte"] + ": " + e["richiesta"] for e in es if e.get("stato") != "non attiva"][:30],
                "interrogazioni": len(es), "trovati": sum(e.get("trovati") or 0 for e in es),
                "con_errore": sum(1 for e in es if e.get("errore")), "persone_prima": prima, "persone_dopo": dopo,
                "nuove_in_rete": max(0, trovate_dopo - trovate_prima),
                "cercati": [] if solo_analisi else ((_r.get("questa_ricerca") or {}).get("nomi", []) + (_r.get("questa_ricerca") or {}).get("cognomi", []))[:20]}
        stato["storico"] = ([voce] + stato["storico"])[:15]
        print(f"Ricerca {voce['tipo']} finita: {voce['interrogazioni']} interrogazioni, {voce['trovati']} risultati, "
              f"{voce['con_errore']} con errore, schede nuove dalla rete {voce['nuove_in_rete']}, persone nell'albero {prima} -> {dopo}" + (f" ERRORE: {stato['errore']}" if stato["errore"] else ""), flush=True)
        try:
            scrivi(os.path.join(fam["cartella"], "storico_ricerche.json"),
                   ([voce] + leggi(os.path.join(fam["cartella"], "storico_ricerche.json"), []))[:50])
        except OSError:
            pass


FONTI_TEST = [
    ("WikiTree", "https://api.wikitree.com/api.php?action=searchPerson&LastName=Rossi&limit=1&format=json"),
    ("Wikidata (ricerca)", "https://www.wikidata.org/w/api.php?action=query&list=search&srsearch=Rossi&srlimit=1&format=json"),
    ("Wikidata (SPARQL)", "https://query.wikidata.org/sparql?format=json&query=ASK%7B%7D"),
    ("Wikipedia", "https://it.wikipedia.org/w/api.php?action=query&list=search&srsearch=Rossi&srlimit=1&format=json"),
    ("Internet Archive", "https://archive.org/advancedsearch.php?q=Rossi&fl%5B%5D=identifier&rows=1&output=json"),
    ("Portale Antenati", "https://antenati.cultura.gov.it/"),
    ("Siti locali (es. Diocesi Orvieto-Todi)", "https://www.diocesiorvietotodi.it/wp-json/wp/v2/search?search=Todi&per_page=1"),
    ("Ricerca web (Brave)", "https://api.search.brave.com/"),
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


def avvia(fam, parametri, solo_analisi=False, mirata=False):
    with blocco:
        if stato["in_corso"]:
            return False
        stato.update(in_corso=True, famiglia=fam["id"], titolo_famiglia=fam["profilo"].get("titolo", ""), fase="avvio", log=[], inizio=time.time(), fine=None, errore=None,
                     progresso=None, esiti=[], mirata=mirata)
        if stato.get("pianificato") == fam["id"]:
            stato["pianificato"] = None
        if not mirata and fam["id"] in _timer:
            _timer.pop(fam["id"]).cancel()   # la ricerca completa comprende già i dati nuovi
    if not os.path.exists(fam["manuali"]):
        scrivi(fam["manuali"], {"persone": [], "legami": []})
    if THREAD_OK:
        threading.Thread(target=lavoro, args=(fam, parametri, solo_analisi, mirata), daemon=True).start()
    else:
        lavoro(fam, parametri, solo_analisi, mirata)  # modalità ridotta: la richiesta attende la fine del lavoro
    return True


class FamigliaSconosciuta(Exception):
    pass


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

    def fam(self):
        fid = parse_qs(urlparse(self.path).query).get("famiglia", [None])[0]
        if fid and fid not in {f["id"] for f in indice_famiglie()["elenco"]}:
            raise FamigliaSconosciuta(fid)   # mai salvare nella famiglia sbagliata
        return famiglia(fid)

    def gestisci(self, metodo):
        try:
            metodo()
        except FamigliaSconosciuta as e:
            self.rispondi(404, {"errore": f"famiglia «{e}» non trovata"})

    def do_GET(self):
        self.gestisci(self._get)

    def do_PUT(self):
        self.gestisci(self._put)

    def do_POST(self):
        self.gestisci(self._post)

    def do_DELETE(self):
        self.gestisci(self._delete)

    def _get(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self.rispondi(200, open(os.path.join(QUI, "albero_modello.html"), "rb").read(), "text/html; charset=utf-8")
        if u.path == "/api/famiglie":
            return self.rispondi(200, indice_famiglie())
        if u.path == "/api/albero":
            fam = self.fam()
            segna_attiva(fam["id"])
            a = leggi(fam["albero"], None) or {"cognome": fam["profilo"].get("cognome", ""), "persone": [], "genitori": [],
                                               "coniugi": [], "ipotesi": [], "avvisi": [], "fonti_manuali": {}}
            a["ultima_ricerca"] = leggi(fam["parametri"], {}) or parametri_profilo(fam["profilo"])
            a["profilo"] = fam["profilo"]
            a["famiglia"] = fam["id"]
            a["famiglie"] = indice_famiglie()["elenco"]
            a["gedcom_caricati"] = sorted(os.listdir(fam["gedcom"]))
            return self.rispondi(200, a)
        if u.path == "/api/profilo":
            return self.rispondi(200, self.fam()["profilo"])
        if u.path == "/api/manuali":
            return self.rispondi(200, leggi(self.fam()["manuali"], {"persone": [], "legami": []}))
        if u.path == "/api/config":
            return self.rispondi(200, {"ai": bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")),
                                       "scrivibile": prova_scrittura(), "dati": DATI, "versione": VERSIONE,
                                       "automatica": THREAD_OK, "attesa": ATTESA_AGGIORNAMENTO,
                                       "web": bool(os.environ.get("BRAVE_API_KEY"))})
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
            if not stato["storico"]:   # dopo un riavvio: lo storico salvato della famiglia aperta
                stato["storico"] = leggi(os.path.join(self.fam()["cartella"], "storico_ricerche.json"), [])[:15]
            return self.rispondi(200, dict(stato, versione=VERSIONE, automatica=THREAD_OK))
        if u.path == "/albero_offline.html":
            f = os.path.join(self.fam()["cartella"], "albero_offline.html")
            if os.path.exists(f):
                return self.rispondi(200, open(f, "rb").read(), "text/html; charset=utf-8")
        if u.path in ("/raccolta.json", "/albero.json"):
            f = os.path.join(self.fam()["cartella"], u.path[1:])
            if os.path.exists(f):
                return self.rispondi(200, open(f, "rb").read())
        self.rispondi(404, {"errore": "non trovato"})

    def _put(self):
        if urlparse(self.path).path == "/api/manuali":
            fam = self.fam()
            try:
                dati = json.loads(self.corpo())
                assert isinstance(dati.get("persone"), list)
            except Exception:
                return self.rispondi(400, {"errore": "dati non validi"})
            try:
                scrivi(fam["manuali"], dati)
            except OSError as e:
                return self.rispondi(500, {"errore": f"cartella dati non scrivibile: {e}"})
            if parse_qs(urlparse(self.path).query).get("aggiorna", ["1"])[0] != "0":
                pianifica_aggiornamento(fam["id"])
                print(f"Dati a mano salvati ({len(dati['persone'])} persone): aggiornamento automatico tra "
                      f"{ATTESA_AGGIORNAMENTO:.0f} s" if THREAD_OK else "Dati a mano salvati (modalità ridotta: niente aggiornamento automatico)", flush=True)
            return self.rispondi(200, {"ok": True, "aggiornamento_tra": ATTESA_AGGIORNAMENTO if THREAD_OK else None})
        self.rispondi(404, {"errore": "non trovato"})

    def _post(self):
        u = urlparse(self.path)
        if u.path == "/api/ricerca":
            try:
                p = json.loads(self.corpo() or b"{}")
            except Exception:
                p = {}
            if not (p.get("cognome") or "").strip():
                return self.rispondi(400, {"errore": "manca il cognome"})
            p["cognome"] = p["cognome"].strip()
            fam = self.fam()
            if stato["in_corso"]:
                return self.rispondi(409, {"avviata": False, "famiglia": stato.get("famiglia")})
            scrivi(fam["parametri"], p)
            ok = avvia(fam, p)
            return self.rispondi(200 if ok else 409, {"avviata": ok})
        if u.path == "/api/antenati/leggi":
            try:
                p = json.loads(self.corpo() or b"{}")
                return self.rispondi(200, antenati.leggi_atto(p["immagine"], p.get("indicazioni", "")))
            except Exception as e:
                return self.rispondi(502, {"errore": str(e)})
        if u.path == "/api/aggiorna":
            # «Cerca ora i nomi aggiunti»: ricerca mirata subito, senza aspettare
            fam = self.fam()
            if stato["in_corso"]:
                pianifica_aggiornamento(fam["id"], 5)
                return self.rispondi(200, {"ok": True, "in_coda": True})
            if THREAD_OK:
                pianifica_aggiornamento(fam["id"], 0.2)
                return self.rispondi(200, {"ok": True})
            par = leggi(fam["parametri"], {}) or parametri_profilo(fam["profilo"])
            ok = avvia(fam, par, mirata=True)   # modalità ridotta: la richiesta aspetta la fine
            return self.rispondi(200 if ok else 409, {"ok": ok})
        if u.path == "/api/rianalizza":
            fam = self.fam()
            ok = avvia(fam, leggi(fam["parametri"], {}) or parametri_profilo(fam["profilo"]), solo_analisi=True)
            return self.rispondi(200 if ok else 409, {"ok": ok})
        if u.path == "/api/famiglie":
            try:
                p = json.loads(self.corpo() or b"{}")
            except Exception:
                p = {}
            cognome = re.sub(r"\s+", " ", str(p.get("cognome") or "")).strip()
            luogo = re.sub(r"\s+", " ", str(p.get("luogo") or "")).strip()
            varianti = [v.strip() for v in re.split(r"[,;\n]", str(p.get("varianti") or "")) if v.strip()]
            if not cognome:
                return self.rispondi(400, {"errore": "manca il cognome"})
            try:
                fid = crea_famiglia(cognome, luogo, varianti)
            except OSError as e:
                return self.rispondi(500, {"errore": f"cartella dati non scrivibile: {e}"})
            fam = famiglia(fid)
            avviata = False
            if p.get("avvia", True):
                par = parametri_profilo(fam["profilo"])
                scrivi(fam["parametri"], par)
                avviata = avvia(fam, par)
            return self.rispondi(200, {"ok": True, "id": fid, "ricerca_avviata": avviata})
        if u.path == "/api/gedcom":
            nome = re.sub(r"[^\w.-]", "_", parse_qs(u.query).get("nome", ["albero.ged"])[0])
            if not nome.lower().endswith(".ged"):
                nome += ".ged"
            open(os.path.join(self.fam()["gedcom"], nome), "wb").write(self.corpo())
            return self.rispondi(200, {"ok": True, "file": nome})
        self.rispondi(404, {"errore": "non trovato"})

    def _delete(self):
        u = urlparse(self.path)
        if u.path == "/api/gedcom":
            nome = os.path.basename(parse_qs(u.query).get("nome", [""])[0])
            f = os.path.join(self.fam()["gedcom"], nome)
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
        f_man = os.path.join(DATI, "manuali.json")   # solo nella famiglia principale (Passagrilli)
        base = leggi(f_man, {"persone": [], "legami": []})
        s_ = leggi(seed, {})
        ids = {p["id"] for p in base.get("persone", [])}
        nuovi = [p for p in s_.get("persone", []) if p["id"] not in ids]
        base.setdefault("persone", []).extend(nuovi)
        base.setdefault("legami", []).extend(l for l in s_.get("legami", []) if l not in base["legami"])
        base.setdefault("coniugi", []).extend(c for c in s_.get("coniugi", []) if c not in base["coniugi"])
        scrivi(f_man, base)
        open(marc_seed, "w").write(time.strftime("%Y-%m-%d %H:%M"))
        print(f"Dati di famiglia iniziali importati: {len(nuovi)} persone", flush=True)
    marcatore = os.path.join(DATI, ".profilo_" + re.sub(r"\W", "_", PROFILO.get("cognome", "")) + "_v3_avviato")
    if PROFILO.get("cognome") and THREAD_OK and not os.path.exists(marcatore) and prova_scrittura():
        open(marcatore, "w").write(time.strftime("%Y-%m-%d %H:%M"))
        # primo avvio dell'app dedicata: la ricerca parte da sola con i dati del profilo
        print(f"Primo avvio: avvio la ricerca per {PROFILO['cognome']} ({PROFILO.get('sottotitolo', '')})", flush=True)
        princ = famiglia(ID_PRINCIPALE)
        scrivi(princ["parametri"], parametri_profilo())
        avvia(princ, parametri_profilo())
    print(f"Albero genealogico [{VERSIONE}] in ascolto su http://0.0.0.0:{PORTA}  (dati in {DATI})", flush=True)
    print("Ricerca automatica sui nomi aggiunti: " + (f"attiva ({ATTESA_AGGIORNAMENTO:.0f} s dopo l'ultima modifica)" if THREAD_OK
          else "NON disponibile in modalità ridotta"), flush=True)
    server.serve_forever()
