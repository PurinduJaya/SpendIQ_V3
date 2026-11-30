"""DEMONSTRATION DATA — NOT REAL OOREDOO DATA. Fixed-schema CSVs for testing monthly loads."""
import csv
import io
import random
from .engine.schemas import SCHEMAS

OPCOS = [("GRP", "Ooredoo Group", "", "QAR"), ("QAT", "Ooredoo Qatar", "", "QAR"), ("TUN", "Ooredoo Tunisia", "", "TND"), ("PSE", "Ooredoo Palestine", "", "ILS"),
         ("DZA", "Ooredoo Algeria", "", "DZD"), ("MDV", "Ooredoo Maldives", "", "MVR"), ("KWT", "Ooredoo Kuwait", "", "KWD"), ("OMN", "Ooredoo Oman", "", "OMR"),
         ("ASC", "AsiaCell", "", "IQD"), ("SYN", "Syntys", "", "QAR"), ("OFN", "OFN", "", "QAR"), ("FIN", "Ooredoo FinTech", "", "QAR")]
IDX = {o[0]: i for i, o in enumerate(OPCOS)}
L4 = [("NET.SW.01", "Network", "Campus switches", "Addressable"), ("NET.RT.01", "Network", "Routers", "Addressable"), ("IT.HW.01", "IT", "Laptops", "Addressable"),
      ("FAC.MN.01", "Facilities", "Maintenance", "Addressable"), ("UTL.PW.01", "Utilities", "Power", "Non-addressable")]


# Some entities keep their records in French or Arabic, as real ones do (the English columns are produced by SpendIQ on load)
LANG = {"TUN": "fr", "DZA": "fr", "KWT": "ar", "OMN": "ar", "PSE": "ar", "ASC": "ar"}
LOC = {"fr": [("Commutateur réseau", "Réseau"), ("Routeur", "Réseau"), ("Ordinateur portable", "Informatique"), ("Maintenance préventive", "Maintenance"), ("Groupe électrogène", "Énergie")],
       "ar": [("مفتاح شبكة", "شبكات"), ("راوتر", "شبكات"), ("حاسوب محمول", "تقنية المعلومات"), ("صيانة دورية", "صيانة"), ("مولد كهرباء", "طاقة")]}
SUP = {"fr": ["Société Tunisienne de Télécommunications", "Établissements Maintenance Industrielle", "Sté Algérienne des Réseaux", "Groupe Électrogène Service",
              "Société Nationale de Transport", "Entreprise Générale de Construction", "Sté Informatique et Technologies", "Ets Fournitures de Bureau"],
       "ar": ["شركة الاتصالات القطرية", "مؤسسة الصيانة الصناعية", "شركة الشبكات والتقنية", "مجموعة المعدات التجارية", "شركة الكهرباء والطاقة", "مؤسسة التدريب والاستشارات",
              "شركة التأمين الكويتية", "شركة النقل والتوصيل"]}


def _name(opco, it):
    l = LANG.get(opco)
    return f"{LOC[l][it % 5][0]} {it}" if l else f"{L4[it % 5][2]} {it}"


RATE = {"QAR": 1, "KWD": 11.9, "OMR": 9.46, "IQD": .00278, "TND": 1.17, "DZD": .027, "MVR": .236, "ILS": 1.0}  # illustrative DEMO rates to QAR


LED = {"NET.SW.01": "Group Led", "NET.RT.01": "Group Led", "IT.HW.01": "Group Led", "FAC.MN.01": "OpCo Led", "UTL.PW.01": "OpCo Led"}


def row(name, **kw):
    return {**{c: "" for c in SCHEMAS[name].cols}, **kw}


def to_csv(name, rows):
    b = io.StringIO()
    w = csv.DictWriter(b, fieldnames=SCHEMAS[name].cols)
    w.writeheader()
    w.writerows(rows)
    return b.getvalue().encode()


def masters():
    """Each OpCo has its own supplier, site and material master (a separate ERP instance); only taxonomy, manufacturer reference and FX are shared."""
    return {k: to_csv(k, v) for k, v in {
        "opco": [row("opco", opco_code=c, opco_name=n, country=n, region=r, local_currency=cur) for c, n, r, cur in OPCOS],
        "taxonomy": [row("taxonomy", l1_code=l1[:3].upper(), l1_description=l1, l4_code=c, l4_description=d, addressability=a, led_category=LED[c]) for c, l1, d, a in L4],
        "supplier": [row("supplier", opco_code=o[0], supplier_id=f"S{i:02d}", supplier_name=SUP[LANG[o[0]]][i - 1] if o[0] in LANG else f"DEMO Supplier {i}", supplier_country=["Qatar", "UAE", "India", "China", "Germany", "USA", "UK", "Saudi Arabia"][i % 8]) for o in OPCOS for i in range(1, 9)],
        "site": [row("site", opco_code=o[0], supplier_site_id=f"S{i:02d}-1", supplier_id=f"S{i:02d}") for o in OPCOS for i in range(1, 9)],
        "material": [row("material", opco_code=o[0], material_id=f"M{i:03d}", material_description=_name(o[0], i), material_group=LOC[LANG[o[0]]][i % 5][1] if o[0] in LANG else L4[i % 5][1],
                         manufacturer_name=f"DEMO Mfr {i % 3}" if i % 4 else "", manufacturer_part_number=f"DM-{i:03d}") for o in OPCOS for i in range(1, 13)],  # every 4th item has no manufacturer: to be proposed
        "contract": [row("contract", opco_code=o[0], contract_number=f"GC-{o[0]}-{c}", supplier_id="S01", start_date="2026-01-01", end_date="2027-12-31", l4_code=c, status="Active")
                     for o in OPCOS for c in LED if LED[c] == "Group Led"],
        "contract_item": [row("contract_item", opco_code=o[0], contract_number=f"GC-{o[0]}-{L4[i % 5][0]}", contract_line_no=i, material_id=f"M{i:03d}", item_description=_name(o[0], i),
                              unit_price=round(100 * (1 + i / 10) / RATE[o[3]] * m, 2), currency=o[3], uom="EA", valid_from="2026-01-01", valid_to="2027-12-31")
                          for o in OPCOS for i in range(1, 13) if LED[L4[i % 5][0]] == "Group Led" for m in ((1, 1.08) if False else (1,))] +
                         [row("contract_item", opco_code=o[0], contract_number=f"GC2-{o[0]}-{L4[7 % 5][0]}", contract_line_no=7, material_id="M007", item_description=f"{L4[7 % 5][2]} 7",
                              unit_price=round(100 * 1.7 / RATE[o[3]] * 1.08, 2), currency=o[3], uom="EA", valid_from="2026-01-01", valid_to="2027-12-31") for o in OPCOS],
        "manufacturer": [row("manufacturer", manufacturer_name=f"DEMO Mfr {k}", aliases=f"DEMO{k}", source="DEMONSTRATION reference") for k in range(3)],
        "fx": [row("fx", currency=c, rate_to_base=r, effective_date="2026-01-01", rate_source="DEMO illustrative", base_currency="QAR") for c, r in RATE.items()]}.items()}


def _desc(opco, it):
    name, mf, pn = _name(opco, it), f"DEMO Mfr {it % 3}", f"DM-{it:03d}"
    return [f"{mf} {name} {pn}", f"{name} - {mf}", f"{name} {mf}".lower(), f"{mf} {pn}"][IDX[opco] % 4]


def load_demo(repo, actor="demo-seed", periods=("2026-01", "2026-02", "2026-03")):
    """Loads clearly-flagged DEMONSTRATION DATA through the normal load path."""
    from .engine.ingest import ingest
    for k, v in masters().items():
        repo.save_upload(ingest(k, v, f"DEMO_{k}.csv"), v, actor, periods[0], True)
    for p in periods:
        po, inv = month(p)
        for name, rows in (("po", po), ("invoice", inv)):
            d = to_csv(name, rows)
            repo.save_upload(ingest(name, d, f"DEMO_{name}_{p}.csv"), d, actor, p, True)


def month(period, n=200, seed=1):
    rnd = random.Random(f"{seed}-{period}")
    pos, invs = [], []
    for i in range(1, n + 1):
        o, it, qty, day = rnd.choice(OPCOS), rnd.randint(1, 12), rnd.randint(1, 40), rnd.randint(1, 20)
        s, price, no = f"S{it % 8 + 1:02d}", round(100 * (1 + it / 10) * rnd.uniform(.9, 1.1) / RATE[o[3]], 2), f"PO{period.replace('-', '')}{i:04d}"
        ct = f"CT-{it}" if rnd.random() < .6 else ""
        l4c = L4[it % 5][0]
        if LED[l4c] == "Group Led":  # group price book: most lines follow it, some deviate, some have no or an unknown contract
            cp, r2 = round(100 * (1 + it / 10) / RATE[o[3]], 2), rnd.random()
            if r2 < .6:
                ct, price = f"GC-{o[0]}-{l4c}", cp
            elif r2 < .8:
                ct, price = f"GC-{o[0]}-{l4c}", round(cp * 1.05, 2)
            elif r2 < .92:
                ct = ""
            else:
                ct = f"GC-{o[0]}-UNKNOWN"
        pos.append(row("po", po_number=no, po_line_no=1, po_created_date=f"{period}-{day:02d}", po_approval_date=f"{period}-{min(28, day + 2):02d}", opco_code=o[0], supplier_id=s, supplier_site_id=s + "-1",
                       material_id=f"M{it:03d}", line_description=_desc(o[0], it), quantity=qty, uom="EA", unit_price=price, currency=o[3], internal_l4=L4[it % 5][0] if rnd.random() > .1 else "",
                       contract_number=ct))
        if rnd.random() < .9:
            invs.append(row("invoice", invoice_number="INV" + no[2:], invoice_line_no=1, invoice_date=(idate := f"{period}-{max(1, min(28, day + rnd.randint(-3, 8))):02d}"), invoice_created_date=idate, posting_date=idate,
                            po_number=no, po_line_no=1, opco_code=o[0], supplier_id=s, supplier_site_id=s + "-1", material_id=f"M{it:03d}", line_description=_desc(o[0], it), quantity=qty,
                            unit_price=price, invoice_amount=round(qty * price, 2), currency=o[3], internal_l4=L4[it % 5][0], contract_number=ct))
    for j in range(n // 10):  # invoices with no PO, spread over OpCos and items
        o, it = OPCOS[j % len(OPCOS)], j % 12 + 1
        invs.append(row("invoice", invoice_number=f"INVX{period.replace('-', '')}{j:03d}", invoice_line_no=1, invoice_date=f"{period}-15", opco_code=o[0], supplier_id=f"S{it % 8 + 1:02d}",
                        supplier_site_id=f"S{it % 8 + 1:02d}-1", material_id=f"M{it:03d}", line_description=_desc(o[0], it), quantity=2, unit_price=round(100 / RATE[o[3]], 2),
                        invoice_amount=round(200 / RATE[o[3]], 2), currency=o[3], internal_l4=L4[it % 5][0]))
    return pos, invs
