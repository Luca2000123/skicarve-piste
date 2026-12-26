# Dati delle piste per SkiCarve

Ogni giorno un'azione scarica piste e impianti da [OpenSkiData](https://openskidata.org), i rifugi da OpenStreetMap, li divide in riquadri da 0,25 gradi e li pubblica su <https://luca2000123.github.io/skicarve-piste/>. L'app scarica solo i riquadri cambiati.

- `tool/aggiorna.sh` scarica al massimo una volta al giorno, come chiede OpenSkiData.
- `tool/build_map_data.py` prepara i file. Se i dati sono incompleti o è sparito più del 10%, si ferma e resta la versione di prima.
- GitHub può sospendere l'azione dopo 60 giorni senza modifiche al repository: si riaccende da Actions.

## Licenza dei dati
© OpenStreetMap contributors, OpenSkiMap.org, Skimap.org, con licenza [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Il database derivato ha la stessa licenza.
