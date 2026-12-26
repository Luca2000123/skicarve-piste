#!/usr/bin/env python3
"""Prepara piste, impianti e comprensori per la mappa di SkiCarve.

Uso: python3 tool/build_map_data.py <cartella OpenSkiData> <uscita> --pack assets/mappa
Nella cartella servono runs.geojson, lifts.geojson e ski_areas.geojson, scaricati
da https://openskidata.org al massimo una volta al giorno. Se c'è anche huts.json si
aggiungono i rifugi; è la risposta di un server Overpass, da chiedere di rado:
  [out:json][timeout:120];nwr["tourism"="alpine_hut"]["name"];out center tags;

Il mondo è diviso in riquadri di 0,25 gradi: l'app carica quelli inquadrati. Il nome
di ogni file contiene l'impronta del contenuto, quindi si riscarica solo ciò che è
cambiato. index.json si scrive per ultimo: finché non c'è, vale la versione di prima.

I repository skicarve e skicarve-piste ne hanno una copia uguale, con il suo test.

Dati ODbL: © OpenStreetMap contributors, OpenSkiMap.org, Skimap.org.
"""

import argparse
import datetime
import gzip
import hashlib
import json
import math
import re
from pathlib import Path

CELL = 0.25
TOURS = re.compile(r"sellaronda|gebirgsjäger|first world war|grande guerra", re.IGNORECASE)
MAX_LOSS = 0.1
HUT_M = 500  # oltre, con gli sci ai piedi non ci si arriva
RAIL = {"funicular", "railway"}


class BadSource(Exception):
    """I dati non sono credibili: non si pubblicano."""


def read(path):
    """Gli elementi di un file OpenSkiData: uno per riga, con la virgola a parte."""
    with open(path, encoding="utf-8") as lines:
        next(lines)
        for line in lines:
            text = line.strip()
            if text in ("", ","):
                continue
            if text.startswith("]}"):
                return
            try:
                yield json.loads(text)
            except json.JSONDecodeError as error:
                raise BadSource(f"{path}: riga rovinata o file interrotto") from error
    raise BadSource(f"{path}: file interrotto")


def rings(geometry):
    """Le linee che compongono una geometria, contorni compresi."""
    kind, coordinates = geometry["type"], geometry["coordinates"]
    if kind == "Point":
        return [[coordinates]]
    if kind == "LineString":
        return [coordinates]
    if kind == "Polygon":
        return coordinates
    return [ring for polygon in coordinates for ring in polygon]


def rounded(coordinates):
    if isinstance(coordinates[0], (int, float)):
        point = [round(coordinates[0], 5), round(coordinates[1], 5)]
        return point + [round(coordinates[2])] if len(coordinates) > 2 else point
    return [rounded(c) for c in coordinates]


def cells_of(geometry):
    """I riquadri attraversati, anche dove un tratto lungo non ha punti."""
    found = set()
    for line in rings(geometry):
        for a, b in zip(line, line[1:] or line):
            steps = max(1, math.ceil(max(abs(a[0] - b[0]), abs(a[1] - b[1])) / (CELL / 10)))
            for i in range(steps + 1):
                lon = a[0] + (b[0] - a[0]) * i / steps
                lat = a[1] + (b[1] - a[1]) * i / steps
                found.add((math.floor(lon / CELL), math.floor(lat / CELL)))
    return {f"{x}_{y}" for x, y in found}


def length_km(line):
    total = 0
    for a, b in zip(line, line[1:]):
        x = math.radians(b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
        total += math.hypot(x, math.radians(b[1] - a[1])) * 6371
    return total


def own_name(name):
    """Senza i giri che passano di lì ("Sellaronda verde, Sellaronda grün, Boè" diventa "Boè")."""
    if not name:
        return None
    parts = [part.strip() for part in name.split(",")]
    own = [part for part in parts if part and not TOURS.search(part)]
    return ", ".join(dict.fromkeys(own)) if own else parts[0]


def feature(source, kind, extra):
    p = source["properties"]
    properties = {"id": p["id"], "kind": kind, "name": own_name(p.get("name")), **extra(p), "ref": p.get("ref"),
                  "osm": next((s["id"] for s in p["sources"] if s["type"] == "openstreetmap"), None),
                  "areas": [a["properties"]["id"] for a in p["skiAreas"]]}
    geometry = source["geometry"]
    heights = [point[2] for line in rings(geometry) for point in line if len(point) > 2]
    if heights:
        properties |= {"top": round(max(heights)), "bottom": round(min(heights))}
    if geometry["type"] == "LineString":
        properties["length"] = round(length_km(geometry["coordinates"]) * 1000)
    return {"type": "Feature",
            "geometry": {"type": geometry["type"], "coordinates": rounded(geometry["coordinates"])},
            "properties": {k: v for k, v in properties.items() if v is not None}}


def wanted_run(p):
    # Lo scialpinismo non battuto non è una pista, anche se passa in un comprensorio.
    if "skitour" in p["uses"] and p.get("grooming") in (None, "backcountry"):
        return False
    return (p["status"] == "operating" and {"downhill", "connection"} & set(p["uses"])
            and (p["skiAreas"] or p.get("grooming") != "backcountry"))


def wanted_lift(p):
    # Metropolitane e ferrovie fuori dai comprensori non servono a chi scia.
    return p["status"] == "operating" and (p["skiAreas"] or p["liftType"] not in RAIL)


def load(runs, lifts):
    for source in read(runs):
        if wanted_run(source["properties"]):
            yield feature(source, "run", lambda p: {"difficulty": p.get("difficulty"), "oneway": p.get("oneway")})
    for source in read(lifts):
        if wanted_lift(source["properties"]):
            yield feature(source, "lift", lambda p: {
                "type": p["liftType"], "oneway": p.get("oneway"), "duration": p.get("duration"),
                "occupancy": p.get("occupancy"), "capacity": p.get("capacity")})


def distance_m(point, line):
    """Quanto dista il punto dalla linea, su un piano: basta per poche centinaia di metri."""
    east = 111_320 * math.cos(math.radians(point[1]))
    flat = [((c[0] - point[0]) * east, (c[1] - point[1]) * 110_574) for c in line]
    best = min(math.hypot(*c) for c in flat)
    for (ax, ay), (bx, by) in zip(flat, flat[1:]):
        dx, dy = bx - ax, by - ay
        if size := dx * dx + dy * dy:
            t = max(0, min(1, -(ax * dx + ay * dy) / size))
            best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


def load_huts(path, features):
    """I rifugi vicini a una pista o a un impianto, con il comprensorio del più vicino."""
    answer = json.loads(Path(path).read_text(encoding="utf-8"))
    if answer.get("remark") or not answer["elements"]:
        raise BadSource(f"{path}: risposta incompleta")
    margin = 0.02  # più di 500 m anche in longitudine, fino a 75 gradi di latitudine
    by_cell = {}
    for item, cells in features:
        points = [c for line in rings(item["geometry"]) for c in line]
        lons, lats = [c[0] for c in points], [c[1] for c in points]
        box = (min(lons) - margin, min(lats) - margin, max(lons) + margin, max(lats) + margin)
        for key in cells:
            by_cell.setdefault(key, []).append((box, item))
    for element in answer["elements"]:
        spot = element.get("center", element)
        lon, lat = round(spot["lon"], 5), round(spot["lat"], 5)
        around = {key for x in (-margin, margin) for y in (-margin, margin)
                  for key in cells_of({"type": "Point", "coordinates": [lon + x, lat + y]})}
        near = {}
        for key in around:
            for (west, south, east, north), item in by_cell.get(key, ()):
                p = item["properties"]
                if p["id"] not in near and west <= lon <= east and south <= lat <= north:
                    near[p["id"]] = (min(distance_m((lon, lat), line) for line in rings(item["geometry"])), p["areas"])
        distance, areas = min(near.values(), key=lambda n: n[0], default=(math.inf, []))
        if distance > HUT_M:
            continue
        tags = element["tags"]
        height = re.match(r"\s*(\d{2,4})(?:[.,]\d+)?\s*(?:m\b.*)?$", tags.get("ele", ""))
        properties = {"id": f"{element['type']}/{element['id']}", "kind": "hut", "name": tags["name"], "areas": areas}
        if height:
            properties["top"] = int(height[1])
        yield {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": properties}


def place_of(p):
    for place in p.get("places") or []:
        names = (place.get("localized") or {}).get("en") or {}
        return {"country": place.get("iso3166_1Alpha2"), "region": names.get("region"), "place": names.get("locality")}
    return {}


def summarize_areas(path, features):
    """I comprensori da discesa che hanno almeno una pista o un impianto, dal più grande."""
    found = {}
    for source in read(path):
        p = source["properties"]
        if p["name"] and p["status"] in ("operating", None) and "downhill" in p["activities"]:
            found[p["id"]] = {"id": p["id"], "name": p["name"], **place_of(p), "km": 0, "runs": 0, "lifts": 0,
                              "bbox": [180, 90, -180, -90], "cells": set()}
    for item, cells in features:
        p, geometry = item["properties"], item["geometry"]
        for area in (found[id] for id in p["areas"] if id in found):
            points = [point for line in rings(geometry) for point in line]
            box = area["bbox"]
            area["bbox"] = [min(box[0], *(c[0] for c in points)), min(box[1], *(c[1] for c in points)),
                            max(box[2], *(c[0] for c in points)), max(box[3], *(c[1] for c in points))]
            area["cells"] |= cells
            if "top" in p:
                area["high"] = max(area.get("high", p["top"]), p["top"])
                area["low"] = min(area.get("low", p["bottom"]), p["bottom"])
            area["runs" if p["kind"] == "run" else "lifts"] += 1
            if p["kind"] == "run" and geometry["type"] == "LineString":
                area["km"] += length_km(geometry["coordinates"])
    areas = [a for a in found.values() if a["runs"] or a["lifts"]]
    for area in areas:
        area["km"], area["cells"] = round(area["km"], 1), sorted(area["cells"])
    return sorted(areas, key=lambda a: (-a["km"], a["id"]))


def searchable(features, areas):
    """[nome, tipo, lon, lat, posizione del comprensorio o -1, difficoltà o tipo di impianto]."""
    position = {area["id"]: i for i, area in enumerate(areas)}
    names, seen = [], set()
    for item, cells in features:
        p = item["properties"]
        if "name" not in p:
            continue
        area = next((position[id] for id in p["areas"] if id in position), -1)
        key = (p["name"], p["kind"], area if area >= 0 else min(cells))
        if key in seen:
            continue
        seen.add(key)
        lon, lat = rings(item["geometry"])[0][0][:2]
        names.append([p["name"], p["kind"], lon, lat, area, p.get("difficulty") or p.get("type")])
    return names


def write(folder, name, value):
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    data = gzip.compress(text, 9, mtime=0)
    # L'impronta è del contenuto: compresso, cambia da un computer all'altro.
    path = f"{name}.{hashlib.sha256(text).hexdigest()[:10]}.json.gz"
    (folder / path).parent.mkdir(parents=True, exist_ok=True)
    (folder / path).write_bytes(data)
    return path


def build(runs, lifts, ski_areas, out, version, huts=None):
    out = Path(out)
    features = [(item, cells_of(item["geometry"])) for item in load(runs, lifts)]
    areas = summarize_areas(ski_areas, features)
    counts = {"runs": sum(f["properties"]["kind"] == "run" for f, _ in features), "areas": len(areas)}
    counts["lifts"] = len(features) - counts["runs"]
    if huts:
        found = [(item, cells_of(item["geometry"])) for item in load_huts(huts, features)]
        counts["huts"] = len(found)
        features += found
    old = out / "index.json"
    if old.exists():
        before = json.loads(old.read_text(encoding="utf-8"))
        for key, many in before["counts"].items():
            if counts.get(key, 0) < many * (1 - MAX_LOSS):
                raise BadSource(f"{key}: erano {many}, adesso {counts.get(key, 0)}")
    cells = {}
    for item, keys in features:
        for key in keys:
            cells.setdefault(key, []).append(item)
    index = {"version": version, "counts": counts}
    index["cells"] = {key: write(out, f"c/{key}", {"type": "FeatureCollection", "features": cells[key]})
                      for key in sorted(cells)}
    index["names"] = write(out, "names", searchable(features, areas))
    index["areas"] = write(out, "areas", areas)
    fresh = out / "index.json.nuovo"
    fresh.write_text(json.dumps(index, separators=(",", ":")), encoding="utf-8")
    fresh.replace(old)
    return counts


def current(out):
    """I file della versione attuale: nella cartella restano anche quelli vecchi."""
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    return ["index.json", index["areas"], index["names"], *index["cells"].values()]


def pack(out, target):
    """Tutti i file in uno solo, con la tabella di dove inizia ciascuno: va dentro l'app."""
    files, data = {}, bytearray()
    for name in current(out):
        content = (out / name).read_bytes()
        files[name] = [len(data), len(content)]
        data += content
    target.mkdir(parents=True, exist_ok=True)
    (target / "mappa.bin").write_bytes(data)
    table = {"version": hashlib.sha256(data).hexdigest()[:16], "size": len(data), "files": files}
    (target / "mappa.json").write_text(json.dumps(table, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--date", default=datetime.date.today().isoformat())
    parser.add_argument("--pack", type=Path, help="cartella dell'app, di solito assets/mappa")
    args = parser.parse_args()
    huts_file = args.source / "huts.json"
    print(build(*(args.source / f"{n}.geojson" for n in ("runs", "lifts", "ski_areas")), args.target, args.date,
                huts=huts_file if huts_file.exists() else None))
    if args.pack:
        pack(args.target, args.pack)
