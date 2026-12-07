#!/usr/bin/env python3
"""
analisi.py - Ricostruisce le parentele dai dati raccolti e crea la pagina dell'albero.

Cosa fa:
  1. unisce le schede che probabilmente sono la stessa persona (fonti diverse)
  2. raccoglie i legami genitore/figlio e coniuge dichiarati dalle fonti
  3. legge i necrologi e gli articoli e ne estrae parentele ("ne danno l'annuncio
     la moglie..., i figli...")
  4. controlla la plausibilita' (eta' dei genitori, date di morte)
  5. propone ipotesi deboli per gli antenati senza genitori noti
  6. assegna a ogni legame un grado di confidenza da 0 a 100%

Uso:
  python3 analisi.py raccolta.json --io io.json
  -> crea albero.json e albero.html (si apre con doppio clic, funziona offline)

TUTTE le parentele ricavate automaticamente sono IPOTESI: la confidenza indica
quanto sono solide, non che siano vere. Vanno verificate sugli atti originali.
"""
import argparse
import json
import os
import re
import sys
import unicodedata
from collections import defaultdict

CONF_FONTE = {"utente": 1.0, "GEDCOM": 0.9, "Wikidata": 0.85, "WikiTree": 0.8, "testo": 0.45}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", s.lower())).strip()


def anno(ev):
    m = re.search(r"(\d{4})", (ev or {}).get("data") or "")
    return int(m.group(1)) if m else None


def tipo_fonte(p):
    f = p.get("fonte", "")
    for k in CONF_FONTE:
        if f.startswith(k):
            return k
    return "testo"


# --------------------------------------------------------------------------- necrologi
NOME = r"[A-ZÀ-Ý][a-zà-ÿ']+(?:\s+[A-ZÀ-Ý][a-zà-ÿ']+){0,2}"
MAIUSC = r"[A-ZÀ-Ý']{2,}(?:\s+[A-ZÀ-Ý']{2,}){1,3}"


MESI_IT = {m: i for i, m in enumerate(
    "gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre".split(), 1)}
DATA_IT = r"(\d{1,2})(?:°|º)?\s+(" + "|".join(MESI_IT) + r")\s+(\d{4})"
LUOGO = r"[A-ZÀ-Ý][\w'’à-ÿ]+(?:\s+(?:di|d'|d’|del|della|in|sul|sull')\s*[A-ZÀ-Ý][\w'’à-ÿ]+)?(?:\s+[A-ZÀ-Ý][\w'’à-ÿ]+)?"
TITOLI = {"don", "mons", "monsignor", "padre", "suor", "dott", "dottssa", "dottor", "dottore", "prof", "profssa",
          "professor", "professore", "avv", "avvocato", "ing", "geom", "rag", "cav", "sig", "sigra", "signor", "signora", "notaio"}


def data_it(m):
    g, mese, a = m.groups() if hasattr(m, "groups") else m
    return f"{a}-{MESI_IT[mese.lower()]:02d}-{int(g):02d}"


def senza_titoli(nome):
    """«don Raffaele» -> «Raffaele»: i titoli non fanno parte del nome."""
    parti = (nome or "").split()
    while parti and norm(parti[0]).replace(" ", "") in TITOLI:
        parti = parti[1:]
    return " ".join(parti)


def _dividi(nome_completo, cognomi_n):
    """Separa nome e cognome. Il cognome della famiglia può stare prima o dopo il nome."""
    toks = senza_titoli(nome_completo).split()
    if not toks:
        return "", ""
    if norm(toks[-1]) in cognomi_n:
        return " ".join(toks[:-1]), toks[-1]
    if norm(toks[0]) in cognomi_n:
        return " ".join(toks[1:]), toks[0]
    if len(toks) > 1:
        return " ".join(toks[:-1]), toks[-1]
    return toks[0], ""


def biografia(testo):
    """Nascita, genitori, morte ed età scritti in forma discorsiva:
    «nasce a Todi (PG) il 25 aprile 1929, da Mellito e Barbara Quaglietti»."""
    out = {}
    nasc = (r"\b(?:nasce|nacque|[èe] nat[oa]|nat[oa])\s+(?:a|ad|in)\s+(" + LUOGO + r")(?:\s*\([A-Z]{2}\))?\s*,?\s*(?:il|l'|l’)\s*" + DATA_IT,
            r"\b(?:nasce|nacque|[èe] nat[oa]|nat[oa])\s+(?:il|l'|l’)\s*" + DATA_IT + r"\s*,?\s*(?:a|ad|in)\s+(" + LUOGO + r")")
    m = re.search(nasc[0], testo)
    if m:
        out["nascita"] = {"luogo": m.group(1).strip(), "data": data_it(m.groups()[1:4])}
        resto = testo[m.end():m.end() + 160]
    else:
        m = re.search(nasc[1], testo)
        if m:
            out["nascita"] = {"luogo": m.group(4).strip(), "data": data_it(m.groups()[0:3])}
            resto = testo[m.end():m.end() + 160]
        else:
            resto = ""
    gen = re.match(r"\s*,?\s*(?:[\w\s,]{0,40}?,\s*)?da\s+(" + NOME + r")\s+e\s+(?:da\s+)?(" + NOME + r")", resto)
    if not gen:
        gen = re.search(r"\bfigli[oa]\s+di\s+(" + NOME + r")\s+e\s+(?:di\s+)?(" + NOME + r")", testo)
    if gen:
        out["padre"], out["madre"] = gen.group(1).strip(), gen.group(2).strip()
    eta = re.search(r"(?:all'|all’)et[àa] di (\d{1,3}) anni|di anni (\d{1,3})|\b(\d{1,3}) anni\b(?= .{0,30}(?:mancat|scompars|spent|Casa del Padre))", testo)
    if eta:
        out["eta"] = int(next(g for g in eta.groups() if g))
    morte = re.search(r"(?:Casa del Padre|[èe] (?:mort|deceduto|deceduta|mancat|scompars)[oa]?|si [èe] spent[oa]|ci ha lasciat[oi]|[èe] venut[oa] a mancare)", testo)
    if morte:
        intorno = testo[max(0, morte.start() - 120):morte.end() + 60]
        dm = list(re.finditer(DATA_IT, intorno))
        if dm:
            out["morte"] = {"data": data_it(dm[0]), "luogo": None}
    return out


def estrai_da_testo(t, idx, cognome, varianti=()):
    """Estrae persone e legami da un necrologio, una biografia o un articolo. Confidenza bassa:
    sono ipotesi da verificare sugli atti."""
    persone, genitori, coniugi = [], [], []
    testo = re.sub(r"\s+", " ", t["testo"])
    titolo = re.sub(r"\s+", " ", t.get("titolo") or "")
    cognomi_n = {norm(cognome)} | {norm(v) for v in varianti}
    ha_cognome = lambda s: any(c in norm(s) for c in cognomi_n)
    defunto = None
    # 1. necrologio: nome in MAIUSCOLO
    for m in re.finditer(MAIUSC, testo):
        if ha_cognome(m.group(0)):
            defunto = m.group(0).title()
            break
    # 2. titolo della pagina: «Don Raffaele Passagrilli è tornato alla Casa del Padre»
    if not defunto:
        for m in re.finditer(r"(?:(?:Don|Mons\.?|Dott\.?|Prof\.?|Suor|Padre|Avv\.?)\s+)?" + NOME, titolo):
            if ha_cognome(m.group(0)) and len(senza_titoli(m.group(0)).split()) >= 2:
                defunto = m.group(0)
                break
    # 3. «è mancato ...», «si è spento ...»
    if not defunto:
        m = re.search(r"(?:è (?:mancat|scompars|venut[oa] a mancare|decedut)[oa]?|ci ha lasciat[io]|si è spent[oa])\s*(?:\w+\s+){0,3}?(" + NOME + ")", testo)
        if m and ha_cognome(m.group(1)):
            defunto = m.group(1)
    bio = biografia(testo)
    # 4. pagina generica: il primo nome completo con il cognome, solo se ci sono dati biografici
    if not defunto and (bio.get("nascita") or bio.get("padre")):
        for m in re.finditer(r"(?:(?:Don|Mons\.?|Dott\.?|Prof\.?|Suor|Padre|Avv\.?)\s+)?" + NOME, testo):
            if ha_cognome(m.group(0)) and len(senza_titoli(m.group(0)).split()) >= 2:
                defunto = m.group(0)
                break
    if not defunto:
        return persone, genitori, coniugi
    nome_d, cog_d = _dividi(defunto, cognomi_n)
    if not nome_d:
        return persone, genitori, coniugi
    titolo_d = defunto.split()[0] if norm(defunto.split()[0]).replace(" ", "") in TITOLI else ""
    eta = bio.get("eta")
    if re.search(r"\b(?:Don|Padre|Mons)\b", defunto) or re.search(r"\b(?:nato|figlio)\b", testo):
        sesso = "M"
    elif re.search(r"\b(?:Suor)\b", defunto) or re.search(r"\b(mancata|scomparsa|deceduta|spenta|vedova|ved\.|nata|figlia)\b", testo):
        sesso = "F"
    else:
        sesso = "M"
    base = f"testo:{idx}"
    nascita = bio.get("nascita") or {"data": None, "luogo": None}
    morte = bio.get("morte") or {"data": None, "luogo": None}
    if eta and nascita.get("data") and not morte.get("data"):
        morte = {"data": "~" + str(int(nascita["data"][:4]) + eta), "luogo": None}
    elif eta and morte.get("data") and not nascita.get("data"):
        nascita = {"data": "~" + str(int(morte["data"][:4]) - eta), "luogo": None}
    d = {"id": base + ":0", "nome": nome_d, "cognome": cog_d or cognome, "sesso": sesso,
         "nascita": nascita, "morte": morte, "fonte": "testo", "url": t["url"],
         "nota": f"Da «{(titolo or t['url'])[:90]}»" + (f"; nella pagina è «{titolo_d}»" if titolo_d else "")
                 + (f"; {eta} anni alla morte" if eta else "")}
    persone.append(d)
    contatore = [0]

    def nuova(nome, sesso_, cog=None):
        contatore[0] += 1
        toks = nome.split()
        if cog is None and len(toks) > 1:
            cog, nome = toks[-1], " ".join(toks[:-1])
        p = {"id": f"{base}:{contatore[0]}", "nome": nome, "cognome": cog or "", "sesso": sesso_,
             "nascita": {"data": None, "luogo": None}, "morte": {"data": None, "luogo": None},
             "fonte": "testo", "url": t["url"], "nota": f"citato/a nella pagina su {nome_d} {d['cognome']}"}
        persone.append(p)
        return p

    # genitori dichiarati («nasce ... da Mellito e Barbara Quaglietti», «figlio di ...»)
    if bio.get("padre"):
        toks = bio["padre"].split()
        pa = nuova(bio["padre"], "M", None if len(toks) > 1 and ha_cognome(toks[-1]) else d["cognome"])
        genitori.append((d["id"], pa["id"], "padre", 0.6, "biografia: «nato da …» nella pagina"))
    if bio.get("madre"):
        toks = bio["madre"].split()
        ma = nuova(bio["madre"], "F", None if len(toks) > 1 else "")
        genitori.append((d["id"], ma["id"], "madre", 0.6, "biografia: «nato da …» nella pagina"))
        if bio.get("padre"):
            coniugi.append((pa["id"], ma["id"], 0.55, "genitori dello stesso figlio nella biografia"))
    # coniuge
    m = re.search(r"\b(?:la (?:moglie|consorte)|il (?:marito|consorte))\s+(" + NOME + ")", testo)
    if m:
        c = nuova(m.group(1), "F" if "moglie" in m.group(0) or "la consorte" in m.group(0) else "M")
        coniugi.append((d["id"], c["id"], 0.5, "citato/a come coniuge nel necrologio"))
    m = re.search(r"\bved(?:ova|\.)\s+(" + NOME + ")", testo)
    if m:
        c = nuova(m.group(1), "M")
        coniugi.append((d["id"], c["id"], 0.45, "«vedova …» nel necrologio"))
    # figli
    m = re.search(r"\b(?:i|le|il|la) (?:figli[oae]?)\s+(.+?)(?:[.;]|\b(?:i nipoti|le nipoti|i fratelli|le sorelle|il genero|la nuora|i parenti|e (?:i|gli|le) (?:nipoti|parenti)))", testo)
    if m and not re.match(r"\s*di\b", m.group(1)):
        for frammento in re.split(r",|\se\s", m.group(1)):
            frammento = re.split(r"\scon\s", frammento.strip())[0]  # "Anna con Marco": Marco è il partner
            n = re.match(NOME, frammento)
            if not n:
                continue
            nome = n.group(0)
            ha_c = len(nome.split()) > 1
            f = nuova(nome, "", None if ha_c else (d["cognome"] if sesso == "M" else ""))
            genitori.append((f["id"], d["id"], "padre" if sesso == "M" else "madre", 0.45,
                             "elencato/a tra i figli nel necrologio"))
    return persone, genitori, coniugi


def firma(p):
    """Nome, cognome e anno di nascita: riconosce una persona esclusa anche quando una nuova
    ricerca la ritrova con un identificativo diverso (es. lo stesso necrologio letto di nuovo)."""
    return "|".join([norm(senza_titoli(p.get("nome"))), norm(p.get("cognome")), str(anno(p.get("nascita")) or "")])


# --------------------------------------------------------------------------- identità
def stessa_persona(a, b):
    """Probabilità (0..1) che due schede descrivano la stessa persona."""
    if norm(a.get("cognome")) != norm(b.get("cognome")) or not norm(a.get("cognome")):
        return 0
    na, nb = norm(senza_titoli(a.get("nome"))).split(), norm(senza_titoli(b.get("nome"))).split()
    if not na or not nb or na[0] != nb[0]:
        return 0
    if a.get("sesso") and b.get("sesso") and a["sesso"] != b["sesso"]:
        return 0
    ya, yb = anno(a.get("nascita")), anno(b.get("nascita"))
    da, db = anno(a.get("morte")), anno(b.get("morte"))
    tolleranza = 2 if "~" in str((a.get("nascita") or {}).get("data")) + str((b.get("nascita") or {}).get("data")) else 1
    if ya and yb:
        if abs(ya - yb) > tolleranza:
            return 0
        s = 0.9
        if da and db and abs(da - db) > 1:
            return 0
        if da and db:
            s = 0.97
        return s
    if da and db:
        return 0.75 if abs(da - db) <= 1 else 0
    la = norm((a.get("nascita") or {}).get("luogo")).split()[:1]
    lb = norm((b.get("nascita") or {}).get("luogo")).split()[:1]
    if la and la == lb and na == nb:
        return 0.6
    return 0


class UF:
    def __init__(self):
        self.p, self.conf = {}, {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b, c):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra
            self.conf[ra] = min(self.conf.get(ra, 1), self.conf.get(rb, 1), c)


# --------------------------------------------------------------------------- analisi
def analizza(raccolta, io=None, soglia_fusione=0.7):
    cognome = raccolta.get("cognome", "")
    schede = []
    if io:
        for p in io["persone"]:
            p = dict(p, fonte="utente", url=p.get("url"))
            schede.append(p)
    schede += raccolta.get("persone", [])
    genitori_raw, coniugi_raw = [], []
    for p in schede:
        c = CONF_FONTE[tipo_fonte(p)]
        if p.get("padre"):
            genitori_raw.append((p["id"], p["padre"], "padre", c, motivo_fonte(p)))
        if p.get("madre"):
            genitori_raw.append((p["id"], p["madre"], "madre", c, motivo_fonte(p)))
        for s in p.get("coniugi") or []:
            coniugi_raw.append((p["id"], s, c, f"dichiarato da {p['fonte']}"))
    for l in (io or {}).get("legami", []):
        genitori_raw.append((l["figlio"], l["genitore"], l["ruolo"], float(l.get("confidenza", 1.0)),
                             l.get("motivo") or ("da " + l["atto"] if l.get("atto") else "inserito a mano")))
    for c in (io or {}).get("coniugi", []):
        coniugi_raw.append((c["a"], c["b"], float(c.get("confidenza", 1.0)),
                            "da " + c["atto"] if c.get("atto") else c.get("motivo") or "inserito a mano"))
    for i, t in enumerate(raccolta.get("testi", [])):
        ps, gs, cs = estrai_da_testo(t, i, cognome, raccolta.get("varianti") or [])
        schede += ps
        genitori_raw += gs
        coniugi_raw += cs
    # persone eliminate da te: escluse ora e in tutte le ricerche successive
    esclusi = (io or {}).get("esclusi") or []
    if esclusi:
        ids_esclusi = {i for e in esclusi for i in (e.get("ids") or []) + [e.get("id")] if i}
        firme_escluse = {e["firma"] for e in esclusi if e.get("firma")}
        tolti = {p["id"] for p in schede if p.get("fonte") != "utente"
                 and (p["id"] in ids_esclusi or firma(p) in firme_escluse)}
        schede = [p for p in schede if p["id"] not in tolti]
        genitori_raw = [g for g in genitori_raw if g[0] not in tolti and g[1] not in tolti]
        coniugi_raw = [c for c in coniugi_raw if c[0] not in tolti and c[1] not in tolti]
        log(f"Persone escluse da te: {len(esclusi)} (schede tolte: {len(tolti)})")
    log(f"Schede totali: {len(schede)}")

    per_id = {p["id"]: p for p in schede}
    # 1. fusione delle schede doppie (confronto solo dentro lo stesso cognome+iniziale)
    uf = UF()
    gruppi = defaultdict(list)
    for p in schede:
        nn = norm(senza_titoli(p.get("nome"))).split()
        gruppi[(norm(p.get("cognome")), nn[0] if nn else "")].append(p)
    fusioni = 0
    for g in gruppi.values():
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                if g[i]["id"].split(":")[0] == g[j]["id"].split(":")[0] == "utente":
                    continue
                s = stessa_persona(g[i], g[j])
                if s >= soglia_fusione:
                    uf.union(g[i]["id"], g[j]["id"], s)
                    fusioni += 1
    # unioni indicate a mano ("stessa persona di ...")
    for p in schede:
        for altro in p.get("stessa_di") or []:
            if altro in per_id:
                uf.union(p["id"], altro, 1.0)
                fusioni += 1
    log(f"Coppie riconosciute come stessa persona: {fusioni}")

    # 2. schede unite
    membri = defaultdict(list)
    for p in schede:
        membri[uf.find(p["id"])].append(p)
    persone = {}
    for rid, ps in membri.items():
        ps.sort(key=lambda p: -CONF_FONTE[tipo_fonte(p)])
        best = ps[0]
        unito = {"id": rid, "nome": next((p["nome"] for p in ps if p.get("nome")), ""),
                 "cognome": next((p["cognome"] for p in ps if p.get("cognome")), ""),
                 "sesso": next((p["sesso"] for p in ps if p.get("sesso")), ""),
                 "nascita": {}, "morte": {}, "fonti": [], "note": [],
                 "io": any(p.get("io") for p in ps)}
        for ev in ("nascita", "morte"):
            for k in ("data", "luogo"):
                unito[ev][k] = next(((p.get(ev) or {}).get(k) for p in ps if (p.get(ev) or {}).get(k)), None)
        for p in ps:
            unito["fonti"].append({"fonte": p.get("fonte"), "url": p.get("url"), "id": p["id"]})
            if p.get("nota"):
                unito["note"].append(p["nota"])
        if len(ps) > 1:
            unito["confidenza_identita"] = round(uf.conf.get(rid, 1), 2)
            unito["versioni"] = [{"fonte": p.get("fonte_atto") or p.get("fonte"), "url": p.get("url"),
                                  "nome": f"{p.get('nome', '')} {p.get('cognome', '')}".strip(),
                                  "nascita": p.get("nascita") or {}, "morte": p.get("morte") or {}} for p in ps]
        unito["fonti_indipendenti"] = sorted({etichetta_fonte(p) for p in ps})
        unito["conflitti"] = conflitti_versioni(ps)
        persone[rid] = unito

    # 3. legami genitore -> figlio
    legami = {}
    avvisi = []
    for figlio, gen, ruolo, c, motivo in genitori_raw:
        if gen not in per_id:
            continue  # genitore citato ma non scaricato
        f, g = uf.find(figlio), uf.find(gen)
        if f == g:
            continue
        c = c * min(uf.conf.get(f, 1), uf.conf.get(g, 1))
        k = (f, g)
        if k in legami:
            # stessa parentela confermata da più fonti: la confidenza cresce
            vecchio = legami[k]
            vecchio["confidenza"] = 1 - (1 - vecchio["confidenza"]) * (1 - c)
            if motivo not in vecchio["motivi"]:
                vecchio["motivi"].append(motivo)
        else:
            legami[k] = {"figlio": f, "genitore": g, "ruolo": ruolo, "confidenza": c, "motivi": [motivo]}

    # 4. plausibilità
    for l in legami.values():
        f, g = persone[l["figlio"]], persone[l["genitore"]]
        yf, yg, mg = anno(f["nascita"]), anno(g["nascita"]), anno(g["morte"])
        if yf and yg:
            diff = yf - yg
            massimo = 52 if l["ruolo"] == "madre" else 75
            if diff < 13 or diff > massimo:
                l["confidenza"] *= 0.15
                l["motivi"].append(f"IMPLAUSIBILE: differenza d'età {diff} anni")
                avvisi.append(f"{nome_completo(g)} → {nome_completo(f)}: differenza d'età di {diff} anni, poco plausibile")
        if yf and mg and yf > mg + (1 if l["ruolo"] == "padre" else 0):
            l["confidenza"] *= 0.15
            l["motivi"].append("IMPLAUSIBILE: genitore morto prima della nascita")
            avvisi.append(f"{nome_completo(g)} risulta morto/a prima della nascita di {nome_completo(f)}")
    # un solo padre e una sola madre "principali" per persona
    per_figlio = defaultdict(list)
    for l in legami.values():
        per_figlio[(l["figlio"], l["ruolo"])].append(l)
    for (fid, ruolo), ls in per_figlio.items():
        ls.sort(key=lambda l: (-any(m == "inserito a mano" or m.startswith(("da Atto", "tradizione")) for m in l["motivi"]), -l["confidenza"]))
        for i, l in enumerate(ls):
            l["principale"] = i == 0
        if len(ls) > 1:
            avvisi.append(f"{nome_completo(persone[fid])}: {len(ls)} possibili {ruolo}, scelto il più probabile")

    # 5. coniugi
    coniugi = {}
    for a, b, c, motivo in coniugi_raw:
        if b not in per_id:
            continue
        ra, rb = sorted([uf.find(a), uf.find(b)])
        if ra == rb:
            continue
        k = (ra, rb)
        if k in coniugi:
            coniugi[k]["confidenza"] = 1 - (1 - coniugi[k]["confidenza"]) * (1 - c)
        else:
            coniugi[k] = {"a": ra, "b": rb, "confidenza": c, "motivo": motivo}
    # i genitori dello stesso figlio sono probabilmente coniugi
    for fid in {l["figlio"] for l in legami.values()}:
        p = [l for l in legami.values() if l["figlio"] == fid and l.get("principale")]
        if len(p) == 2:
            k = tuple(sorted([p[0]["genitore"], p[1]["genitore"]]))
            coniugi.setdefault(k, {"a": k[0], "b": k[1], "confidenza": min(x["confidenza"] for x in p),
                                   "motivo": "genitori dello stesso figlio"})

    # 6. radice
    radice = next((pid for pid, p in persone.items() if p["io"]), None)

    # 7. ipotesi deboli per antenati senza genitore
    ipotesi = []
    if radice:
        for pid in antenati(radice, legami):
            p = persone[pid]
            ha = {l["ruolo"] for l in legami.values() if l["figlio"] == pid and l.get("principale")}
            if "padre" in ha:
                continue
            yp = anno(p["nascita"])
            if not yp:
                continue
            luogo = norm(p["nascita"].get("luogo")).split()[:1]
            figli_di_p = [persone[l["figlio"]] for l in legami.values() if l["genitore"] == pid]
            for cid, c in persone.items():
                if cid == pid or norm(c["cognome"]) != norm(p["cognome"]) or c["sesso"] == "F":
                    continue
                yc = anno(c["nascita"])
                if not yc or not (18 <= yp - yc <= 55):
                    continue
                s, motivi = 0.1, [f"stesso cognome, nato {yp - yc} anni prima"]
                if luogo and norm(c["nascita"].get("luogo")).split()[:1] == luogo:
                    s += 0.15
                    motivi.append("stesso luogo di nascita")
                # tradizione italiana: il primo figlio prende il nome del nonno paterno
                if any(norm(f["nome"]).split()[:1] == norm(c["nome"]).split()[:1] for f in figli_di_p):
                    s += 0.1
                    motivi.append("un figlio porta il suo nome (tradizione del nome del nonno)")
                if s >= 0.2:
                    ipotesi.append({"figlio": pid, "candidato": cid, "ruolo": "padre",
                                    "confidenza": round(s, 2), "motivi": motivi})
        ipotesi.sort(key=lambda h: -h["confidenza"])

    # 8. incrocio delle fonti
    for l in legami.values():
        l["conferme"] = len({m for m in l["motivi"] if not m.startswith("IMPLAUSIBILE")})
    rilevanti = significativita(persone, legami, radice)
    doppioni = possibili_doppioni(persone, legami)
    for p in persone.values():
        for c in p["conflitti"]:
            avvisi.append(f"{nome_completo(p)}: {c}")
    for l in legami.values():
        l["confidenza"] = round(l["confidenza"], 2)
    for c in coniugi.values():
        c["confidenza"] = round(c["confidenza"], 2)
    return {
        "cognome": cognome,
        "radice": radice,
        "creato": raccolta.get("creato"),
        "persone": list(persone.values()),
        "genitori": list(legami.values()),
        "coniugi": list(coniugi.values()),
        "ipotesi": ipotesi[:100],
        "rilevanti": rilevanti[:60],
        "possibili_doppioni": doppioni,
        "avvisi": avvisi,
        "fonti_manuali": raccolta.get("fonti_manuali", {}),
        "esiti": raccolta.get("esiti", []),
        "menzioni": raccolta.get("menzioni", []),
        "varianti": raccolta.get("varianti", []),
        "nota": "Le parentele ricavate automaticamente sono ipotesi: la confidenza indica quanto "
                "sono solide, non che siano vere. Verificale sugli atti originali (Portale Antenati, archivi parrocchiali, anagrafe).",
    }


def conflitti_versioni(ps):
    """Confronta campo per campo le schede unite e restituisce le discordanze."""
    out = []
    for ev, nome_ev in (("nascita", "nascita"), ("morte", "morte")):
        anni = {}
        luoghi = {}
        for p in ps:
            d = (p.get(ev) or {})
            y = anno(d)
            if y:
                anni.setdefault(y, []).append(etichetta_fonte(p))
            lu = frozenset(w for w in norm(d.get("luogo")).split() if len(w) > 2 and w not in ("italia", "italy", "provincia", "comune", "di"))
            if lu:
                luoghi.setdefault(lu, []).append(f"{d.get('luogo')} ({etichetta_fonte(p)})")
        if anni and max(anni) - min(anni) >= 1:
            out.append(f"anno di {nome_ev} discordante: " + ", ".join(f"{y} ({'/'.join(sorted(set(f)))})" for y, f in sorted(anni.items())))
        chiavi = list(luoghi)
        if any(not (x & y) for i, x in enumerate(chiavi) for y in chiavi[i + 1:]):
            out.append(f"luogo di {nome_ev} discordante: " + "; ".join(v[0] for v in luoghi.values()))
    nomi = {norm(p.get("nome")) for p in ps if p.get("nome")}
    if len(nomi) > 1:
        out.append("nome scritto in modi diversi: " + ", ".join(sorted(nomi)))
    return out


LUOGHI_ORIGINE = []


def significativita(persone, legami, radice):
    """Punteggio 0-100: quanto una persona è importante e documentata per il TUO albero."""
    linea = {}
    if radice:
        coda = [(radice, 1.0, 0)]
        while coda:
            x, c, g = coda.pop()
            if x in linea and linea[x][0] >= c:
                continue
            linea[x] = (c, g)
            for l in legami.values():
                if l["figlio"] == x and l.get("principale"):
                    coda.append((l["genitore"], c * l["confidenza"], g + 1))
    gradi = defaultdict(int)
    for l in legami.values():
        gradi[l["figlio"]] += 1
        gradi[l["genitore"]] += 1
    out = []
    for pid, p in persone.items():
        s, motivi = 0.0, []
        if pid in linea and pid != radice:
            c, g = linea[pid]
            s += 40 * c
            motivi.append(f"tuo antenato diretto ({g}ª generazione, catena al {round(c * 100)}%)")
        f = [x for x in p["fonti_indipendenti"] if x != "tuoi dati"]
        if len(f) > 1:
            s += min(30, 10 * len(f))
            motivi.append("confermato da " + ", ".join(f))
        elif f:
            s += 5
        if "atto originale" in p["fonti_indipendenti"]:
            s += 20
            motivi.append("documentato da un atto originale")
        luoghi_p = norm(" ".join(filter(None, [p["nascita"].get("luogo"), p["morte"].get("luogo")])))
        if LUOGHI_ORIGINE and any(norm(l) in luoghi_p for l in LUOGHI_ORIGINE[:3]):
            s += 15
            motivi.append("nato/a o morto/a nella zona d'origine della famiglia")
        completezza = sum(bool(p[ev].get(k)) for ev in ("nascita", "morte") for k in ("data", "luogo"))
        s += 2.5 * completezza
        s += min(15, 5 * gradi[pid])
        if p["conflitti"]:
            motivi.append("fonti in disaccordo: da verificare")
        p["significativita"] = round(min(100, s))
        if motivi:
            out.append({"id": pid, "punteggio": p["significativita"], "motivi": motivi, "conflitti": p["conflitti"]})
    out.sort(key=lambda x: -x["punteggio"])
    return out


def possibili_doppioni(persone, legami):
    """Coppie simili ma NON unite automaticamente: da confermare a mano."""
    gruppi = defaultdict(list)
    for p in persone.values():
        k = (chiave_fonetica(p["cognome"]), chiave_fonetica(senza_titoli(p["nome"])))
        if all(k):
            gruppi[k].append(p)
    out = []
    for g in gruppi.values():
        for i in range(len(g)):
            for j in range(i + 1, len(g)):
                a, b = g[i], g[j]
                if a["sesso"] and b["sesso"] and a["sesso"] != b["sesso"]:
                    continue
                ya, yb = anno(a["nascita"]), anno(b["nascita"])
                motivi, s = [], 0.3
                if norm(a["cognome"]) != norm(b["cognome"]) or norm(senza_titoli(a["nome"])) != norm(senza_titoli(b["nome"])):
                    motivi.append("nomi simili (grafia diversa)")
                if ya and yb:
                    d = abs(ya - yb)
                    if d > 5:
                        continue
                    s += 0.3 - 0.05 * d
                    motivi.append(f"nati a {d} anni di distanza" if d else "stesso anno di nascita")
                else:
                    motivi.append("anno di nascita mancante in una delle due")
                la, lb = norm(a["nascita"].get("luogo")).split()[:1], norm(b["nascita"].get("luogo")).split()[:1]
                luoghi = lambda p: {norm((p.get(e) or {}).get("luogo")).split()[0] for e in ("nascita", "morte")
                                    if norm((p.get(e) or {}).get("luogo"))}
                if la and la == lb:
                    s += 0.15
                    motivi.append("stesso luogo")
                elif la and lb:
                    s -= 0.15
                elif luoghi(a) & luoghi(b):
                    s += 0.1
                    motivi.append("legati allo stesso luogo")
                genitori_a = {persone[l["genitore"]]["nome"] for l in legami.values() if l["figlio"] == a["id"]}
                genitori_b = {persone[l["genitore"]]["nome"] for l in legami.values() if l["figlio"] == b["id"]}
                if genitori_a & genitori_b:
                    s += 0.2
                    motivi.append("genitori con lo stesso nome")
                if s >= 0.35:
                    out.append({"a": a["id"], "b": b["id"], "confidenza": round(min(s, 0.95), 2), "motivi": motivi})
    out.sort(key=lambda x: -x["confidenza"])
    return out[:150]


def antenati(radice, legami):
    visti, coda = [], [radice]
    while coda:
        x = coda.pop()
        if x in visti:
            continue
        visti.append(x)
        coda += [l["genitore"] for l in legami.values() if l["figlio"] == x and l.get("principale")]
    return visti


def motivo_fonte(p):
    if p.get("fonte_atto"):
        return "da " + p["fonte_atto"]
    return "inserito a mano" if p.get("fonte") == "utente" else f"dichiarato da {p['fonte']}"


def etichetta_fonte(p):
    """Nome della fonte indipendente (per contare le conferme)."""
    if p.get("fonte_atto"):
        return "atto originale"
    return {"utente": "tuoi dati", "testo": "necrologi/articoli"}.get(tipo_fonte(p), tipo_fonte(p))


def chiave_fonetica(s):
    """Ferraresi/Ferrarese/Feraresi -> stessa chiave: niente doppie, vocale finale, h."""
    s = norm(s).replace("h", "").replace("y", "i").replace("j", "i")
    s = re.sub(r"(.)\1+", r"\1", s)
    return re.sub(r"[aeiou]$", "", s.split(" ")[0]) if s else ""


def nome_completo(p):
    return f"{p.get('nome', '')} {p.get('cognome', '')}".strip()


def main():
    ap = argparse.ArgumentParser(description="Ricostruzione delle parentele")
    ap.add_argument("raccolta", help="file prodotto da raccolta.py")
    ap.add_argument("--io", help="file con i tuoi dati e quelli dei parenti che conosci (vedi io_esempio.json)")
    ap.add_argument("--out", default="albero.json")
    ap.add_argument("--html", default="albero.html")
    ap.add_argument("--profilo", help="famiglia.json: luoghi d'origine e fonti mirate")
    a = ap.parse_args()
    raccolta = json.load(open(a.raccolta, encoding="utf-8"))
    if a.profilo and os.path.exists(a.profilo):
        LUOGHI_ORIGINE[:] = json.load(open(a.profilo, encoding="utf-8")).get("luoghi_origine", [])
    io = json.load(open(a.io, encoding="utf-8")) if a.io else None
    ris = analizza(raccolta, io)
    if a.profilo and os.path.exists(a.profilo):
        ris["profilo"] = json.load(open(a.profilo, encoding="utf-8"))
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(ris, f, ensure_ascii=False, indent=1)
    modello = os.path.join(os.path.dirname(os.path.abspath(__file__)), "albero_modello.html")
    html = open(modello, encoding="utf-8").read()
    dati = json.dumps(ris, ensure_ascii=False).replace("</", "<\\/")
    html = html.replace("/*__DATI__*/null", dati)
    with open(a.html, "w", encoding="utf-8") as f:
        f.write(html)
    log(f"\n{len(ris['persone'])} persone, {len(ris['genitori'])} legami genitore-figlio, "
        f"{len(ris['ipotesi'])} ipotesi deboli, {len(ris['avvisi'])} avvisi.")
    log(f"Salvati {a.out} e {a.html} (apri {a.html} nel browser).")


if __name__ == "__main__":
    main()
