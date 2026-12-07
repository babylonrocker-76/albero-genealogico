# Immagine dell'albero genealogico.
# Con Docker vecchi (< 20.10.10) e immagini Debian recenti i thread possono fallire
# ("can't start new thread"): per questo la barra di avanzamento di pip è spenta e il
# server ha una modalità di riserva senza thread. Vedi LEGGIMI.md, sezione "Problemi".
ARG BASE=python:3.12-slim
FROM ${BASE}
WORKDIR /app
ENV PIP_PROGRESS_BAR=off PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
# la libreria anthropic serve solo per "Leggi l'atto con AI": se l'installazione fallisce l'app funziona lo stesso
RUN pip install --progress-bar off anthropic || echo "ATTENZIONE: anthropic non installato, lettura AI disattivata"
COPY raccolta.py analisi.py antenati.py server.py albero_modello.html famiglia.json dati_iniziali.json ./
ENV PORTA=8080 DATI=/dati PYTHONUNBUFFERED=1
VOLUME /dati
EXPOSE 8080
CMD ["python3", "server.py"]
