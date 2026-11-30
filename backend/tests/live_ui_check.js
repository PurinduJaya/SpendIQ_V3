// usage: node tests/live_ui_check.js payload.json   -- loads frontend/app.html in live mode against a payload and renders every view
const fs = require("fs"), vm = require("vm");
const P = JSON.parse(fs.readFileSync(process.argv[2]));
const html = fs.readFileSync(__dirname + "/../../frontend/app.html", "utf8");
const els = {}, mk = () => ({ style: {}, innerHTML: "", textContent: "" });
global.document = { getElementById: id => (els[id] ??= mk()), createElement: mk, body: { classList: { remove() {}, add() {} } } };
global.window = global;
global.fetch = async (u) => ({ ok: true, json: async () => (String(u).includes('opportunities') ? P.opp : String(u).includes('/risk') ? P.risk : String(u).includes('/api/review/items') ? P.rv_items : String(u).includes('/api/notifications') ? P.notifs : P) });
vm.runInThisContext(html.match(/<script>([\s\S]*)<\/script>/)[1], { filename: "app.html" });
(async () => {
  await vm.runInThisContext("boot()");
  const errs = [], run = () => { for (let i = 0; i < 18; i++) { try { vm.runInThisContext(`go(${i})`); if (/NaN%|undefined/.test(els.main.innerHTML)) errs.push("bad text in view " + i); } catch (e) { errs.push(`view ${i}: ${e.message}`); } } };
  run();
  console.log("LIVE:", vm.runInThisContext("LIVE"), "| user:", vm.runInThisContext("U.n"), "| PO lines:", vm.runInThisContext("PO.length"), "| invoices:", vm.runInThisContext("INV.length"), "| groups:", vm.runInThisContext("HZ.length"));
  vm.runInThisContext('go(3)'); console.log("harmonization view rendered:", els.main.innerHTML.includes("H-0001"));
  console.log("opportunities:", vm.runInThisContext("OPP.length"));
  console.log(errs.length ? errs.join("\n") : "all views render without errors");
})();
