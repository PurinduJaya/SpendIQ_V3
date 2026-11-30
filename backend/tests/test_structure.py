"""The organisation structure (app/structure.py): each organisation's own code and name, its entities, and what the owner can change.
structure.py talks to the database through SQLAlchemy, which is not installed on every machine that runs these tests. So this file runs the REAL structure.py
against a tiny in-memory stand-in for the few database calls it makes; the stand-in is swapped in only while the module is loaded and removed again afterwards."""
import importlib
import sys
import types
import unittest
from app.errors import OpError


# ---- the stand-in: just enough of select / where / order_by / count / add / commit for structure.py
class Col:
    def __init__(self, n):
        self.n = n

    def __eq__(self, v):
        return ("eq", self.n, v)

    __hash__ = object.__hash__


class OrgUnit:
    id, code, name, level, parent_code, active = (Col(n) for n in ("id", "code", "name", "level", "parent_code", "active"))

    def __init__(self, code, name, level, parent_code=None, active=True):
        self.code, self.name, self.level, self.parent_code, self.active = code, name, level, parent_code, active


class Sel:
    def __init__(self, what):
        self.what, self.conds, self.order = what, [], []

    def where(self, *c):
        self.conds += c
        return self

    def order_by(self, *c):
        self.order = [x.n for x in c]
        return self


class Fake:
    def __init__(self):
        self.rows, self.audit_log, self.commits = [], [], 0

    def _hits(self, s):
        rows = [r for r in self.rows if all(getattr(r, c[1]) == c[2] for c in s.conds)]
        return sorted(rows, key=lambda r: tuple(getattr(r, k) for k in s.order)) if s.order else rows

    def scalar(self, s):
        hits = self._hits(s)
        return len(hits) if isinstance(s.what, tuple) else (hits[0] if hits else None)

    def scalars(self, s):
        return self._hits(s)

    def add(self, o):
        self.rows.append(o)

    def commit(self):
        self.commits += 1


def _load():
    stand_in = types.ModuleType("sqlalchemy")
    stand_in.select = Sel
    stand_in.func = types.SimpleNamespace(count=lambda col: ("count", col))
    models = types.ModuleType("app.models")
    models.OrgUnit = OrgUnit
    audit = types.ModuleType("app.audit")
    audit.audit = lambda db, actor, action, etype, eid=None, before=None, after=None: db.audit_log.append((actor, action, eid, after))
    names = ("sqlalchemy", "app.models", "app.audit", "app.structure")
    saved = {n: sys.modules.get(n) for n in names}
    try:
        sys.modules.update({"sqlalchemy": stand_in, "app.models": models, "app.audit": audit})
        sys.modules.pop("app.structure", None)
        return importlib.import_module("app.structure")
    finally:
        for n, m in saved.items():
            if m is None:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = m


S = _load()


def status(fn, *a, **k):
    try:
        fn(*a, **k)
    except OpError as e:
        return e.status
    return None


def org(code="ACME", name="Acme Telecom Ltd", ents=(("UK", "Acme UK"), ("DE", "Acme Germany"))):
    db = Fake()
    S.seed_org(db, name, list(ents), code=code)
    return db


def codes(db, level):
    return sorted(r.code for r in db.rows if r.level == level)


class TestSetUp(unittest.TestCase):
    def test_the_top_row_carries_the_organisations_own_code_and_name(self):
        db = org()
        (top,) = [r for r in db.rows if r.level == "group"]
        self.assertEqual((top.code, top.name, top.parent_code), ("ACME", "Acme Telecom Ltd", None))
        self.assertEqual(codes(db, "opco"), ["DE", "UK"])
        self.assertTrue(all(r.parent_code == "ACME" for r in db.rows if r.level == "opco"))
        self.assertFalse(any(r.code == "OOREDOO" for r in db.rows))

    def test_a_code_is_made_from_the_name_and_never_equals_an_entity(self):
        db = Fake()
        S.seed_org(db, "Acme Telecom Ltd", [("ATL", "Acme Telecom")])
        self.assertEqual(codes(db, "group"), ["ATL2"])

    def test_the_built_in_ooredoo_demonstration_keeps_its_old_code(self):
        db = Fake()
        S.seed_org(db, "Ooredoo", S.ENTITIES)
        self.assertEqual((codes(db, "group"), len(codes(db, "opco"))), (["OOREDOO"], 12))

    def test_seeding_twice_changes_nothing_and_clashes_are_refused(self):
        db = org()
        n = len(db.rows)
        S.seed_org(db, "Other", [("ZZ", "Zed")], code="ZZZ")
        self.assertEqual(len(db.rows), n)
        self.assertEqual(status(S.seed_org, Fake(), "Acme", [("UK", "Acme UK")], "uk"), 409)
        self.assertEqual(status(S.seed_org, Fake(), "Acme", [], "x"), 422)


class TestEntities(unittest.TestCase):
    def test_add_in_bulk_under_the_organisation_and_record_each(self):
        db = org(ents=())
        out = S.create_entities(db, "platform:owner", [{"code": "fr", "name": "France"}, {"code": "es", "name": "Spain"}], "enterprise")
        self.assertEqual(out, ["FR", "ES"])
        self.assertTrue(all(r.parent_code == "ACME" for r in db.rows if r.level == "opco"))
        self.assertEqual([a[:2] for a in db.audit_log], [("platform:owner", "add_entity")] * 2)

    def test_all_or_nothing(self):
        db = org()
        before, commits = len(db.rows), db.commits
        for bad in ([{"code": "FR", "name": "France"}, {"code": "uk", "name": "Again"}], [{"code": "FR", "name": "France"}, {"code": "acme", "name": "Same as the organisation"}],
                    [{"code": "FR", "name": ""}], [{"code": "FR", "name": "A"}, {"code": "fr", "name": "B"}], []):
            self.assertIn(status(S.create_entities, db, "o", bad, "enterprise"), (409, 422))
        self.assertEqual((len(db.rows), db.commits, db.audit_log), (before, commits, []))

    def test_plan_limits_count_the_whole_batch(self):
        db = org(ents=(("UK", "Acme UK"),))  # trial allows 3 entities
        self.assertEqual(status(S.create_entities, db, "o", [{"code": c, "name": c} for c in ("DE", "FR", "ES")], "trial"), 402)
        self.assertEqual(S.create_entities(db, "o", [{"code": "DE", "name": "G"}, {"code": "FR", "name": "F"}], "trial"), ["DE", "FR"])
        self.assertEqual(status(S.create_entity, db, "o", "ES", "Spain", "trial"), 402)
        self.assertEqual(S.create_entity(db, "o", "ES", "Spain", "enterprise"), "ES")

    def test_rename_deactivate_and_the_top_row_is_not_an_entity(self):
        db = org()
        self.assertEqual(S.change_entity(db, "o", "uk", name="Acme United Kingdom", active=False), {"code": "UK", "name": "Acme United Kingdom", "active": False})
        self.assertEqual(S.valid_opcos(db), {"DE"})  # a deactivated entity no longer counts
        self.assertEqual(status(S.change_entity, db, "o", "ACME", name="Hijack"), 404)
        self.assertEqual(status(S.change_entity, db, "o", "NOPE", name="x"), 404)

    def test_the_list_shows_the_organisation_first(self):
        l = S.list_entities(org())
        self.assertEqual([(x["level"], x["code"]) for x in l][0], ("group", "ACME"))
        self.assertEqual(sorted(x["code"] for x in l[1:]), ["DE", "UK"])


class TestEditingTheOrganisation(unittest.TestCase):
    def test_rename_and_recode_moves_the_entities_with_it(self):
        db = org()
        self.assertEqual(S.change_organisation(db, "o", code="acme2", name="Acme Group"), {"code": "ACME2", "name": "Acme Group"})
        self.assertTrue(all(r.parent_code == "ACME2" for r in db.rows if r.level == "opco"))
        self.assertEqual(codes(db, "opco"), ["DE", "UK"])  # entity codes never change: loaded data refers to them
        self.assertEqual(db.audit_log[-1][1], "edit_organisation")
        self.assertEqual(db.audit_log[-1][3]["before"], {"code": "ACME", "name": "Acme Telecom Ltd"})

    def test_name_only_and_same_code_are_fine(self):
        db = org()
        self.assertEqual(S.change_organisation(db, "o", name="New Name"), {"code": "ACME", "name": "New Name"})
        self.assertEqual(S.change_organisation(db, "o", code="acme"), {"code": "ACME", "name": "New Name"})

    def test_refusals_leave_everything_as_it_was(self):
        db = org()
        self.assertEqual(status(S.change_organisation, db, "o", code="uk"), 409)  # an entity has it
        self.assertEqual(status(S.change_organisation, db, "o", code="a"), 422)
        self.assertEqual(status(S.change_organisation, db, "o", code="no spaces"), 422)
        self.assertEqual(status(S.change_organisation, db, "o", name="  "), 422)
        self.assertEqual(status(S.change_organisation, Fake(), "o", code="ABC"), 404)
        self.assertEqual(S.list_entities(db)[0]["code"], "ACME")
        self.assertTrue(all(r.parent_code == "ACME" for r in db.rows if r.level == "opco"))

    def test_an_organisation_that_was_created_with_the_old_fixed_code_can_be_corrected(self):
        """Customers created before this change all have the top row 'OOREDOO'. The owner fixes each one with Edit organisation."""
        db = Fake()
        db.rows += [OrgUnit("OOREDOO", "Acme Telecom Ltd", "group"), OrgUnit("UK", "Acme UK", "opco", "OOREDOO"), OrgUnit("DE", "Acme Germany", "opco", "OOREDOO")]
        S.change_organisation(db, "platform:owner", code="ACME")
        self.assertEqual((codes(db, "group"), {r.parent_code for r in db.rows if r.level == "opco"}), (["ACME"], {"ACME"}))
        self.assertEqual(S.create_entity(db, "o", "FR", "France", "enterprise"), "FR")
        self.assertEqual([r.parent_code for r in db.rows if r.code == "FR"], ["ACME"])  # new entities hang under the corrected code


if __name__ == "__main__":
    unittest.main()
