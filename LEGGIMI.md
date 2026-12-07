# Albero dei Passagrilli (Asproli, Todi PG)

Questa versione è già impostata per i Passagrilli di Asproli con il file `famiglia.json`, che contiene
cognome, varianti, luoghi d'origine, fonti mirate e un modello di email per l'Archivio Storico di Todi.
Al primo avvio la ricerca parte da sola. Il pulsante **📍 Fonti** raccoglie i registri dove cercare la famiglia.
Per cercare un'altra famiglia non serve toccare nulla: usa il pulsante **🌿 Famiglie** (vedi sotto).

---

# Albero genealogico: ricerca in rete, ricostruzione delle parentele, vista ad albero

## Avvio con Docker (consigliato)

Nella cartella con questi file:

```
docker compose up -d --build
```

Poi apri `http://<indirizzo-del-server>:5050` da qualsiasi computer o telefono.
I dati (ricerche, quello che inserisci a mano, file GEDCOM) restano nella cartella `./dati`.
Senza compose: `docker build -t albero . && docker run -d -p 5050:5050 -v $PWD/dati:/dati albero`.

Nessuna protezione con password per ora: chiunque raggiunga la porta 5050 vede e modifica l'albero.

## Come si usa

1. **Nuova ricerca**: scegli il cognome (facoltativi: nome, luogo, anni, pagine web da leggere come
   necrologi o articoli, file GEDCOM). La ricerca gira sul server e dura qualche minuto.
2. **Aggiungi persona**: inserisci te stesso («Sono io»), i genitori, i nonni che conosci.
   I segnaposto «+ padre» / «+ madre» sopra ogni persona servono per completare l'albero.
3. Collega i tuoi dati a quelli trovati: «È la stessa persona di…» unisce due schede,
   «Modifica / completa» corregge i dati trovati, «Conferma» accetta un'ipotesi.
4. **Rianalizza** ricalcola le parentele tenendo conto di quello che hai inserito.
   Alla ricerca successiva vengono cercati anche i cognomi dei parenti inseriti a mano (es. il cognome di tua madre).

## La ricerca va avanti con i nomi che aggiungi

- I risultati delle ricerche **si sommano**: una nuova ricerca (anche se una fonte non risponde) non cancella mai quello che era già stato trovato. Per ripartire da zero cancella `dati/raccolta.json`.
- Ogni volta che aggiungi o modifichi qualcuno, dopo circa 20 secondi senza altre modifiche parte da sola una **ricerca mirata** sui cognomi nuovi (WikiTree, Wikidata, siti locali) e, se la ricerca web è attiva, sui nomi completi nuovi; poi l'analisi riunisce vecchi e nuovi risultati. In basso compare «Cerco i nomi aggiunti…». L'attesa si cambia con `-e ATTESA_AGGIORNAMENTO=secondi`.
- Le persone aggiunte dopo l'ultima ricerca vengono cercate **una per una con nome e cognome** (WikiTree, Wikidata, siti locali), anche se il cognome era già stato cercato.
- Il pulsante di stato in alto (pallino colorato) dice sempre cosa sta succedendo: verde = aggiornato, giallo = sta per cercare i nomi nuovi, blu = ricerca in corso, rosso = errore o ricerca automatica non disponibile. Cliccandolo vedi le ultime ricerche (cosa ha cercato, quanti dati nuovi) e la **versione dell'app in esecuzione**; c'è anche «Cerca ora i nomi aggiunti».
- Per controllare dal server: `docker logs --tail 50 albero-genealogico` (o il nome del tuo container). All'avvio compare `Albero genealogico [2026-12-07 · ricerca automatica v2]` e `Ricerca automatica sui nomi aggiunti: attiva`; a ogni salvataggio `Dati a mano salvati…` e poi `Ricerca mirata finita: …`.
- Le persone trovate ma non ancora collegate a te restano nell'albero, accanto al tuo, come «ramo trovato, non ancora collegato a te».

## Eliminare persone e aggiungere fratelli

- **🗑 Elimina** (nella scheda di ogni persona, con conferma): una persona inserita da te viene tolta con i suoi legami; una persona trovata in rete viene **esclusa**, cioè sparisce dall'albero e le ricerche successive (automatiche e complete) non la riportano. Le persone escluse sono in **⋯ → Persone escluse**, da dove si possono ripristinare.
- **＋ Fratello/Sorella**: la persona nuova ha gli stessi genitori. Se i genitori non sono ancora noti viene creato un «(padre da identificare)» in comune, da completare quando lo scopri. I fratelli di chi sta in fondo all'albero (di solito tu) compaiono accanto a lui/lei; quelli degli antenati sono nella scheda, sezione «Fratelli e sorelle». Ogni fratello aggiunto viene cercato in rete con la ricerca automatica.

## Più famiglie (🌿 Famiglie)

Nella stessa app puoi tenere alberi separati per famiglie diverse, per esempio quella del ramo materno.

1. Premi **🌿 Famiglie** nella barra in alto (oppure **⋯ → 🌱 Nuova famiglia…**).
2. Nella parte «Nuova famiglia» scrivi il **cognome**, il **luogo d'origine** (comune o frazione) e, se vuoi,
   le **altre grafie** del cognome separate da virgola.
3. Premi **Inizia l'albero**: l'albero parte vuoto, la ricerca in rete comincia subito e il pulsante
   **📍 Fonti** ha già i link per quel cognome e quel luogo (Portale Antenati, FamilySearch, Geni, necrologi…).

Per tornare a un'altra famiglia apri di nuovo **🌿 Famiglie** e toccala. Ogni famiglia ha il suo indirizzo
(`…:5050/?famiglia=rossi-citta-di-castello`), che puoi salvare nei preferiti del telefono.

Ogni albero è indipendente: persone, ricerche, GEDCOM caricati e la stessa ricerca in rete non si
mescolano. L'albero dei Passagrilli resta dov'era (`dati/manuali.json`, `dati/albero.json`…) e i dati di
partenza di Domenico e Gelsomina vanno solo lì. Le altre famiglie stanno in `dati/famiglie/<nome>/`, e
l'elenco in `dati/famiglie.json`. Per eliminare una famiglia cancella la sua cartella e la sua voce in
`dati/famiglie.json`. Si fa una ricerca in rete alla volta: se ne parte una mentre un'altra famiglia sta
cercando, l'app chiede di aspettare.

## Portale Antenati (atti originali)

Pulsante **📜 Portale Antenati**:

1. I link aprono sul portale la ricerca **per nome** (atti già indicizzati) e la ricerca **dei registri** del comune.
2. Copi l'indirizzo della pagina del registro (`…/ark:/12657/an_ua…`) e lo incolli nell'app. L'app legge il
   manifest IIIF e mostra le pagine una alla volta, con le miniature e lo zoom.
3. Trascrivi l'atto nel modulo accanto all'immagine (nascita, matrimonio o morte). Con «Salva l'atto nell'albero»
   l'app crea le persone (protagonista, genitori, coniuge, suoceri), i legami e calcola l'anno di nascita dall'età.
   Le persone già presenti si collegano con «È già nell'albero?».
4. Per una scheda di «Cerca per nome» puoi incollarne il testo e l'app compila il modulo.
5. Facoltativo: **✨ Leggi l'atto con AI** propone una trascrizione del manoscritto (Claude Opus 5.5).
   Serve una chiave API Anthropic: `ANTHROPIC_API_KEY=sk-ant-... docker compose up -d`. Ogni lettura costa
   qualche centesimo. Controlla sempre la proposta sull'immagine prima di salvare.

Cosa non fa, di proposito: non scarica né scandaglia registri interi e non interroga la ricerca per nome
in automatico. Il portale non offre un'API pubblica di ricerca, e le immagini sono concesse per uso personale.
Per pubblicarle va avvisato l'Archivio di Stato che conserva l'atto.

Puoi anche aprire direttamente un registro con `http://<server>:5050/#antenati=<indirizzo del registro>`.

## Incrocio delle fonti

Dopo ogni ricerca o con **↻ Rianalizza**, l'analisi confronta tutte le fonti:

- **stessa persona in fonti diverse**: le schede vengono unite e il pannello mostra il **confronto fonti**
  campo per campo. ✔2 o ✔3 sulla scheda indica quante fonti indipendenti la confermano.
- **conflitti** (⚠): anno o luogo di nascita o morte diversi tra le fonti, nome scritto in modo diverso.
- **legami confermati da più fonti**: la confidenza sale (es. due fonti all'80% danno il 96%).
- **possibili doppioni**: schede simili ma non abbastanza da unirle da sole (es. Ferraresi/Ferrarese, anni vicini).
  Le confermi con «Unisci» o le scarti con «Diversi».
- **dati più significativi**: punteggio da 0 a 100 che premia gli antenati diretti, le conferme da fonti indipendenti
  e gli atti originali.

## Fonti

| Fonte | Come |
|---|---|
| WikiTree | API pubblica ufficiale |
| Wikidata | endpoint SPARQL pubblico (soprattutto persone note) |
| Pagine web che indichi tu | scaricate solo se `robots.txt` lo permette, 2 secondi di pausa tra le richieste |
| Siti del territorio | diocesi, giornale locale, onoranze funebri: si usa la ricerca interna pubblica dei siti WordPress (`/wp-json/wp/v2/search`), solo se `robots.txt` lo permette. Gli articoli trovati vengono letti e le frasi del tipo «nasce a Todi il 25 aprile 1929, da Mellito e Barbara Quaglietti» diventano persone e legami (ipotesi al 60%). L'elenco dei siti è in `famiglia.json`, voce `siti_ricerca` |
| Ricerca web (facoltativa) | API ufficiale di Brave Search: crea una chiave gratuita su https://brave.com/search/api/ e avvia il container con `-e BRAVE_API_KEY=...`. Le pagine trovate vengono lette come sopra; Facebook, LinkedIn, FamilySearch, Geneanet e simili restano solo come link |
| FamilySearch, Geni, MyHeritage, Ancestry | i loro termini vietano la raccolta automatica: esporta il tuo albero in GEDCOM e caricalo |
| Portale Antenati | ricerca con link pronti; registri aperti uno alla volta tramite IIIF; trascrizione assistita (anche con AI) |

## Confidenza dei legami

- **blu**: inserito da te (100%)
- **verde** ≥80%: dichiarato da un albero pubblico (GEDCOM 90%, Wikidata 85%, WikiTree 80%), confermato da più fonti cresce
- **arancio tratteggiato** 50–79%: probabile
- **rosso puntinato** <50%: debole (es. figli elencati in un necrologio, 45%)
- **ipotesi deboli** (10–35%): possibili padri suggeriti solo da cognome, età, luogo e tradizione del nome del nonno. Non entrano nell'albero finché non le confermi.

Se due fonti danno la stessa persona, le schede vengono unite solo con cognome e nome uguali
e anno di nascita (o di morte) entro un anno. Età implausibili tra genitore e figlio abbassano la confidenza e generano un avviso.

**Tutte le parentele trovate automaticamente sono ipotesi.** Vanno verificate sugli atti originali
(Portale Antenati, archivi parrocchiali, anagrafe comunale).

## Senza Docker

Serve solo Python 3.8 o superiore, senza librerie da installare:

```
python3 server.py                        # web app su http://localhost:5050
# oppure a riga di comando:
python3 raccolta.py --cognome Rossi --luogo Napoli --io dati_manuali.json
python3 analisi.py raccolta.json --io dati_manuali.json   # crea albero.html, si apre offline
```

## Problemi

**La ricerca trova poco.** Per un cognome raro come Passagrilli è normale che WikiTree e Wikidata non abbiano nessuno: le informazioni stanno negli atti (Antenati, FamilySearch, archivio di Todi) e nelle pagine locali (necrologi, biografie). Apri «Cerca in rete» → «Prova la connessione alle fonti»: se tutte le voci sono rosse il container non esce su Internet (vedi sotto); se solo WikiTree è rosso con 429 sta limitando le richieste, riprova più tardi.


**`RuntimeError: can't start new thread` durante `docker build` o all'avvio.** Succede con le versioni
di Docker più vecchie della 20.10.10 (per esempio quelle di CentOS/RHEL 7). Il loro filtro di sicurezza
(seccomp) non conosce la chiamata `clone3` usata dalle immagini Debian recenti, e i thread falliscono.

- La build ora tiene spenta la barra di avanzamento di pip, che era la parte che creava il thread.
- `docker-compose.yml` avvia il container con `security_opt: seccomp:unconfined`. Senza compose:
  `docker run -d --name albero -p 5050:5050 -v $PWD/dati:/dati --security-opt seccomp=unconfined --restart unless-stopped tree`
- Se manca anche quello, il server parte comunque in modalità ridotta: una richiesta alla volta, e la ricerca
  blocca la pagina finché non finisce.
- Oppure usa la **variante per Docker vecchi** (sotto).
- Soluzione definitiva: aggiornare Docker (`docker version` per vedere la versione installata).

**La ricerca non trova nulla.** Apri 🔍 Ricerca e premi **📡 Prova la connessione alle fonti**.
- Se tutte le fonti risultano ❌, il container non esce su Internet. In una rete aziendale serve il proxy:
  `docker run ... -e HTTPS_PROXY=http://proxy.azienda:8080 -e HTTP_PROXY=http://proxy.azienda:8080 ...`
  (lo stesso proxy che usa il server: `echo $https_proxy` oppure `cat /etc/profile.d/*proxy*`).
  Controlla anche il DNS del container: `docker exec albero python3 -c "import socket;print(socket.gethostbyname('api.wikitree.com'))"`.
- Se le fonti sono ✅ ma i risultati sono 0, le fonti online non conoscono il cognome. Succede spesso con i cognomi rari:
  parti dai tuoi dati e dagli atti del Portale Antenati.

## Variante per Docker vecchi

`Dockerfile.legacy` parte da Debian 11 (bullseye), che non ha il problema dei thread, e non usa sintassi recenti.

```
docker build -f Dockerfile.legacy -t tree-legacy .
mkdir -p dati
docker run -d --name albero -p 5050:5050 -v $PWD/dati:/dati --restart unless-stopped tree-legacy
docker logs albero        # deve comparire "in ascolto su http://0.0.0.0:5050" senza ATTENZIONE
```

Con docker-compose: `docker-compose -f docker-compose.legacy.yml up -d --build`.

Se il server usa SELinux (CentOS/RHEL) e la cartella dati non è scrivibile, monta il volume con `-v $PWD/dati:/dati:Z`.
Se la porta 5050 non si raggiunge da un altro computer, apri il firewall:
`firewall-cmd --add-port=5050/tcp --permanent && firewall-cmd --reload`.
