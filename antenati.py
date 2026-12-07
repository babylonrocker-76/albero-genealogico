#!/usr/bin/env python3
"""
antenati.py - Supporto al Portale Antenati (antenati.cultura.gov.it).

Cosa fa (e cosa no):
  * NON scandaglia il portale in automatico: non c'è un'API pubblica di ricerca
    e il portale non autorizza la raccolta massiva. Le ricerche si aprono con i link pronti.
  * Dato l'indirizzo di UN registro scelto da te (pagina della galleria o manifest IIIF),
    legge l'elenco delle pagine e ne mostra le immagini, una alla volta, su tua richiesta.
  * Facoltativo: legge un atto manoscritto con Claude (serve ANTHROPIC_API_KEY) e
    propone una trascrizione che tu controlli prima di salvarla.

Le immagini restano soggette alle condizioni del portale: uso personale, niente
ripubblicazione. Per pubblicarle va avvisato l'Archivio di Stato che conserva l'atto.
"""
import base64
import json
import os
import re
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from raccolta import consentito, scarica, UA  # noqa: E402

MODELLO_AI = os.environ.get("MODELLO_AI", "claude-opus-5-5")


def link_ricerca(cognome="", nome="", luogo=""):
    q = urllib.parse.urlencode({k: v for k, v in {"cognome": cognome, "nome": nome}.items() if v})
    return {
        "Cerca per nome (atti indicizzati)": "https://antenati.cultura.gov.it/search-nominative/?" + q,
        "Cerca nei registri (per località)": "https://antenati.cultura.gov.it/search-registry/?"
            + urllib.parse.urlencode({"localita": luogo} if luogo else {}),
    }


def _json(url, referer=None):
    if not consentito(url):
        raise PermissionError(f"robots.txt non consente l'accesso a {url}")
    h = {"User-Agent": UA, "Accept": "application/json,application/ld+json"}
    if referer:
        h["Referer"] = referer
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def trova_manifest(url):
    """Dall'indirizzo della galleria (…/ark:/12657/an_ua…) ricava l'URL del manifest IIIF."""
    if "manifest" in url:
        return url
    html = scarica(url)
    if not html:
        raise RuntimeError("pagina del registro non raggiungibile (o vietata da robots.txt)")
    for pattern in (r"manifestId\s*[:=]\s*['\"]([^'\"]+)['\"]",
                    r"(https://dam-antenati\.cultura\.gov\.it/[^'\"\s<>]*manifest[^'\"\s<>]*)",
                    r"['\"](https?://[^'\"]+/manifest(?:\.json)?)['\"]"):
        m = re.search(pattern, html)
        if m:
            return m.group(1)
    raise RuntimeError("manifest IIIF non trovato nella pagina: incolla direttamente l'indirizzo del manifest")


def _testo(v):
    """Etichette IIIF v2 (stringa / lista / {@value}) e v3 ({"it": [..]})."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return " ".join(_testo(x) for x in v)
    if isinstance(v, dict):
        if "@value" in v:
            return v["@value"]
        for k in ("it", "none", "en"):
            if k in v:
                return _testo(v[k])
        return " ".join(_testo(x) for x in v.values())
    return str(v)


def registro(url):
    murl = trova_manifest(url)
    m = _json(murl, referer="https://antenati.cultura.gov.it/")
    meta = {}
    for voce in m.get("metadata", []):
        meta[_testo(voce.get("label"))] = re.sub(r"<[^>]+>", "", _testo(voce.get("value")))
    pagine = []
    canvases = (m.get("sequences") or [{}])[0].get("canvases") or m.get("items") or []
    for c in canvases:
        servizio = None
        if "images" in c:  # IIIF v2
            res = c["images"][0]["resource"]
            serv = res.get("service") or {}
            if isinstance(serv, list):
                serv = serv[0]
            servizio = serv.get("@id") or serv.get("id")
            diretta = res.get("@id")
        else:  # IIIF v3
            body = c["items"][0]["items"][0]["body"]
            serv = body.get("service") or [{}]
            serv = serv[0] if isinstance(serv, list) else serv
            servizio = serv.get("@id") or serv.get("id")
            diretta = body.get("id")
        pagine.append({
            "etichetta": _testo(c.get("label")),
            "servizio": servizio,
            "anteprima": f"{servizio}/full/,220/0/default.jpg" if servizio else diretta,
            "immagine": f"{servizio}/full/!2500,2500/0/default.jpg" if servizio else diretta,
        })
    return {"manifest": murl, "galleria": url if url != murl else None,
            "titolo": _testo(m.get("label")), "metadati": meta, "pagine": pagine}


# --------------------------------------------------------------------------- lettura con AI
SCHEMA_PERSONA = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in
                   ("nome", "cognome", "eta", "professione", "luogo_nascita", "data_nascita", "residenza")},
    "required": ["nome", "cognome", "eta", "professione", "luogo_nascita", "data_nascita", "residenza"],
    "additionalProperties": False,
}
SCHEMA_ATTO = {
    "type": "object",
    "properties": {
        "tipo": {"type": "string", "enum": ["nascita", "matrimonio", "morte", "altro"]},
        "numero_atto": {"type": "string"},
        "data_atto": {"type": "string", "description": "AAAA-MM-GG se possibile"},
        "comune": {"type": "string"},
        "data_evento": {"type": "string", "description": "data della nascita/matrimonio/morte, AAAA-MM-GG"},
        "sesso_protagonista": {"type": "string", "enum": ["M", "F", ""]},
        "protagonista": SCHEMA_PERSONA,
        "padre": SCHEMA_PERSONA,
        "madre": SCHEMA_PERSONA,
        "coniuge": SCHEMA_PERSONA,
        "padre_coniuge": SCHEMA_PERSONA,
        "madre_coniuge": SCHEMA_PERSONA,
        "note": {"type": "string", "description": "parti incerte, annotazioni a margine, altri atti sulla pagina"},
        "affidabilita": {"type": "string", "enum": ["alta", "media", "bassa"]},
    },
    "required": ["tipo", "numero_atto", "data_atto", "comune", "data_evento", "sesso_protagonista",
                 "protagonista", "padre", "madre", "coniuge", "padre_coniuge", "madre_coniuge",
                 "note", "affidabilita"],
    "additionalProperties": False,
}
ISTRUZIONI = """Sei un paleografo esperto di registri italiani di stato civile e parrocchiali (sec. XVI-XX).
Trascrivi l'atto nell'immagine e compila i campi. Regole:
- Protagonista: il neonato (nascita), lo sposo (matrimonio), il defunto (morte). Il "coniuge" è la sposa
  nel matrimonio, il coniuge del defunto nella morte, vuoto nella nascita. padre/madre sono i genitori del
  protagonista; padre_coniuge/madre_coniuge quelli del coniuge.
- Se la pagina contiene più atti, usa quello indicato dall'utente o, in mancanza, il primo; citane gli altri nelle note.
- Lascia vuoto ("") ciò che non leggi con ragionevole sicurezza. Non inventare. Segna i dubbi nelle note.
- Nomi in forma moderna italiana (es. "Gio. Batta" -> "Giovanni Battista"), ma riporta la grafia originale nelle note se diversa.
- Indica "fu" (genitore già defunto) nelle note. Età in anni come numero."""


def leggi_atto(url_immagine, indicazioni=""):
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        raise RuntimeError("lettura automatica non attiva: imposta ANTHROPIC_API_KEY nel container")
    import anthropic  # installato nell'immagine Docker
    if not consentito(url_immagine):
        raise PermissionError("robots.txt non consente di scaricare questa immagine")
    req = urllib.request.Request(url_immagine, headers={"User-Agent": UA, "Referer": "https://antenati.cultura.gov.it/"})
    with urllib.request.urlopen(req, timeout=60) as r:
        dati = r.read()
        tipo_mime = (r.headers.get_content_type() or "image/jpeg")
    client = anthropic.Anthropic()
    risposta = client.beta.messages.create(
        model=MODELLO_AI,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA_ATTO}},
        system=ISTRUZIONI,
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": tipo_mime,
                                         "data": base64.standard_b64encode(dati).decode()}},
            {"type": "text", "text": "Trascrivi questo atto." + (f" Indicazioni: {indicazioni}" if indicazioni else "")},
        ]}],
    )
    if risposta.stop_reason == "refusal":
        raise RuntimeError("il modello ha rifiutato la richiesta")
    testo = next(b.text for b in risposta.content if b.type == "text")
    return json.loads(testo)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Portale Antenati: elenco pagine di un registro / lettura di un atto")
    ap.add_argument("url", help="indirizzo della galleria del registro, del manifest o (con --leggi) dell'immagine")
    ap.add_argument("--leggi", action="store_true", help="trascrivi l'immagine con Claude")
    a = ap.parse_args()
    out = leggi_atto(a.url) if a.leggi else registro(a.url)
    print(json.dumps(out, ensure_ascii=False, indent=1))
