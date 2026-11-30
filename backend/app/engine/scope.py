def scope(rows, allowed, field="opco"):
    """OpCo-level access: allowed=None means unrestricted (Group)."""
    return rows if allowed is None else [r for r in rows if r[field] in allowed]


def mask_groups(groups, allowed):
    """Harmonization is shared across OpCos, but other OpCos' spend, lines and suppliers are hidden."""
    if allowed is None:
        return groups
    hide = {"lines": None, "line_count": None, "spend": None, "suppliers": None, "masked": True}
    return [{**g, "members": [m if m["opco"] in allowed else {**m, **hide} for m in g["members"]]} for g in groups]


def mask_price(rows, allowed):
    """Price variation is shared; other OpCos' suppliers and quantities are hidden."""
    if allowed is None:
        return rows
    return [{**r, "observations_detail": [o if o["opco"] in allowed else {**o, "supplier": None, "qty": None} for o in r["observations_detail"]]} for r in rows]
