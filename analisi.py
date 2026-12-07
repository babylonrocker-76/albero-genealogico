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


def estrai_da_testo(t, idx, cognome):
    """Estrae persone e legami da un necrologio/articolo. Euristica: confidenza bassa."""
    persone, genitori, coniugi = [], [], []
    testo = re.sub(r"\s+", " ", t["testo"])
    cn = norm(cognome)
    # il defunto: nome in MAIUSCOLO o dopo "è mancato/a", "è scomparso/a"...
    defunto = None
    for m in re.finditer(MAIUSC, testo):
        if cn in norm(m.group(0)):
            defunto = m.group(0).title()
            break
    if not defunto:
        m = re.search(r"(?:è (?:mancat|scompars|venut[oa] a mancare|decedut)[oa]?|ci ha lasciat[io]|si è spent[oa])\s*(?:\w+\s+){0,3}?(" + NOME + ")", testo)
        if m and cn in norm(m.group(1)):
            defunto = m.group(1)
    if not defunto:
        return persone, genitori, coniugi
    eta = re.search(r"di anni (\d{1,3})", testo)
    sesso = "F" if re.search(r"\b(mancata|scomparsa|deceduta|spenta|vedova|ved\.)", testo) else "M"
    base = f"testo:{idx}"
    parti = defunto.split()
    d = {"id": base + ":0", "nome": " ".join(parti[:-1]) if norm(parti[-1]) == cn else " ".join(parti[1:]),
         "cognome": cognome, "sesso": sesso, "nascita": {"data": None, "luogo": None},
         "morte": {"data": None, "luogo": None}, "fonte": "testo", "url": t["url"],
         "nota": f"Necrologio/articolo: «{t.get('titolo', '')[:80]}»" + (f", di anni {eta.group(1)}" if eta else "")}
    persone.append(d)
    contatore = [0]

    def nuova(nome, sesso_, cog=None):
        contatore[0] += 1
        toks = nome.split()
        if cog is None and len(toks) > 1:
            cog, nome = toks[-1], " ".join(toks[:-1])
        p = {"id": f"{base}:{contatore[0]}", "nome": nome, "cognome": cog or "", "sesso": sesso_,
             "nascita": {"data": None, "luogo": None}, "morte": {"data": None, "luogo": None},
             "fonte": "testo", "url": t["url"], "nota": "citato nel necrologio di " + defunto}
        persone.append(p)
        return p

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
    if m:
        for frammento in re.split(r",|\se\s", m.group(1)):
            frammento = re.split(r"\scon\s", frammento.strip())[0]  # "Anna con Marco": Marco è il partner
            n = re.match(NOME, frammento)
            if not n:
                continue
            nome = n.group(0)
            ha_cognome = len(nome.split()) > 1
            f = nuova(nome, "", None if ha_cognome else (cognome if sesso == "M" else ""))
            genitori.append((f["id"], d["id"], "padre" if sesso == "M" else "madre", 0.45,
                             "elencato/a tra i figli nel necrologio"))
    return persone, genitori, coniugi


# --------------------------------------------------------------------------- identità
def stessa_persona(a, b):
    """Probabilità (0..1) che due schede descrivano la stessa persona."""
    if norm(a.get("cognome")) != norm(b.get("cognome")) or not norm(a.get("cognome")):
        return 0
    na, nb = norm(a.get("nome")).split(), norm(b.get("nome")).split()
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
        ps, gs, cs = estrai_da_testo(t, i, cognome)
        schede += ps
        genitori_raw += gs
        coniugi_raw += cs
    log(f"Schede totali: {len(schede)}")

    per_id = {p["id"]: p for p in schede}
    # 1. fusione delle schede doppie (confronto solo dentro lo stesso cognome+iniziale)
    uf = UF()
    gruppi = defaultdict(list)
    for p in schede:
        nn = norm(p.get("nome")).split()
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
        k = (chiave_fonetica(p["cognome"]), chiave_fonetica(p["nome"]))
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
                if norm(a["cognome"]) != norm(b["cognome"]) or norm(a["nome"]) != norm(b["nome"]):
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
                if la and la == lb:
                    s += 0.15
                    motivi.append("stesso luogo")
                elif la and lb:
                    s -= 0.15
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
