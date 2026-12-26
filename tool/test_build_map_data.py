import gzip
import gzip
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tool.build_map_data import BadSource, build, own_name, pack


def area(id="a1", name="Alta Badia", status="operating", activities=("downhill",)):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [11.9, 46.55]},
            "properties": {"id": id, "name": name, "status": status, "activities": list(activities),
                           "places": [{"iso3166_1Alpha2": "IT", "localized": {"en": {
                               "country": "Italy", "region": "Trentino-Alto Adige", "locality": "Corvara"}}}]}}


def run(id="r1", coords=((11.90, 46.55, 2000.4), (11.91, 46.55, 1900)), name="Boè", difficulty="easy",
        uses=("downhill",), status="operating", areas=("a1",), grooming="classic", kind="LineString"):
    geometry = [list(c) for c in coords]
    return {"type": "Feature",
            "geometry": {"type": kind, "coordinates": [geometry] if kind == "Polygon" else geometry},
            "properties": {"id": id, "name": name, "difficulty": difficulty, "uses": list(uses), "status": status,
                           "ref": None, "oneway": None, "grooming": grooming,
                           "skiAreas": [area(a) for a in areas], "sources": [{"type": "openstreetmap", "id": "way/1"}]}}


def lift(id="l1", coords=((11.90, 46.55, 1500), (11.92, 46.56, 2000)), kind="gondola", status="operating",
         areas=("a1",)):
    return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [list(c) for c in coords]},
            "properties": {"id": id, "name": "Boè", "liftType": kind, "status": status, "ref": "3",
                           "oneway": None, "duration": 480, "occupancy": 10, "capacity": 2400,
                           "skiAreas": [area(a) for a in areas], "sources": [{"type": "openstreetmap", "id": "way/2"}]}}


class BuildMapData(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.out = self.folder / "out"

    def source(self, name, features, complete=True):
        text = '{"type": "FeatureCollection", "features":[\n' + "\n,\n".join(json.dumps(f) for f in features)
        path = self.folder / name
        path.write_text(text + ("\n]}" if complete else ""), encoding="utf-8")
        return path

    def build(self, runs=(), lifts=(), areas=None, **options):
        return build(self.source("runs", runs), self.source("lifts", lifts),
                     self.source("areas", [area()] if areas is None else areas), self.out, "2026-12-25", **options)

    def index(self):
        return json.loads((self.out / "index.json").read_text())

    def read(self, name):
        return json.loads(gzip.decompress((self.out / name).read_bytes()))

    def cell(self, key):
        return self.read(self.index()["cells"][key])["features"]

    def test_divide_in_riquadri(self):
        self.build([run()], [lift()])
        self.assertEqual(self.index()["version"], "2026-12-25")
        self.assertEqual(list(self.index()["cells"]), ["47_186"])
        pista, impianto = self.cell("47_186")
        self.assertEqual(pista["properties"], {"id": "r1", "kind": "run", "name": "Boè", "difficulty": "easy",
                                               "osm": "way/1", "areas": ["a1"],
                                               "length": 765, "top": 2000, "bottom": 1900})
        self.assertEqual(pista["geometry"]["coordinates"][0], [11.9, 46.55, 2000])
        self.assertEqual(impianto["properties"]["type"], "gondola")
        self.assertEqual(impianto["properties"]["duration"], 480)
        self.assertEqual((impianto["properties"]["bottom"], impianto["properties"]["top"]), (1500, 2000))

    def test_chi_attraversa_il_confine_sta_intero_in_tutti_i_riquadri(self):
        # Il tratto lungo salta il riquadro di mezzo senza avere punti dentro.
        self.build([run(coords=((11.70, 46.55, 2000), (12.05, 46.55, 1500)))])
        self.assertEqual(sorted(self.index()["cells"]), ["46_186", "47_186", "48_186"])
        for key in ("46_186", "47_186", "48_186"):
            self.assertEqual(len(self.cell(key)[0]["geometry"]["coordinates"]), 2)

    def test_scarta_cio_che_non_serve(self):
        self.build([run("fondo", uses=("nordic",)), run("chiusa", status="abandoned"),
                    run("pelli", uses=("skitour", "downhill"), grooming=None),
                    run("alpinismo", grooming="backcountry", areas=()),
                    run("collegamento", uses=("connection",)), run("area", kind="Polygon")],
                   [lift("vecchio", status="disused"), lift("metro", kind="funicular", areas=()), lift("ok")])
        self.assertEqual([f["properties"]["id"] for f in self.cell("47_186")], ["collegamento", "area", "ok"])

    def test_comprensori_con_riquadro_e_numeri(self):
        self.build([run()], [lift()], [area(), area("a2", "Vuoto"), area("a3", None), area("a4", "Fondo", activities=("nordic",))])
        areas = self.read(self.index()["areas"])
        self.assertEqual([a["id"] for a in areas], ["a1"])
        self.assertEqual(areas[0]["name"], "Alta Badia")
        self.assertEqual(areas[0]["country"], "IT")
        self.assertEqual(areas[0]["place"], "Corvara")
        self.assertEqual(areas[0]["bbox"], [11.9, 46.55, 11.92, 46.56])
        self.assertEqual(areas[0]["cells"], ["47_186"])
        self.assertEqual((areas[0]["low"], areas[0]["high"]), (1500, 2000))
        self.assertEqual((areas[0]["runs"], areas[0]["lifts"]), (1, 1))
        self.assertAlmostEqual(areas[0]["km"], 0.8, places=1)

    def test_i_giri_non_coprono_il_nome_della_pista(self):
        self.assertEqual(own_name("Sellaronda Verde, Sellaronda grün, Grande Guerra in senso orario, Boè"), "Boè")
        self.assertEqual(own_name("Sellaronda Arancione, Sellaronda orange"), "Sellaronda Arancione")
        self.assertEqual(own_name("Plan, Plans"), "Plan, Plans")
        self.assertIsNone(own_name(None))

    def test_nomi_da_cercare(self):
        self.build([run(), run("r2", name=None), run("r3")], [lift()])
        names = self.read(self.index()["names"])
        # Due piste omonime nella stessa zona sono una voce sola.
        self.assertEqual(names, [["Boè", "run", 11.9, 46.55, 0, "easy"], ["Boè", "lift", 11.9, 46.55, 0, "gondola"]])

    def test_file_interrotto(self):
        runs = self.source("runs", [run()], complete=False)
        with self.assertRaises(BadSource):
            build(runs, self.source("lifts", []), self.source("areas", []), self.out, "2026-12-25")
        self.assertFalse((self.out / "index.json").exists())

    def test_se_sparisce_troppo_resta_la_versione_di_prima(self):
        self.build([run(str(i)) for i in range(20)], [lift()])
        with self.assertRaises(BadSource):
            self.build([run("0")], [lift()])
        self.assertEqual(self.index()["counts"]["runs"], 20)

    def test_stessi_dati_stessi_nomi_di_file(self):
        self.build([run()], [lift()])
        before = self.index()
        self.build([run()], [lift()])
        self.assertEqual(self.index(), before)

    def huts(self, *elements, **extra):
        path = self.folder / "huts.json"
        path.write_text(json.dumps({"elements": list(elements), **extra}))
        return path

    def test_rifugi_vicini_alle_piste(self):
        near = {"type": "node", "id": 1, "lat": 46.552, "lon": 11.905, "tags": {"name": "Rifugio Boè", "ele": "1950 m"}}
        far = {"type": "node", "id": 2, "lat": 46.60, "lon": 11.905, "tags": {"name": "Lontano"}}
        way = {"type": "way", "id": 3, "center": {"lat": 46.5501, "lon": 11.9001}, "tags": {"name": "Baita", "ele": "boh"}}
        ski = {"type": "node", "id": 4, "lat": 46.7, "lon": 13, "tags": {"name": "Altrove"}}
        counts = self.build([run()], [lift()], huts=self.huts(near, far, way, ski))
        self.assertEqual(counts["huts"], 2)
        rifugio, baita = self.cell("47_186")[2:]
        self.assertEqual(rifugio["geometry"], {"type": "Point", "coordinates": [11.905, 46.552]})
        self.assertEqual(rifugio["properties"], {"id": "node/1", "kind": "hut", "name": "Rifugio Boè", "top": 1950,
                                                 "areas": ["a1"]})
        self.assertNotIn("top", baita["properties"])
        self.assertIn(["Rifugio Boè", "hut", 11.905, 46.552, 0, None], self.read(self.index()["names"]))
        # Non sono impianti: i numeri del comprensorio non cambiano.
        self.assertEqual(self.read(self.index()["areas"])[0]["lifts"], 1)

    def test_risposta_dei_rifugi_incompleta(self):
        with self.assertRaises(BadSource):
            self.build([run()], [lift()], huts=self.huts(remark="runtime error: Query timed out"))

    def test_il_nome_viene_dal_contenuto_e_non_dalla_compressione(self):
        self.build([run()], [lift()])
        name = self.index()["areas"]
        text = gzip.decompress((self.out / name).read_bytes())
        self.assertEqual(name, f"areas.{hashlib.sha256(text).hexdigest()[:10]}.json.gz")

    def test_pacchetto_per_l_app(self):
        self.build([run()], [lift()])
        (self.out / "c" / "47_186.vecchio.json.gz").write_bytes(b"non serve")
        target = self.folder / "app"
        pack(self.out, target)
        table = json.loads((target / "mappa.json").read_text())
        data = (target / "mappa.bin").read_bytes()
        self.assertEqual(table["size"], len(data))
        self.assertEqual(table["version"], hashlib.sha256(data).hexdigest()[:16])
        index = self.index()
        self.assertEqual(set(table["files"]), {"index.json", index["areas"], index["names"], *index["cells"].values()})
        for name, (start, length) in table["files"].items():
            self.assertEqual(data[start:start + length], (self.out / name).read_bytes())


if __name__ == "__main__":
    unittest.main()
