#!/usr/bin/env bash
# Scarica i dati di oggi e prepara la cartella da pubblicare.
# Uso: tool/aggiorna.sh <cartella dei dati> <cartella del sito>
#
# OpenSkiData chiede al massimo uno scaricamento al giorno: se la versione di
# oggi è già pubblicata non si fa nulla. I rifugi si chiedono a Overpass una
# volta a settimana. Se i dati non sono credibili ci si ferma, e resta
# pubblicata la versione di prima.
set -euo pipefail
cd "$(dirname "$0")/.."
data=$1 site=$2
url=${SITO:-https://luca2000123.github.io/skicarve-piste}
# Su Windows python3 può essere solo un rimando allo store.
python=python3; python3 -c '' 2>/dev/null || python=python
today=$(date -u +%F)
mkdir -p "$data" "$site"

say() { [ -z "${GITHUB_OUTPUT:-}" ] || echo "nuove=$1" >> "$GITHUB_OUTPUT"; }

# La versione pubblicata serve a controllare che non sia sparito troppo; la
# prima volta vale prima.json.
code=$(curl -sS --retry 2 -o "$data/index.json" -w '%{http_code}' "$url/index.json?t=$(date +%s)")
case $code in
  200) mv "$data/index.json" "$site/index.json" ;;
  404) cp tool/prima.json "$site/index.json" ;;
  *) echo "Non riesco a leggere la versione pubblicata: $code" >&2; exit 1 ;;
esac
if [ "$code" = 200 ] && grep -q "^{\"version\":\"$today\"" "$site/index.json"; then
  echo "La versione di oggi è già pubblicata"
  say no
  exit
fi

# Senza riprovare: ricominciare da capo un file enorme sarebbe un secondo
# scaricamento nello stesso giorno. Overpass rifiuta chi non dice chi è.
get() { curl -fsSL --compressed --max-time 2400 -A map-data-builder/1.0 "$@"; }

for name in runs lifts ski_areas; do
  get -o "$data/$name.geojson" "https://tiles.openskimap.org/geojson/$name.geojson"
done

huts="$data/huts.json"
if [ -z "$(find "$huts" -mtime -7 2>/dev/null)" ]; then
  query='[out:json][timeout:120];nwr["tourism"="alpine_hut"]["name"];out center tags;'
  # Se il server è occupato valgono quelli di prima.
  if get -o "$huts.nuovo" --data-urlencode "data=$query" https://overpass-api.de/api/interpreter &&
    "$python" -c 'import json,sys; d=json.load(open(sys.argv[1],encoding="utf-8")); sys.exit(bool(d.get("remark")) or not d["elements"])' "$huts.nuovo"; then
    mv "$huts.nuovo" "$huts"
  else
    rm -f "$huts.nuovo"
    [ -s "$huts" ] || { echo "Mancano i rifugi: riprovare più tardi" >&2; exit 1; }
  fi
fi

"$python" tool/build_map_data.py "$data" "$site" --date "$today"

# I file sostituiti restano due settimane: chi apre l'app di rado ha ancora
# l'elenco vecchio. Quelli attuali sono stati appena riscritti.
find "$site" -type f -name '*.gz' -mtime +14 -delete
cp pagina/* "$site/"
say si
