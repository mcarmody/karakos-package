// Invented household for every frame. Writes data.js (map layout included). node data.mjs
import fs from "node:fs";
import { radius } from "./vendor/mapEngine.js";
const P = "Person", J = "Project", C = "Concept", L = "Location", O = "Organization", D = "Device", V = "Service", G = "Plant", A = "Agent";
const ents = [
  ["Maya Okafor", P, 214], ["Tomas Reyes", P, 131], ["Iris", P, 88], ["Nana Bea", P, 41], ["Dr. Lindqvist", P, 12], ["Priya", P, 27], ["Uncle Femi", P, 19], ["Coach Dana", P, 9], ["Hearth", A, 46], ["Sprout", A, 22], ["Mr. Alder", P, 7], ["Jonah", P, 14],
  ["Kitchen remodel", J, 96], ["Spring garden", J, 72], ["Iris's science fair", J, 33], ["Trip to Lisbon", J, 58], ["Bakery website", J, 64], ["Weekly dinners", C, 83], ["House budget", C, 47], ["Piano lessons", C, 21], ["Book club", C, 16], ["Marathon training", J, 38], ["Bread baking", C, 44], ["Photo archive", J, 29], ["Allergies", C, 11], ["Birthdays", C, 24],
  ["Dishwasher", D, 13], ["Heat pump", D, 26], ["Tomatoes", G, 31], ["Basil", G, 14], ["Lemon tree", G, 23], ["Roses", G, 9], ["Greenhouse", D, 18], ["Family calendar", V, 52], ["Car", D, 28], ["Router", D, 8], ["Porch light", D, 6], ["Camera", D, 11], ["Compost", G, 7], ["Raised beds", G, 17], ["Bike", D, 12], ["Sourdough starter", G, 15],
  ["Port Ellery", L, 37], ["Ellery Primary", O, 34], ["Low Tide Bakery", O, 49], ["Harbor Clinic", O, 15], ["Fern Street", L, 25], ["Lisbon", L, 20], ["Tidewater Pool", L, 10], ["Garden center", O, 13], ["Library", O, 18], ["Farmers market", L, 16], ["Cabin", L, 22], ["Airport", L, 5], ["Hardware store", O, 9],
].map(([name, type, facts], i) => ({ id: i + 1, name, type, facts }));
const id = (n) => ents.find((e) => e.name === n).id;
const links = `Maya Okafor>Tomas Reyes,Maya Okafor>Iris,Tomas Reyes>Iris,Maya Okafor>Nana Bea,Iris>Nana Bea,Maya Okafor>Uncle Femi,Maya Okafor>Priya,Priya>Book club,Maya Okafor>Low Tide Bakery,Low Tide Bakery>Bakery website,Maya Okafor>Bakery website,Low Tide Bakery>Bread baking,Bread baking>Sourdough starter,Iris>Ellery Primary,Iris>Iris's science fair,Iris's science fair>Mr. Alder,Mr. Alder>Ellery Primary,Iris>Piano lessons,Piano lessons>Jonah,Tomas Reyes>Marathon training,Marathon training>Coach Dana,Tomas Reyes>Bike,Maya Okafor>Weekly dinners,Weekly dinners>Allergies,Iris>Allergies,Allergies>Dr. Lindqvist,Dr. Lindqvist>Harbor Clinic,Weekly dinners>Farmers market,Maya Okafor>Spring garden,Spring garden>Tomatoes,Spring garden>Basil,Spring garden>Lemon tree,Spring garden>Roses,Spring garden>Raised beds,Raised beds>Compost,Spring garden>Greenhouse,Spring garden>Garden center,Sprout>Spring garden,Hearth>Family calendar,Hearth>Weekly dinners,Tomas Reyes>Kitchen remodel,Kitchen remodel>Dishwasher,Kitchen remodel>House budget,Kitchen remodel>Hardware store,Kitchen remodel>Fern Street,Fern Street>Port Ellery,Fern Street>Heat pump,Fern Street>Router,Fern Street>Porch light,Trip to Lisbon>Lisbon,Trip to Lisbon>Airport,Maya Okafor>Trip to Lisbon,Tomas Reyes>Trip to Lisbon,Trip to Lisbon>House budget,Photo archive>Camera,Photo archive>Nana Bea,Tomas Reyes>Photo archive,Tomas Reyes>Car,Cabin>Uncle Femi,Birthdays>Nana Bea,Birthdays>Iris,Family calendar>Birthdays,Tidewater Pool>Iris,Library>Book club,Port Ellery>Library,Port Ellery>Farmers market,Maya Okafor>Family calendar,Hearth>Maya Okafor`.split(",").map((s) => s.split(">").map(id));
let seed = 7; const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
function layout(es, ln) {
  const n = es.map((e, i) => ({ ...e, r: radius(e.facts), x: Math.cos(i * 2.4) * 14 * Math.sqrt(i + 1) + rnd(), y: Math.sin(i * 2.4) * 14 * Math.sqrt(i + 1) }));
  const by = new Map(n.map((e) => [e.id, e]));
  for (let t = 0; t < 900; t++) {
    const c = 1 - t / 900;
    for (const [a, b] of ln) { const s = by.get(a), q = by.get(b), dx = q.x - s.x, dy = q.y - s.y, d = Math.hypot(dx, dy) || 1, w = (d - s.r - q.r - 13) * 0.05 * c; s.x += dx / d * w; s.y += dy / d * w; q.x -= dx / d * w; q.y -= dy / d * w; }
    for (let i = 0; i < n.length; i++) for (let j = i + 1; j < n.length; j++) { const s = n[i], q = n[j], dx = q.x - s.x, dy = q.y - s.y, d = Math.hypot(dx, dy) || 1, min = s.r + q.r + 11; let f = 60 / (d * d) * c * 6; if (d < min) f += (min - d) * 0.45; s.x -= dx / d * f; s.y -= dy / d * f; q.x += dx / d * f; q.y += dy / d * f; }
    for (const e of n) { e.x *= 1 - 0.004 * c; e.y *= 1 - 0.012 * c; }
  }
  return n.map((e) => [e.id, e.type, e.name, e.facts, +e.x.toFixed(1), +e.y.toFixed(1)]);
}
const newEnts = [["Maya", P, 5], ["Hearth", A, 2], ["Port Ellery", L, 1], ["Tomas", P, 1], ["Iris", P, 2], ["Low Tide Bakery", O, 2]].map(([name, type, facts], i) => ({ id: i + 1, name, type, facts }));
const out = { full: { nodes: layout(ents, links), edges: links, shared: [] }, fresh: { nodes: layout(newEnts, [[1, 2], [1, 3], [1, 4], [1, 5], [4, 5], [1, 6]]), edges: [[1, 2], [1, 3], [1, 4], [1, 5], [4, 5], [1, 6]], shared: [] } };
fs.writeFileSync(new URL("data.js", import.meta.url), `export default ${JSON.stringify(out)};\n`);
console.log("entities", ents.length, "facts", ents.reduce((s, e) => s + e.facts, 0), "links", links.length, "fresh facts", newEnts.reduce((s, e) => s + e.facts, 0));
