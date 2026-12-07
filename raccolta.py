#!/usr/bin/env python3
"""
raccolta.py - Raccoglie in rete informazioni genealogiche su un cognome.

Fonti usate (solo accessi pubblici e consentiti):
  * WikiTree   - API pubblica ufficiale (api.wikitree.com), profili pubblici
  * Wikidata   - endpoint SPARQL pubblico (persone note con quel cognome)
  * Pagine web che indichi tu (necrologi, articoli, pagine di comuni/parrocchie):
                 scaricate solo se robots.txt lo consente, con pausa tra le richieste
  * File GEDCOM esportati da FamilySearch, Geni, MyHeritage, Ancestry...
                 (questi siti vietano lo scraping automatico nei termini d'uso:
                  si esporta il proprio albero dal sito e lo si importa qui)

Solo libreria standard di Python 3.8+, nessuna installazione richiesta.

Esempi:
  python3 raccolta.py --cognome Esposito
  python3 raccolta.py --cognome Esposito --luogo Napoli --dal 1800 --al 1950
  python3 raccolta.py --cognome Esposito --urls pagine.txt --gedcom familysearch.ged
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from html.parser import HTMLParser

UA = "AlberoGenealogicoPersonale/1.0 (uso personale, non commerciale)"
PAUSA = 2.0  # secondi tra una richiesta e l'altra verso lo stesso sito
PAUSA_SITO = {"api.wikitree.com": 4.0}   # WikiTree limita molto le richieste: andiamo piano
APP_ID = "AlberoGenealogicoPersonale"     # WikiTree chiede un appId: senza, i limiti sono molto stretti
BLOCCATI = set()                          # siti che continuano a rispondere 429: non insistiamo
_ultimo_accesso = {}
ESITI = []          # riepilogo per fonte: cosa è stato chiesto e con quale risultato
ULTIMO_ERRORE = [None]


PROG = {"passo": 0, "totale": 1, "fonte": "", "richiesta": "", "dettaglio": ""}


def _emetti(tipo, dati):
    """Righe lette dal server per la barra di avanzamento (prefisso ##P / ##E)."""
    print(f"##{tipo} " + json.dumps(dati, ensure_ascii=False), file=sys.stderr, flush=True)


def passo(fonte, richiesta):
    PROG.update(passo=PROG["passo"] + 1, fonte=fonte, richiesta=richiesta, dettaglio="")
    PROG["totale"] = max(PROG["totale"], PROG["passo"])
    _emetti("P", PROG)


def dettaglio(testo):
    PROG["dettaglio"] = testo
    _emetti("P", PROG)


def esito(fonte, richiesta, trovati, errore=None, nota="", stato=None):
    stato = stato or ("errore" if errore else ("ok" if trovati else "nessun risultato"))
    ESITI.append({"fonte": fonte, "richiesta": richiesta, "trovati": trovati, "stato": stato,
                  "errore": errore, "nota": nota})
    _emetti("E", ESITI[-1])
    log(f"  -> {fonte} [{richiesta}]: " + (f"ERRORE {errore}" if errore else f"{trovati} risultati"))
_robots = {}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z ]", "", s.lower()).strip()


# --------------------------------------------------------------------------- rete
def consentito(url):
    p = urllib.parse.urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        rp.set_url(base + "/robots.txt")
        try:
            rp.read()
        except Exception:
            rp = None  # robots.txt irraggiungibile: procediamo con cautela
        _robots[base] = rp
    rp = _robots[base]
    return True if rp is None else rp.can_fetch(UA, url)


def scarica(url, rispetta_robots=True, timeout=30, intestazioni=None):
    if rispetta_robots and not consentito(url):
        log(f"  [robots.txt] accesso non consentito, salto: {url}")
        return None
    host = urllib.parse.urlparse(url).netloc
    if host in BLOCCATI:
        ULTIMO_ERRORE[0] = f"{host} sta limitando le richieste (429): saltato, riprova più tardi"
        return None
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "it,en", **(intestazioni or {})})
    ULTIMO_ERRORE[0] = None
    for tentativo in range(4):
        attesa = PAUSA_SITO.get(host, PAUSA) - (time.time() - _ultimo_accesso.get(host, 0))
        if attesa > 0:
            time.sleep(attesa)
        _ultimo_accesso[host] = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                cs = r.headers.get_content_charset() or "utf-8"
                return r.read().decode(cs, "replace")
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and tentativo < 3:
                ra = e.headers.get("Retry-After", "")
                pausa = min(90, int(ra)) if ra.isdigit() else (10, 30, 60)[tentativo]
                log(f"  {host} risponde {e.code} (troppe richieste): attendo {pausa} s e riprovo ({tentativo + 1}/3)")
                if PROG["fonte"]:
                    dettaglio(f"{host} chiede di rallentare: attendo {pausa} s ({tentativo + 1}/3)")
                time.sleep(pausa)
                continue
            if e.code == 429:
                BLOCCATI.add(host)
            ULTIMO_ERRORE[0] = f"HTTP {e.code} {e.reason}"[:200]
            log(f"  errore su {url}: {e}")
            return None
        except Exception as e:
            ULTIMO_ERRORE[0] = str(e)[:200]
            log(f"  errore su {url}: {e}")
            return None
    return None


# --------------------------------------------------------------------------- WikiTree
WT_API = "https://api.wikitree.com/api.php"
WT_CAMPI = ("Id,Name,FirstName,MiddleName,LastNameAtBirth,LastNameCurrent,Gender,"
            "BirthDate,DeathDate,BirthLocation,DeathLocation,Father,Mother")


def _wt_persona(p):
    def data(d):
        return None if not d or d.startswith("0000") else d.replace("-00", "")
    pid = f"wikitree:{p.get('Id')}"
    return {
        "id": pid,
        "nome": " ".join(x for x in [p.get("FirstName"), p.get("MiddleName")] if x),
        "cognome": p.get("LastNameAtBirth") or p.get("LastNameCurrent") or "",
        "sesso": {"Male": "M", "Female": "F"}.get(p.get("Gender"), ""),
        "nascita": {"data": data(p.get("BirthDate")), "luogo": p.get("BirthLocation") or None},
        "morte": {"data": data(p.get("DeathDate")), "luogo": p.get("DeathLocation") or None},
        "padre": f"wikitree:{p['Father']}" if p.get("Father") else None,
        "madre": f"wikitree:{p['Mother']}" if p.get("Mother") else None,
        "fonte": "WikiTree",
        "url": f"https://www.wikitree.com/wiki/{p.get('Name')}" if p.get("Name") else None,
    }


def wikitree(cognome, nome=None, luogo=None, max_profili=200, profondita=6, max_antenati=40):
    """Profili pubblici WikiTree. Il luogo NON filtra la ricerca (troppo restrittivo):
    i profili vengono ordinati mettendo prima quelli del luogo indicato."""
    log(f"WikiTree: ricerca del cognome «{cognome}»...")
    persone = {}
    q = {"action": "searchPerson", "LastName": cognome, "limit": 100,
         "fields": WT_CAMPI, "format": "json", "appId": APP_ID}
    if nome:
        q["FirstName"] = nome
    errore = None
    for start in range(0, max_profili, 100):
        q["start"] = start
        txt = scarica(WT_API + "?" + urllib.parse.urlencode(q), rispetta_robots=False)
        if not txt:
            errore = ULTIMO_ERRORE[0] or "risposta vuota"
            break
        try:
            dati = json.loads(txt)
            blocco = dati[0] if isinstance(dati, list) else dati
            if blocco.get("status") not in (0, "0", None, ""):
                errore = f"WikiTree: {blocco.get('status')}"
            trovati = blocco.get("matches") or []
        except Exception as e:
            errore = f"risposta non valida: {e}"
            break
        for p in trovati:
            persone[f"wikitree:{p.get('Id')}"] = _wt_persona(p)
        if len(trovati) < 100:
            break
    esito("WikiTree", cognome + (f", nome {nome}" if nome else ""), len(persone), errore)
    if not persone:
        return []
    lu = norm(luogo) if luogo else ""
    ordine = sorted(persone, key=lambda k: 0 if lu and lu in norm((persone[k]["nascita"] or {}).get("luogo")) else 1)
    log(f"  recupero gli antenati dei primi {min(max_antenati, len(ordine))} profili...")
    prima = len(persone)
    for i, pid in enumerate(ordine[:max_antenati]):
        dettaglio(f"antenati del profilo {i + 1} di {min(max_antenati, len(ordine))}")
        key = persone[pid]["url"].rsplit("/", 1)[-1] if persone[pid]["url"] else pid.split(":")[1]
        q2 = {"action": "getAncestors", "key": key, "depth": profondita,
              "fields": WT_CAMPI, "format": "json", "appId": APP_ID}
        txt = scarica(WT_API + "?" + urllib.parse.urlencode(q2), rispetta_robots=False)
        try:
            for a in (json.loads(txt)[0].get("ancestors") or []):
                persone.setdefault(f"wikitree:{a.get('Id')}", _wt_persona(a))
        except Exception:
            pass
    if len(persone) > prima:
        esito("WikiTree (antenati)", f"antenati dei profili {cognome}", len(persone) - prima)
    return list(persone.values())


def varianti(cognome, massimo=8):
    """Varianti grafiche frequenti nei cognomi italiani: vocale finale, doppie/scempie.
    Passagrilli -> Passagrillo, Passagrilla, Pasagrilli, Passagrili, ..."""
    c = cognome.strip()
    if len(c) < 4:
        return []
    out = []
    radice, finale = (c[:-1], c[-1]) if c[-1].lower() in "aeiou" else (c, "")
    if finale:
        out += [radice + v for v in "ioae" if v != finale.lower()]
    # una doppia alla volta diventa scempia
    for m in re.finditer(r"([b-df-hj-np-tv-z])\1", c, re.I):
        out.append(c[:m.start()] + c[m.start()] + c[m.end():])
    tutte_scempie = re.sub(r"([b-df-hj-np-tv-z])\1", r"\1", c, flags=re.I)
    if tutte_scempie != c:
        out.append(tutte_scempie)
    visti, finali = {c.lower()}, []
    for v in out:
        if v.lower() not in visti:
            visti.add(v.lower())
            finali.append(v)
    return finali[:massimo]


# --------------------------------------------------------------------------- Wikidata
WD_SPARQL = "https://query.wikidata.org/sparql"


def wikidata(cognome):
    log("Wikidata: ricerca persone con questo cognome...")
    c = cognome.replace('"', "")
    query = f"""
SELECT ?p ?pLabel ?nomeLabel ?sesso ?nascita ?morte ?luogoNLabel ?luogoMLabel ?padre ?madre ?coniuge WHERE {{
  ?cog wdt:P31/wdt:P279* wd:Q101352; rdfs:label "{c}"@it.
  ?p wdt:P734 ?cog; wdt:P31 wd:Q5.
  OPTIONAL {{ ?p wdt:P735 ?nome }}
  OPTIONAL {{ ?p wdt:P21 ?sesso }}
  OPTIONAL {{ ?p wdt:P569 ?nascita }}
  OPTIONAL {{ ?p wdt:P570 ?morte }}
  OPTIONAL {{ ?p wdt:P19 ?luogoN }}
  OPTIONAL {{ ?p wdt:P20 ?luogoM }}
  OPTIONAL {{ ?p wdt:P22 ?padre }}
  OPTIONAL {{ ?p wdt:P25 ?madre }}
  OPTIONAL {{ ?p wdt:P26 ?coniuge }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "it,en". }}
}} LIMIT 2000"""
    url = WD_SPARQL + "?" + urllib.parse.urlencode({"query": query, "format": "json"})
    txt = scarica(url, rispetta_robots=False, timeout=90)
    if not txt:
        esito("Wikidata (cognome)", cognome, 0, ULTIMO_ERRORE[0] or "risposta vuota")
        return []
    persone = {}
    for r in json.loads(txt)["results"]["bindings"]:
        v = lambda k: r.get(k, {}).get("value")
        qid = v("p").rsplit("/", 1)[-1]
        pid = f"wikidata:{qid}"
        label = v("pLabel") or ""
        nome = v("nomeLabel") or label.replace(cognome, "").strip()
        p = persone.setdefault(pid, {
            "id": pid, "nome": nome, "cognome": cognome,
            "sesso": {"Q6581097": "M", "Q6581072": "F"}.get((v("sesso") or "").rsplit("/", 1)[-1], ""),
            "nascita": {"data": (v("nascita") or "")[:10] or None, "luogo": v("luogoNLabel")},
            "morte": {"data": (v("morte") or "")[:10] or None, "luogo": v("luogoMLabel")},
            "padre": None, "madre": None, "coniugi": [],
            "fonte": "Wikidata", "url": v("p"),
        })
        if v("padre"):
            p["padre"] = "wikidata:" + v("padre").rsplit("/", 1)[-1]
        if v("madre"):
            p["madre"] = "wikidata:" + v("madre").rsplit("/", 1)[-1]
        if v("coniuge"):
            cid = "wikidata:" + v("coniuge").rsplit("/", 1)[-1]
            if cid not in p["coniugi"]:
                p["coniugi"].append(cid)
    esito("Wikidata (cognome)", cognome, len(persone))
    return list(persone.values())


WD_API = "https://www.wikidata.org/w/api.php"


def wikidata_testo(cognome, gia=()):
    """Ricerca a testo libero tra le persone di Wikidata (molte schede non hanno il campo «cognome»)."""
    log(f"Wikidata: ricerca a testo libero «{cognome}»...")
    q = {"action": "query", "list": "search", "srsearch": f'"{cognome}" haswbstatement:P31=Q5',
         "srlimit": 50, "format": "json"}
    txt = scarica(WD_API + "?" + urllib.parse.urlencode(q), rispetta_robots=False)
    if not txt:
        esito("Wikidata (testo libero)", cognome, 0, ULTIMO_ERRORE[0] or "risposta vuota")
        return []
    ids = [r["title"] for r in json.loads(txt).get("query", {}).get("search", []) if f"wikidata:{r['title']}" not in gia]
    persone = []
    for i in range(0, len(ids), 50):
        q = {"action": "wbgetentities", "ids": "|".join(ids[i:i + 50]), "props": "labels|claims",
             "languages": "it|en", "format": "json"}
        txt = scarica(WD_API + "?" + urllib.parse.urlencode(q), rispetta_robots=False)
        if not txt:
            continue
        for qid, e in json.loads(txt).get("entities", {}).items():
            label = (e.get("labels", {}).get("it") or e.get("labels", {}).get("en") or {}).get("value", "")
            if norm(cognome) not in norm(label):
                continue
            cl = e.get("claims", {})

            def val(prop):
                try:
                    return cl[prop][0]["mainsnak"]["datavalue"]["value"]
                except (KeyError, IndexError, TypeError):
                    return None

            def data(prop):
                v = val(prop)
                return v["time"].lstrip("+")[:10].replace("-00", "") if isinstance(v, dict) and "time" in v else None

            def ref(prop):
                v = val(prop)
                return "wikidata:" + v["id"] if isinstance(v, dict) and "id" in v else None
            parti = label.split()
            persone.append({
                "id": f"wikidata:{qid}", "nome": " ".join(w for w in parti if norm(w) != norm(cognome)),
                "cognome": cognome, "sesso": {"Q6581097": "M", "Q6581072": "F"}.get((val("P21") or {}).get("id"), ""),
                "nascita": {"data": data("P569"), "luogo": None}, "morte": {"data": data("P570"), "luogo": None},
                "padre": ref("P22"), "madre": ref("P25"), "coniugi": [x for x in [ref("P26")] if x],
                "fonte": "Wikidata", "url": f"https://www.wikidata.org/wiki/{qid}",
            })
    esito("Wikidata (testo libero)", cognome, len(persone))
    return persone


# --------------------------------------------------------------------------- menzioni (non persone)
def menzioni(cognome):
    """Pagine che citano il cognome: utili per leggere a mano, non entrano nell'albero da sole."""
    out = []
    log(f"Wikipedia e Internet Archive: menzioni di «{cognome}»...")
    q = {"action": "query", "list": "search", "srsearch": f'"{cognome}"', "srlimit": 20, "format": "json"}
    txt = scarica("https://it.wikipedia.org/w/api.php?" + urllib.parse.urlencode(q), rispetta_robots=False)
    n = 0
    if txt:
        for r in json.loads(txt).get("query", {}).get("search", []):
            out.append({"fonte": "Wikipedia", "titolo": r["title"],
                        "estratto": re.sub(r"<[^>]+>", "", r.get("snippet", "")),
                        "url": "https://it.wikipedia.org/wiki/" + urllib.parse.quote(r["title"].replace(" ", "_"))})
            n += 1
    esito("Wikipedia (menzioni)", cognome, n, None if txt else (ULTIMO_ERRORE[0] or "risposta vuota"))
    q = {"q": f'"{cognome}"', "fl[]": ["identifier", "title", "date", "mediatype"], "rows": 30, "output": "json"}
    txt = scarica("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(q, doseq=True), rispetta_robots=False)
    n = 0
    if txt:
        try:
            for d in json.loads(txt)["response"]["docs"]:
                out.append({"fonte": "Internet Archive", "titolo": d.get("title"), "estratto": str(d.get("date", ""))[:10],
                            "url": "https://archive.org/details/" + d["identifier"]})
                n += 1
        except Exception:
            pass
    esito("Internet Archive (documenti)", cognome, n, None if txt else (ULTIMO_ERRORE[0] or "risposta vuota"))
    return out


# --------------------------------------------------------------------------- GEDCOM
def gedcom(percorso):
    log(f"GEDCOM: importo {percorso}")
    righe = open(percorso, encoding="utf-8-sig", errors="replace").read().splitlines()
    indi, fam, cur, sub = {}, {}, None, None
    for riga in righe:
        m = re.match(r"\s*(\d+)\s+(@[^@]+@\s+)?(\w+)\s*(.*)", riga)
        if not m:
            continue
        liv, xref, tag, val = int(m.group(1)), (m.group(2) or "").strip(), m.group(3), m.group(4).strip()
        if liv == 0:
            sub = None
            if tag == "INDI":
                cur = indi.setdefault(xref, {"xref": xref, "fams": [], "famc": []})
            elif tag == "FAM":
                cur = fam.setdefault(xref, {"figli": []})
            else:
                cur = None
            continue
        if cur is None:
            continue
        if liv == 1:
            sub = tag
            if tag == "NAME":
                parti = re.match(r"([^/]*)/([^/]*)/", val + "//")
                cur["nome"], cur["cognome"] = parti.group(1).strip(), parti.group(2).strip()
            elif tag == "SEX":
                cur["sesso"] = val[:1]
            elif tag == "FAMS":
                cur["fams"].append(val)
            elif tag == "FAMC":
                cur["famc"].append(val)
            elif tag in ("HUSB", "WIFE"):
                cur[tag] = val
            elif tag == "CHIL":
                cur["figli"].append(val)
        elif liv == 2 and sub in ("BIRT", "DEAT", "BAPM", "CHR", "BURI") and tag in ("DATE", "PLAC"):
            ev = "nascita" if sub in ("BIRT", "BAPM", "CHR") else "morte"
            cur.setdefault(ev, {})
            cur[ev].setdefault("data" if tag == "DATE" else "luogo", val)
    out = []
    for x, p in indi.items():
        padre = madre = None
        for fc in p["famc"]:
            f = fam.get(fc, {})
            padre = padre or f.get("HUSB")
            madre = madre or f.get("WIFE")
        coniugi = []
        for fs in p["fams"]:
            f = fam.get(fs, {})
            for k in ("HUSB", "WIFE"):
                if f.get(k) and f[k] != x:
                    coniugi.append("gedcom:" + f[k])
        out.append({
            "id": "gedcom:" + x, "nome": p.get("nome", ""), "cognome": p.get("cognome", ""),
            "sesso": p.get("sesso", ""),
            "nascita": {"data": gedcom_data(p.get("nascita", {}).get("data")), "luogo": p.get("nascita", {}).get("luogo")},
            "morte": {"data": gedcom_data(p.get("morte", {}).get("data")), "luogo": p.get("morte", {}).get("luogo")},
            "padre": "gedcom:" + padre if padre else None,
            "madre": "gedcom:" + madre if madre else None,
            "coniugi": coniugi, "fonte": f"GEDCOM ({percorso})", "url": None,
        })
    esito("File GEDCOM", os.path.basename(percorso), len(out))
    return out


MESI = {m: i for i, m in enumerate(
    "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}


def gedcom_data(s):
    if not s:
        return None
    m = re.search(r"(?:(\d{1,2})\s+)?(?:([A-Z]{3})\s+)?(\d{4})", s.upper())
    if not m:
        return None
    g, mese, a = m.groups()
    if mese in MESI and g:
        return f"{a}-{MESI[mese]:02d}-{int(g):02d}"
    if mese in MESI:
        return f"{a}-{MESI[mese]:02d}"
    return a


# --------------------------------------------------------------------------- pagine web
class _Testo(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parti, self.titolo, self._salta, self._in_title = [], "", 0, False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "nav", "footer"):
            self._salta += 1
        if tag == "title":
            self._in_title = True
        if tag in ("p", "br", "div", "li", "h1", "h2", "h3", "tr"):
            self.parti.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "nav", "footer") and self._salta:
            self._salta -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, d):
        if self._in_title:
            self.titolo += d
        elif not self._salta:
            self.parti.append(d)


def _paragrafi_utili(testo, cognomi):
    par = testo.split("\n")
    utili = set()
    for i, riga in enumerate(par):
        if any(norm(c) in norm(riga) for c in cognomi):
            utili.update(range(max(0, i - 2), min(len(par), i + 3)))
    return "\n".join(par[i] for i in sorted(utili))


GIA_LETTE = set()


def pagine(urls, cognome, fonte="Pagine web indicate", cognomi=None, rispetta_robots=True):
    """Scarica le pagine (se robots.txt lo consente) e tiene i paragrafi che citano il cognome."""
    cognomi = cognomi or [cognome]
    log(f"{fonte}: {len(urls)} indirizzi da leggere")
    out = []
    for i, u in enumerate(urls):
        if u in GIA_LETTE:
            continue
        GIA_LETTE.add(u)
        dettaglio(f"pagina {i + 1} di {len(urls)}")
        html = scarica(u, rispetta_robots=rispetta_robots)
        if not html:
            continue
        p = _Testo()
        try:
            p.feed(html)
        except Exception:
            continue
        testo = re.sub(r"[ \t]+", " ", "".join(p.parti))
        testo = re.sub(r"\n\s*\n+", "\n", testo).strip()
        if not any(norm(c) in norm(testo) for c in cognomi):
            log(f"  il cognome non compare, scarto: {u}")
            continue
        out.append({"url": u, "titolo": re.sub(r"\s+", " ", p.titolo).strip(), "fonte": fonte,
                    "testo": _paragrafi_utili(testo, cognomi)[:6000]})
    esito(fonte, f"{len(urls)} indirizzi", len(out))
    return out


# --------------------------------------------------------------------------- siti locali
def _pulisci_html(s):
    import html as _h
    return _h.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def siti_locali(cognomi, siti, max_per_sito=15):
    """Siti del territorio (diocesi, giornali locali, onoranze funebri) che usano WordPress:
    la loro ricerca interna è pubblica (/wp-json/wp/v2/search). Restituisce gli articoli trovati."""
    trovati = []
    for s in siti:
        base = s["url"].rstrip("/")
        nome = s.get("nome") or urllib.parse.urlparse(base).netloc
        passo("Siti locali", nome)
        n = 0
        errore = None
        for c in cognomi:
            url = base + "/wp-json/wp/v2/search?" + urllib.parse.urlencode({"search": c, "per_page": 50})
            txt = scarica(url)
            if not txt:
                errore = ULTIMO_ERRORE[0] or "robots.txt non consente la ricerca o il sito non risponde"
                continue
            try:
                risultati = json.loads(txt)
            except ValueError:
                errore = "la ricerca del sito non risponde in formato WordPress"
                continue
            for r in risultati[:max_per_sito] if isinstance(risultati, list) else []:
                if r.get("url") and r.get("type") in (None, "post", "page") and all(t["url"] != r["url"] for t in trovati):
                    trovati.append({"url": r["url"], "titolo": _pulisci_html(r.get("title")), "sito": nome})
                    n += 1
        esito(f"Sito locale: {nome}", ", ".join(cognomi), n, None if n else errore)
    return trovati


# --------------------------------------------------------------------------- ricerca web (facoltativa)
# Siti che vietano la lettura automatica: li segnaliamo come link, senza scaricarli.
SOLO_LINK = ("facebook.com", "instagram.com", "linkedin.com", "familysearch.org", "myheritage", "geni.com",
             "ancestry.", "geneanet.org", "findagrave.com", "billiongraves.com", "x.com", "twitter.com", "tiktok.com")


def ricerca_web(domande, massimo=40):
    """Ricerca sul web con l'API ufficiale di Brave Search (serve BRAVE_API_KEY: il piano gratuito basta).
    Senza chiave la fonte viene saltata."""
    chiave = os.environ.get("BRAVE_API_KEY", "").strip()
    if not chiave:
        esito("Ricerca web (Brave)", "non attiva", 0, stato="non attiva",
              nota="per cercare in tutto il web imposta BRAVE_API_KEY nel container (chiave gratuita su brave.com/search/api)")
        return []
    trovati = []
    for q in domande:
        passo("Ricerca web (Brave)", q)
        url = "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode(
            {"q": q, "count": 20, "country": "IT", "search_lang": "it"})
        txt = scarica(url, rispetta_robots=False, intestazioni={"Accept": "application/json", "X-Subscription-Token": chiave})
        n = 0
        if txt:
            try:
                for r in (json.loads(txt).get("web") or {}).get("results", []):
                    if r.get("url") and all(t["url"] != r["url"] for t in trovati):
                        trovati.append({"url": r["url"], "titolo": _pulisci_html(r.get("title")),
                                        "estratto": _pulisci_html(r.get("description"))})
                        n += 1
            except ValueError:
                pass
        esito("Ricerca web (Brave)", q, n, None if txt else (ULTIMO_ERRORE[0] or "risposta vuota"))
    return trovati[:massimo]


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Raccolta dati genealogici per cognome")
    ap.add_argument("--cognome", required=True)
    ap.add_argument("--nome", help="restringe la ricerca a un nome di battesimo")
    ap.add_argument("--luogo", help="luogo di nascita (es. comune o provincia)")
    ap.add_argument("--dal", type=int, help="anno di nascita minimo")
    ap.add_argument("--al", type=int, help="anno di nascita massimo")
    ap.add_argument("--urls", help="file di testo con un indirizzo web per riga (necrologi, articoli...)")
    ap.add_argument("--gedcom", action="append", default=[], help="file .ged da importare (ripetibile)")
    ap.add_argument("--io", help="dati inseriti a mano (dati_manuali.json scaricato dalla pagina): "
                    "i cognomi dei tuoi parenti vengono cercati anche loro")
    ap.add_argument("--no-wikitree", action="store_true")
    ap.add_argument("--no-wikidata", action="store_true")
    ap.add_argument("--no-varianti", action="store_true", help="non cercare le varianti grafiche del cognome")
    ap.add_argument("--varianti", help="varianti da cercare, separate da virgola (sostituiscono quelle automatiche)")
    ap.add_argument("--profilo", help="file famiglia.json con fonti mirate per la famiglia")
    ap.add_argument("--no-siti", action="store_true", help="non cercare nei siti locali del profilo")
    ap.add_argument("--no-web", action="store_true", help="non usare la ricerca web (Brave)")
    ap.add_argument("--out", default="raccolta.json")
    ap.add_argument("--solo-nuovi", action="store_true",
                    help="ricerca mirata: solo i cognomi e le persone non ancora cercati (dati aggiunti a mano)")
    ap.add_argument("--sostituisci", action="store_true",
                    help="non sommare ai risultati già presenti in --out (di norma si sommano)")
    a = ap.parse_args()

    persone, testi = [], []
    altri_cognomi = []
    prof = {}
    if a.profilo and os.path.exists(a.profilo):
        try:
            prof = json.load(open(a.profilo, encoding="utf-8"))
        except ValueError:
            prof = {}
    if a.io:
        for p in json.load(open(a.io, encoding="utf-8")).get("persone", []):
            c = (p.get("cognome") or "").strip()
            if c and norm(c) != norm(a.cognome) and c not in altri_cognomi:
                altri_cognomi.append(c)
        if altri_cognomi:
            log("Cognomi aggiuntivi presi dai dati inseriti a mano: " + ", ".join(altri_cognomi))
    urls_lista = [r.strip() for r in open(a.urls, encoding="utf-8") if r.strip() and not r.startswith("#")] if a.urls else []

    # ricerca precedente: i risultati si sommano, non si sostituiscono mai
    prec = {}
    if os.path.exists(a.out) and not a.sostituisci:
        try:
            prec = json.load(open(a.out, encoding="utf-8"))
        except ValueError:
            prec = {}
    gia = prec.get("cercati") or {}
    gia_cognomi = {norm(c) for c in gia.get("cognomi", [])}
    gia_nomi = {norm(n) for n in gia.get("nomi", [])}
    da_cercare = (lambda c: norm(c) not in gia_cognomi) if a.solo_nuovi else (lambda c: True)
    # persone inserite a mano con nome e cognome: diventano domande per la ricerca web
    nomi_manuali = []
    if a.io:
        for p in json.load(open(a.io, encoding="utf-8")).get("persone", []):
            n, c = (p.get("nome") or "").strip(), (p.get("cognome") or "").strip()
            while n.split() and norm(n.split()[0]) in ("don", "dott", "prof", "mons", "padre", "suor", "sig", "avv"):
                n = " ".join(n.split()[1:])   # «don Raffaele» si cerca come «Raffaele»
            c = c.replace(" ", "")
            if n and c and not n.startswith("(") and f"{n} {c}" not in nomi_manuali:
                nomi_manuali.append(f"{n} {c}")
    nomi_nuovi = [n for n in nomi_manuali if not a.solo_nuovi or norm(n) not in gia_nomi]
    if a.solo_nuovi:
        altri_cognomi = [c for c in altri_cognomi if da_cercare(c)]
        log("Ricerca mirata sui dati aggiunti a mano. Cognomi nuovi: " + (", ".join(altri_cognomi) or "nessuno")
            + ". Persone nuove: " + (", ".join(nomi_nuovi) or "nessuna"))
    principale_nuovo = da_cercare(a.cognome)
    brave = bool(os.environ.get("BRAVE_API_KEY")) and not a.no_web

    def stima(n_var):
        n = len(([a.cognome] if principale_nuovo else []) + altri_cognomi) + n_var
        siti = 0 if a.no_siti else len(prof.get("siti_ricerca") or []) + 1
        web = (7 + min(6, len(nomi_nuovi))) if brave else 0
        web += 3 * min(10, len(nomi_nuovi)) if a.solo_nuovi else 0
        return ((0 if a.no_wikitree else n) + (0 if a.no_wikidata else n + 1) + (2 if principale_nuovo else 0)
                + (0 if a.solo_nuovi else len(a.gedcom) + (1 if urls_lista else 0)) + siti + web)
    PROG["totale"] = stima(6 if principale_nuovo else 0)
    if not a.no_wikitree and principale_nuovo:
        passo("WikiTree", a.cognome)
        persone += wikitree(a.cognome, a.nome, a.luogo)
        if a.nome and not persone and "api.wikitree.com" not in BLOCCATI:
            log(f"Nessun «{a.nome} {a.cognome}»: cerco il cognome senza filtro sul nome")
            persone += wikitree(a.cognome, None, a.luogo)
    # le varianti servono soprattutto ai cognomi rari: con molti risultati porterebbero solo rumore
    if a.varianti:
        var = [v.strip() for v in a.varianti.split(",") if v.strip()]
    else:
        var = [] if a.no_varianti or len(persone) >= 30 else varianti(a.cognome)
    var_tutte = var
    var = [v for v in var if da_cercare(v)]
    if var:
        log("Cerco anche le varianti grafiche " + ", ".join(var))
    PROG["totale"] = stima(len(var))
    if not a.no_wikitree:
        for c in var:
            passo("WikiTree (variante)", c)
            persone += wikitree(c, None, a.luogo, max_profili=100, profondita=4)
        for c in altri_cognomi:
            passo("WikiTree (cognome di un parente)", c)
            persone += wikitree(c, None, a.luogo, max_profili=100, profondita=4)
    if not a.no_wikidata:
        for c in ([a.cognome] if principale_nuovo else []) + var + altri_cognomi:
            passo("Wikidata", c)
            persone += wikidata(c)
        if principale_nuovo:
            passo("Wikidata (testo libero)", a.cognome)
            persone += wikidata_testo(a.cognome, {p["id"] for p in persone})
    citazioni = []
    if principale_nuovo:
        passo("Wikipedia e Internet Archive", a.cognome)
        PROG["passo"] += 1
        citazioni = menzioni(a.cognome)
    if not a.solo_nuovi:
        for g in a.gedcom:
            passo("File GEDCOM", os.path.basename(g))
            persone += gedcom(g)
        if urls_lista:
            passo("Pagine web indicate", f"{len(urls_lista)} indirizzi")
            testi += pagine(urls_lista, a.cognome)

    # Siti del territorio e ricerca web: è qui che si trovano necrologi, biografie, articoli
    cognomi_famiglia = [a.cognome] + [v for v in var_tutte if v.lower() != a.cognome.lower()]
    tutti_cognomi = cognomi_famiglia + [c for c in altri_cognomi if c not in cognomi_famiglia]
    cognomi_siti = [c for c in tutti_cognomi if da_cercare(c)]
    siti = prof.get("siti_ricerca") or []
    if siti and not a.no_siti and cognomi_siti:
        articoli = siti_locali(cognomi_siti, siti)
        if articoli:
            passo("Siti locali", f"lettura di {len(articoli)} articoli")
            letti = pagine([x["url"] for x in articoli], a.cognome, "Siti locali (articoli)", tutti_cognomi)
            testi += letti
            letti_url = {t["url"] for t in letti}
            for x in articoli:
                if x["url"] in letti_url:
                    citazioni.append({"fonte": "Sito locale: " + x["sito"], "titolo": x["titolo"], "url": x["url"],
                                      "estratto": next((t["testo"][:200] for t in letti if t["url"] == x["url"]), "")})
    # Persone aggiunte a mano dopo l'ultima ricerca: le cerco una per una con nome e cognome,
    # anche quando il cognome era già stato cercato (WikiTree, Wikidata, siti locali)
    if a.solo_nuovi and nomi_nuovi:
        for completo in nomi_nuovi[:10]:
            nome_p, cog_p = completo.rsplit(" ", 1)
            if not a.no_wikitree:
                passo("WikiTree (persona aggiunta)", completo)
                persone += wikitree(cog_p, nome_p, a.luogo, max_profili=100, profondita=4, max_antenati=5)
            if not a.no_wikidata:
                passo("Wikidata (persona aggiunta)", completo)
                persone += wikidata_testo(completo, {p["id"] for p in persone})
            if siti and not a.no_siti:
                articoli = siti_locali([completo], siti)
                letti = pagine([x["url"] for x in articoli], a.cognome, "Siti locali (articoli)", tutti_cognomi) if articoli else []
                testi += letti
                for x in articoli:
                    t = next((t for t in letti if t["url"] == x["url"]), None)
                    if t:
                        citazioni.append({"fonte": "Sito locale: " + x["sito"], "titolo": x["titolo"], "url": x["url"], "estratto": t["testo"][:200]})
    if not a.no_web:
        luogo = a.luogo or prof.get("luogo_ricerca") or ""
        domande = []
        if principale_nuovo:
            domande += [f'"{a.cognome}"']
            domande += [f'"{a.cognome}" {l}' for l in ([luogo] if luogo else []) + (prof.get("luoghi_origine") or [])[:2] if l]
            domande += [f'"{a.cognome}" necrologio', f'"{a.cognome}" nato OR nata OR figlio OR figlia']
            domande = list(dict.fromkeys(domande))[:6]
        domande += [f'"{n}"' + (f" {luogo}" if luogo else "") for n in nomi_nuovi[:6]] if a.solo_nuovi else []
        risultati = ricerca_web(domande) if domande or not brave else []
        if risultati:
            da_leggere = [r["url"] for r in risultati if not any(d in r["url"] for d in SOLO_LINK)]
            passo("Ricerca web", f"lettura di {len(da_leggere)} pagine")
            letti = pagine(da_leggere, a.cognome, "Ricerca web (pagine lette)", tutti_cognomi)
            testi += letti
            letti_url = {t["url"] for t in letti}
            for r in risultati:
                if r["url"] in letti_url or any(d in r["url"] for d in SOLO_LINK):
                    citazioni.append({"fonte": "Ricerca web", "titolo": r["titolo"], "url": r["url"], "estratto": r["estratto"]})

    unici = {}
    for p in persone:
        unici.setdefault(p["id"], p)
    persone = list(unici.values())

    def anno(p):
        m = re.match(r"(\d{4})", (p.get("nascita") or {}).get("data") or "")
        return int(m.group(1)) if m else None
    if a.dal or a.al:
        tenuti = []
        for p in persone:
            y = anno(p)
            if y is None or ((not a.dal or y >= a.dal) and (not a.al or y <= a.al)):
                tenuti.append(p)
        persone = tenuti

    # somma con la ricerca precedente: le schede nuove aggiornano quelle con lo stesso id
    nuovi_ids = {p["id"] for p in persone}
    aggiunte = len([p for p in persone if p["id"] not in {q["id"] for q in prec.get("persone", [])}])
    persone += [p for p in prec.get("persone", []) if p["id"] not in nuovi_ids]
    url_testi = {t["url"] for t in testi}
    testi += [t for t in prec.get("testi", []) if t["url"] not in url_testi]
    url_menz = {m.get("url") for m in citazioni}
    citazioni += [m for m in prec.get("menzioni", []) if m.get("url") not in url_menz]
    chiave_esito = lambda e: (e["fonte"], e["richiesta"])
    nuovi_esiti = {chiave_esito(e) for e in ESITI}
    esiti_tutti = [e for e in prec.get("esiti", []) if chiave_esito(e) not in nuovi_esiti] + ESITI
    # cognomi e nomi cercati con successo: la ricerca mirata non li ripete
    riusciti = lambda c: any(e["stato"] != "errore" and norm(c) in norm(e["richiesta"]) for e in ESITI)
    cognomi_cercati = sorted(set(gia.get("cognomi", [])) | {c for c in [a.cognome] + var_tutte + altri_cognomi if riusciti(c)})
    nomi_cercati = sorted(set(gia.get("nomi", [])) | set(nomi_manuali if not a.solo_nuovi else nomi_nuovi[:10]))
    if prec.get("persone"):
        log(f"Ricerca precedente conservata: {len(prec.get('persone', []))} schede; nuove in questa ricerca: {aggiunte}")

    risultato = {
        "cercati": {"cognomi": cognomi_cercati, "nomi": nomi_cercati},
        "questa_ricerca": {"mirata": bool(a.solo_nuovi), "nomi": nomi_nuovi[:10] if a.solo_nuovi else [],
                           "cognomi": ([a.cognome] if principale_nuovo else []) + var + altri_cognomi},
        "cognome": a.cognome,
        "parametri": {k: v for k, v in vars(a).items() if v and k != "out"},
        "creato": time.strftime("%Y-%m-%d %H:%M"),
        "persone": persone,
        "testi": testi,
        "menzioni": citazioni,
        "esiti": esiti_tutti,
        "varianti": var_tutte,
        "fonti_manuali": fonti_profilo(a.profilo) or link_manuali(a.cognome, a.luogo),
    }
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(risultato, f, ensure_ascii=False, indent=1)
    log("\n================ RIEPILOGO DELLE FONTI ================")
    for e in ESITI:
        log(f"  {e['fonte']:<30} {e['richiesta'][:28]:<28} " + (f"ERRORE: {e['errore']}" if e["errore"] else f"{e['trovati']} risultati"))
    errori = [e for e in ESITI if e["errore"]]
    if errori and len(errori) == len(ESITI):
        log("\n!! Nessuna fonte ha risposto: controlla che il server/container possa uscire su Internet (proxy, firewall, DNS).")
    log(f"\nFatto: {len(persone)} persone, {len(testi)} pagine, {len(citazioni)} menzioni salvate in {a.out}")
    if not persone:
        log("Nessuna persona negli alberi pubblici: è normale per un cognome raro. Parti dai tuoi dati "
            "(tu, genitori, nonni) e dagli atti del Portale Antenati.")
    log("Ricerche da fare a mano (siti che non permettono la raccolta automatica):")
    for nome, url in risultato["fonti_manuali"].items():
        log(f"  - {nome}: {url}")


def fonti_profilo(percorso):
    if not percorso or not os.path.exists(percorso):
        return None
    prof = json.load(open(percorso, encoding="utf-8"))
    return {f["nome"]: f["url"] for f in prof.get("fonti", [])} or None


def link_manuali(cognome, luogo=None):
    c = urllib.parse.quote(cognome)
    return {
        "Portale Antenati (atti di stato civile italiani)": f"https://antenati.cultura.gov.it/search-nominative/?cognome={c}",
        "FamilySearch (gratuito, richiede account)": f"https://www.familysearch.org/search/record/results?q.surname={c}",
        "Geni": f"https://www.geni.com/search?names=last_name&search_type=people&last_name={c}",
        "MyHeritage (cognome)": f"https://www.myheritage.it/names/{c.lower()}",
        "Cognomix (diffusione del cognome in Italia)": f"https://www.cognomix.it/mappe-dei-cognomi-italiani/{c.upper()}",
        "Necrologi (ricerca web)": "https://www.google.com/search?q=" + urllib.parse.quote(f'necrologio "{cognome}"' + (f" {luogo}" if luogo else "")),
    }


if __name__ == "__main__":
    main()
