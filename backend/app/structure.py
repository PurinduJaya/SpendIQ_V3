"""Organisation structure: the root and the operating entities beneath it, and the rules for adding or changing them."""
import re
from sqlalchemy import func, select
from .audit import audit
from .entitlements import within
from .errors import OpError
from .models import OrgUnit

ROOT = "OOREDOO"
ENTITIES = [("GRP", "Ooredoo Group"), ("QAT", "Ooredoo Qatar"), ("TUN", "Ooredoo Tunisia"), ("PSE", "Ooredoo Palestine"), ("DZA", "Ooredoo Algeria"), ("MDV", "Ooredoo Maldives"),
            ("KWT", "Ooredoo Kuwait"), ("OMN", "Ooredoo Oman"), ("ASC", "AsiaCell"), ("SYN", "Syntys"), ("OFN", "OFN"), ("FIN", "Ooredoo FinTech")]


def seed_org(db, name="Ooredoo", entities=None):
    """Root of the organisation structure. Customers define their own entities; only the default deployment is pre-filled."""
    if db.scalar(select(OrgUnit)):
        return
    db.add(OrgUnit(code=ROOT, name=name, level="group", parent_code=None))
    for c, n in (ENTITIES if entities is None else entities):
        db.add(OrgUnit(code=c, name=n, level="opco", parent_code=ROOT))
    db.commit()


def valid_opcos(db):
    return {o.code for o in db.scalars(select(OrgUnit).where(OrgUnit.level == "opco", OrgUnit.active == True))}  # noqa: E712


def list_entities(db):
    return [{"code": o.code, "name": o.name, "level": o.level, "parent": o.parent_code, "active": o.active} for o in db.scalars(select(OrgUnit).order_by(OrgUnit.level, OrgUnit.name))]


def create_entity(db, actor, code, name, plan):
    if not within(plan, "entities", db.scalar(select(func.count(OrgUnit.id)).where(OrgUnit.level == "opco"))):
        raise OpError(402, "This plan's limit on entities has been reached; change the plan first")
    code, name = code.strip().upper(), name.strip()
    if not re.fullmatch(r"[A-Z0-9]{2,10}", code):
        raise OpError(422, "Code must be 2-10 letters or digits")
    if not name:
        raise OpError(422, "Give the entity a name")
    if db.scalar(select(OrgUnit).where(OrgUnit.code == code)):
        raise OpError(409, "Code exists")
    db.add(OrgUnit(code=code, name=name, level="opco", parent_code=ROOT))
    audit(db, actor, "add_entity", "org_unit", code, after={"code": code, "name": name})
    db.commit()
    return code


def change_entity(db, actor, code, name=None, active=None):
    o = db.scalar(select(OrgUnit).where(OrgUnit.code == code.strip().upper()))
    if not o or o.code == ROOT:
        raise OpError(404, "No such entity")
    if name:
        o.name = name.strip()
    if active is not None:  # entities are deactivated, never deleted, so history stays intact
        o.active = active
    audit(db, actor, "edit_entity", "org_unit", o.code, after={k: v for k, v in (("name", name), ("active", active)) if v is not None})
    db.commit()
    return {"code": o.code, "name": o.name, "active": o.active}
