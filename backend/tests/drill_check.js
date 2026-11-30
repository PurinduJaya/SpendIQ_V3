// usage: node tests/drill_check.js <page.html> [payload.json]  -- clicks every chart element on every view and walks the drill-down explorer
const fs = require("fs"), vm = require("vm");
const html = fs.readFileSync(process.argv[2], "utf8"), P = process.argv[3] ? JSON.parse(fs.readFileSync(process.argv[3])) : null;
const els = {}, mk = () => ({ style: {}, innerHTML: "", textContent: "" });
global.document = { getElementById: id => (els[id] ??= mk()), createElement: mk, body: { classList: { remove() {}, add() {} } } }; global.window = global;
if (P) global.fetch = async u => ({ ok: true, json: async () => (String(u).includes("opportunities") ? P.opp : String(u).includes("/risk") ? P.risk : String(u).includes("/api/review/items") ? P.rv_items : String(u).includes("/api/notifications") ? P.notifs : P) });
vm.runInThisContext(html.match(/<script>([\s\S]*)<\/script>/)[1]);
const ev = c => vm.runInThisContext(c), bad = [];
(async () => {
  if (P) await ev("boot()");
  let clicks = 0, deep = 0;
  for (const u of P ? [null] : [0, 1, 2, 3]) {
    if (u !== null) ev(`setU(${u})`);
    for (let v = 0; v < 18; v++) {
      try { ev(`go(${v})`); } catch (e) { bad.push(`view ${v}: ${e.message}`); continue; }
      const n = ev("CHR.length");
      for (let h = 0; h < n; h++) for (let i = 0; i < ev(`CHR[${h}].rows.length`); i++) {
        try {
          document.getElementById("mb").innerHTML = ""; ev(`cd(${h},${i})`);
          if (document.getElementById("mb").innerHTML) { clicks++; if (!document.getElementById("mb").innerHTML.includes("Break down by")) bad.push(`view ${v} chart ${h}/${i}: no explorer`);
            if (ev("EX.g.length") > 0) { ev("exgo(0)"); ev("exdim('Supplier')"); deep++; if (!document.getElementById("mb").innerHTML.includes("›")) bad.push(`view ${v}: no breadcrumb`); ev("exback(0)"); }
            if (/NaN|undefined/.test(document.getElementById("mb").innerHTML)) bad.push(`view ${v} chart ${h}/${i}: bad text`); }
        } catch (e) { bad.push(`view ${v} chart ${h}/${i}: ${e.message}`); }
      }
    }
  }
  console.log(`${process.argv[2].split("/").pop()}: ${clicks} chart clicks opened the explorer, ${deep} walked 2+ levels deep.`, bad.length ? "PROBLEMS:\n" + bad.slice(0, 8).join("\n") : "No errors.");
})();
