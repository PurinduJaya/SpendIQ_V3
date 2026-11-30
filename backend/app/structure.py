"""Organisation structure: the organisation itself (its own code and name) and the operating entities beneath it, and the rules for setting up and changing them.
Every organisation has exactly one top row (level "group") that carries the code and name the platform owner gave it. Nothing here is specific to any customer."""
from sqlalchemy import func, select
from .audit import audit
from .entitlements import within
from .errors import OpError
from .models import OrgUnit
from .structure_rules import CODE, check_code, check_entities, suggest_code  # noqa: F401  (the rules live in structure_rules.py; re-exported here)

# Only the built-in Ooredoo demonstration deployment (single-organisation mode) is pre-filled with these.
ENTITIES = [("GRP", "Ooredoo Group"), ("QAT", "Ooredoo Qatar"), ("TUN", "Ooredoo Tunisia"), ("PSE", "Ooredoo Palestine"), ("DZA", "Ooredoo Algeria"), ("MDV", "Ooredoo Maldives"),
            ("KWT", "Ooredoo Kuwait"), ("OMN", "Ooredoo Oman"), ("ASC", "AsiaCell"), ("SYN", "Syntys"), ("OFN", "OFN"), ("FIN", "Ooredoo FinTech")]


# ---------------------------------------------------------------- the database side
def root_row(db):
    return db.scalar(select(OrgUnit).where(OrgUnit.level == "group"))


def seed_org(db, name, entities=None, code=None):
    """The organisation's top row (its own code and name) and, optionally, its starting entities. Does nothing if the structure already exists."""
    if db.scalar(select(OrgUnit)):
        return
    ents = [(c, n) for c, n in (entities or [])]
    top = check_code(code, "The organisation code") if code else suggest_code(name, taken=[c for c, _ in ents])
    if top in {c for c, _ in ents}:
        raise OpError(409, f"The organisation code {top} is also used by an entity")
    db.add(OrgUnit(code=top, name=name.strip(), level="group", parent_code=None))
    for c, n in ents:
        db.add(OrgUnit(code=c, name=n, level="opco", parent_code=top))
    db.commit()


def valid_opcos(db):
    return {o.code for o in db.scalars(select(OrgUnit).where(OrgUnit.level == "opco", OrgUnit.active == True))}  # noqa: E712


def list_entities(db):
    return [{"code": o.code, "name": o.name, "level": o.level, "parent": o.parent_code, "active": o.active} for o in db.scalars(select(OrgUnit).order_by(OrgUnit.level, OrgUnit.name))]


def create_entities(db, actor, items, plan):
    """Adds several entities at once, or none at all."""
    top = root_row(db)
    ents = check_entities(items, taken=[o.code for o in db.scalars(select(OrgUnit))])
    if not ents:
        raise OpError(422, "Give at least one entity (code and name)")
    have = db.scalar(select(func.count(OrgUnit.id)).where(OrgUnit.level == "opco")) or 0
    if not within(plan, "entities", have + len(ents) - 1):  # within() asks "is one more allowed?", so ask about the last one being added
        raise OpError(402, "This plan's limit on entities has been reached; change the plan first")
    for c, n in ents:
        db.add(OrgUnit(code=c, name=n, level="opco", parent_code=top.code if top else None))
        audit(db, actor, "add_entity", "org_unit", c, after={"code": c, "name": n})
    db.commit()
    return [c for c, _ in ents]


def create_entity(db, actor, code, name, plan):
    return create_entities(db, actor, [{"code": code, "name": name}], plan)[0]


def change_entity(db, actor, code, name=None, active=None):
    o = db.scalar(select(OrgUnit).where(OrgUnit.code == code.strip().upper()))
    if not o or o.level == "group":
        raise OpError(404, "No such entity")
    if name:
        o.name = name.strip()
    if active is not None:  # entities are deactivated, never deleted, so history stays intact
        o.active = active
    audit(db, actor, "edit_entity", "org_unit", o.code, after={k: v for k, v in (("name", name), ("active", active)) if v is not None})
    db.commit()
    return {"code": o.code, "name": o.name, "active": o.active}


def change_organisation(db, actor, code=None, name=None):
    """Changes the organisation's own code and/or name (its top row). Entity codes never change, because loaded data refers to them."""
    top = root_row(db)
    if not top:
        raise OpError(404, "This organisation has no structure yet")
    before = {"code": top.code, "name": top.name}
    if name is not None:
        if not name.strip():
            raise OpError(422, "Give the organisation a name")
        top.name = name.strip()
    if code is not None and code.strip():
        new = check_code(code, "The organisation code")
        if new != top.code:
            if db.scalar(select(OrgUnit).where(OrgUnit.code == new)):
                raise OpError(409, f"Code {new} is already used by an entity of this organisation")
            for o in list(db.scalars(select(OrgUnit).where(OrgUnit.parent_code == top.code))):
                o.parent_code = new
            top.code = new
    audit(db, actor, "edit_organisation", "org_unit", top.code, after={"before": before, "after": {"code": top.code, "name": top.name}})
    db.commit()
    return {"code": top.code, "name": top.name}
