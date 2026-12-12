// Builds src/story/mapData.ts. Run from a folder with d3-geo, topojson-client and us-atlas installed:
//   node build-map.mjs <path to web/src/story/mapData.ts>
import fs from "node:fs";
import { geoPath, geoAlbersUsa, geoConicEqualArea, geoDistance } from "d3-geo";
import { feature, mesh } from "topojson-client";

const out = process.argv[2];
const states = JSON.parse(fs.readFileSync("node_modules/us-atlas/states-albers-10m.json"));
const counties = JSON.parse(fs.readFileSync("node_modules/us-atlas/counties-10m.json"));

const SL = [-95.2097, 42.6411];
const CITIES = {
  "Des Moines": [-93.625, 41.5868],
  "Sioux City": [-96.4003, 42.4999],
  Omaha: [-95.9345, 41.2565],
  Chicago: [-87.6298, 41.8781],
  Minneapolis: [-93.265, 44.9778],
};
const miles = (a, b) => Math.round((geoDistance(a, b) * 3958.8) / 5) * 5;

// US panel: us-atlas albers files are pre-projected to 975 x 610.
const idPath = geoPath().digits(1);
const usStates = feature(states, states.objects.states);
const iowaUS = usStates.features.find((f) => f.id === "19");
const albers = geoAlbersUsa().scale(1300).translate([487.5, 305]);
const us = {
  w: 975, h: 610,
  nation: idPath(feature(states, states.objects.nation)),
  borders: idPath(mesh(states, states.objects.states, (a, b) => a !== b)),
  iowa: idPath(iowaUS),
  stormLake: albers(SL).map((v) => +v.toFixed(1)),
  chicago: albers(CITIES.Chicago).map((v) => +v.toFixed(1)),
};

// Iowa panel: counties, Buena Vista (19021) highlighted.
const all = feature(counties, counties.objects.counties);
const iaCounties = { type: "FeatureCollection", features: all.features.filter((f) => f.id.startsWith("19")) };
const iaState = feature(counties, counties.objects.states).features.find((f) => f.id === "19");
const W = 600, H = 390;
const proj = geoConicEqualArea().parallels([40.5, 43.5]).rotate([93.5, 0]).fitExtent([[10, 10], [W - 10, H - 10]], iaState);
const p = geoPath(proj).digits(1);
const pt = (c) => proj(c).map((v) => +v.toFixed(1));
const ia = {
  w: W, h: H,
  counties: p(mesh(counties, { type: "GeometryCollection", geometries: counties.objects.counties.geometries.filter((g) => g.id.startsWith("19")) }, (a, b) => a !== b)),
  outline: p(iaState),
  bv: p(iaCounties.features.find((f) => f.id === "19021")),
  stormLake: pt(SL),
  cities: ["Sioux City", "Des Moines"].map((n) => ({ name: n, at: pt(CITIES[n]) })),
};
const dist = Object.fromEntries(Object.entries(CITIES).map(([n, c]) => [n, miles(SL, c)]));

const ts = `// Generated from us-atlas (US Census cartographic boundaries). Do not edit by hand.
export const US_MAP = ${JSON.stringify(us)} as const;
export const IOWA_MAP = ${JSON.stringify(ia)} as const;
/** Straight-line miles from Storm Lake, rounded to 5. */
export const MILES_FROM_STORM_LAKE = ${JSON.stringify(dist)} as const;
`;
fs.writeFileSync(out, ts);
console.log("bytes", ts.length, dist);
