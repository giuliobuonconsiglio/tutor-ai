#!/bin/sh
# Prepara Tutor AI su un Mac che non ha niente: copia il programma, scarica Python e i componenti.
# Uso: setup.sh RISORSE CARTELLA. Lo lancia l'app a ogni apertura: se è già tutto a posto finisce subito.
# Sullo stdout: «FASE testo» (mostrato nella finestra) e «ERRORE testo»; il resto va nel registro.
set -eu
RES=$1
CASA=$2
LOG=${TUTOR_LOG:-"$HOME/Library/Logs/Tutor AI.log"}
mkdir -p "$(dirname "$LOG")" "$CASA/strumenti" "$CASA/data"
exec 2>"$LOG"

versione() { cat "$1/VERSIONE" 2>/dev/null || echo 0; }

if [ "$(versione "$RES/programma")" -gt "$(versione "$CASA/programma")" ]; then
    rm -rf "$CASA/programma.nuovo"
    mkdir "$CASA/programma.nuovo"
    (cd "$RES/programma" && COPYFILE_DISABLE=1 tar cf - .) | (cd "$CASA/programma.nuovo" && tar xf -)
    rm -rf "$CASA/programma.vecchio"
    if [ -d "$CASA/programma" ]; then mv "$CASA/programma" "$CASA/programma.vecchio"; fi
    mv "$CASA/programma.nuovo" "$CASA/programma"
fi

LISTA="$CASA/programma/requirements.lock"
FIRMA=$(cksum "$LISTA" | cut -d' ' -f1,2)
if [ -x "$CASA/ambiente/bin/python" ] && [ "$(cat "$CASA/strumenti/ambiente.ok" 2>/dev/null)" = "$FIRMA" ]; then exit 0; fi

if [ ! -x "$CASA/ambiente/bin/python" ] && [ "$(df -Pk "$CASA" | awk 'NR==2 {print $4}')" -lt 6000000 ]; then
    echo "ERRORE Servono almeno 6 GB liberi sul disco. Fai spazio e riapri l'app."
    exit 1
fi
cat "$RES/uv" >"$CASA/strumenti/uv"         # copia senza il segno «scaricato da Internet», altrimenti macOS lo blocca
chmod +x "$CASA/strumenti/uv"
export UV_PYTHON_INSTALL_DIR="$CASA/strumenti/python" UV_CACHE_DIR="$CASA/strumenti/cache" UV_NO_PROGRESS=1 UV_NO_CONFIG=1
if [ ! -x "$CASA/ambiente/bin/python" ]; then
    echo "FASE Prima apertura: scarico Python (passo 1 di 2)…"
    "$CASA/strumenti/uv" venv --clear --managed-python --python 3.12 "$CASA/ambiente"
fi
echo "FASE Scarico i componenti: possono servire 5-10 minuti, succede solo adesso…"
"$CASA/strumenti/uv" pip sync --compile-bytecode --python "$CASA/ambiente/bin/python" "$LISTA"
rm -rf "$CASA/strumenti/cache"
echo "$FIRMA" >"$CASA/strumenti/ambiente.ok"
echo "FASE Avvio del tutor…"
