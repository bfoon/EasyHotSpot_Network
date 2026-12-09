// Builds the offline world map for Traffic analytics (run on a developer machine, not on the box):
//   npm install world-atlas@2 topojson-client@3 d3-geo@3 i18n-iso-countries@7
//   node build_world.mjs <repo>
// Natural Earth shapes (public domain) via world-atlas, projected once with Equal Earth, so the box only ships
// SVG path strings: static/analytics/world.json (shapes) and apps/analytics/data/countries.json (names, centres).
import fs from "fs";
import path from "path";
import { createRequire } from "module";
import { feature } from "topojson-client";
import { geoEqualEarth, geoPath, geoCentroid } from "d3-geo";
const require = createRequire(import.meta.url);
const iso = require("i18n-iso-countries");
iso.registerLocale(require("i18n-iso-countries/langs/en.json"));
const repo = process.argv[2] || "../../../..";
const W = 960, H = 470;

const load = (res) => {
  const topo = JSON.parse(fs.readFileSync(require.resolve(`world-atlas/countries-${res}.json`)));
  return feature(topo, topo.objects.countries).features;
};
const a2 = (f) => {
  const id = String(f.id ?? "").padStart(3, "0");
  return iso.numericToAlpha2(id) || ({ "Kosovo": "XK", "N. Cyprus": "CY", "Somaliland": "SO" }[f.properties.name]) || null;
};
const small = load("110m").filter((f) => f.id !== "010");          // no Antarctica on a traffic map
const fine = load("50m");
const proj = geoEqualEarth().fitExtent([[8, 8], [W - 8, H - 8]], { type: "FeatureCollection", features: small });
const pathOf = geoPath(proj);
const round = (d) => d.replace(/(\d+\.\d)\d+/g, "$1");

const shapes = [];
for (const f of small) {
  const cc = a2(f);
  const d = pathOf(f);
  if (cc && d) shapes.push({ cc, d: round(d) });
}
const countries = {};
for (const f of [...fine, ...load("10m")]) {
  const cc = a2(f);
  if (!cc || countries[cc]) continue;
  const [lon, lat] = geoCentroid(f);
  const [x, y] = proj([lon, lat]);
  countries[cc] = [iso.getName(cc, "en", { select: "alias" }) || iso.getName(cc, "en") || f.properties.name,
                   +lat.toFixed(3), +lon.toFixed(3), +x.toFixed(1), +y.toFixed(1)];
}
for (const cc of Object.keys(iso.getAlpha2Codes())) {                // every code gets a name, even without a shape
  if (!countries[cc]) countries[cc] = [iso.getName(cc, "en", { select: "alias" }) || iso.getName(cc, "en"), null, null, null, null];
}
fs.mkdirSync(path.join(repo, "static/analytics"), { recursive: true });
fs.writeFileSync(path.join(repo, "static/analytics/world.json"),
  JSON.stringify({ w: W, h: H, k: proj.scale(), t: proj.translate(), source: "Natural Earth (public domain) via world-atlas", countries: shapes }));
fs.writeFileSync(path.join(repo, "apps/analytics/data/countries.json"),
  JSON.stringify({ projection: { name: "equal-earth", k: proj.scale(), t: proj.translate(), w: W, h: H }, countries }, null, 0));
console.log(`${shapes.length} shapes, ${Object.keys(countries).length} countries, k=${proj.scale()} t=${proj.translate()}`);
