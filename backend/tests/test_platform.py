"""The platform owner's rules: who can create customers, how customers get their first password, the owner's own sign-in, and read-only support access.
Runs without a web server or SQLAlchemy: the registry is the real one, the per-customer databases are replaced by a small stand-in."""
import tempfile
import unittest
from types import SimpleNamespace
from app import platform_ops as ops
from app.context import resolve
from app.entitlements import PLANS, within
from app.errors import OpError
from app.security import hash_password, make_token, read_claims, totp, totp_ok, new_totp_secret
from app.structure_rules import check_code, check_entities, suggest_code
from app.tenancy import Registry


class FakeTenants:
    def __init__(self, registry):
        self.r, self.db = registry, {}

    def get(self, slug):
        o = self.r.get_org(slug)
        return SimpleNamespace(org=o) if o and o["status"] == "active" else None

    def default_slug(self):
        return None

    def forget(self, slug):
        pass

    def provision(self, name, kind, email, display, pw_hash, plan, entities=None, code=None):
        slug = self.r.create_org(name, kind, plan)
        self.r.add_account(email, slug)
        ents = entities if entities is not None else ([("MAIN", "Personal")] if kind == "individual" else [])
        top = check_code(code) if code else suggest_code(name, taken=[c for c, _ in ents])
        self.db[slug] = {"users": {email.lower(): {"role": "Administrator", "pw": pw_hash}, "viewer@x.com": {"role": "OpCoDataSteward", "pw": "h"}}, "entities": {c: {"name": n, "active": True} for c, n in ents},
                         "audit": [], "org": {"code": top, "name": name.strip()}}
        return slug

    def counts(self, slug):
        d = self.db[slug]
        return {"users": len(d["users"]), "entities": len(d["entities"]), "code": d["org"]["code"]}

    def entities(self, slug):  # like the real list: the organisation's own row first, then its entities
        d = self.db[slug]
        return [{"code": d["org"]["code"], "name": d["org"]["name"], "level": "group", "parent": None, "active": True}] + \
               [{"code": c, "level": "opco", "parent": d["org"]["code"], **e} for c, e in d["entities"].items()]

    def add_entity(self, slug, actor, code, name):
        e, plan = self.db[slug]["entities"], self.r.get_org(slug)["plan"]
        if not within(plan, "entities", len(e)):
            raise OpError(402, "limit")
        if code.upper() in e or code.upper() == self.db[slug]["org"]["code"]:
            raise OpError(409, "Code exists")
        e[code.upper()] = {"name": name, "active": True}
        self.db[slug]["audit"].append((actor, "add_entity"))
        return code.upper()

    def add_entities(self, slug, actor, items):
        d = self.db[slug]
        ents = check_entities(items, taken=list(d["entities"]) + [d["org"]["code"]])
        if not ents:
            raise OpError(422, "Give at least one entity (code and name)")
        if not within(self.r.get_org(slug)["plan"], "entities", len(d["entities"]) + len(ents) - 1):
            raise OpError(402, "limit")
        for c, n in ents:
            d["entities"][c] = {"name": n, "active": True}
            d["audit"].append((actor, "add_entity"))
        return [c for c, _ in ents]

    def edit_organisation(self, slug, actor, code=None, name=None):
        d = self.db[slug]
        o = d["org"]
        if name is not None:
            if not name.strip():
                raise OpError(422, "Give the organisation a name")
            o["name"] = name.strip()
        if code and code != o["code"]:
            if code in d["entities"]:
                raise OpError(409, "Code is used by an entity")
            o["code"] = code
        d["audit"].append((actor, "edit_organisation"))
        return dict(o)

    def edit_entity(self, slug, actor, code, name=None, active=None):
        e = self.db[slug]["entities"][code.upper()]
        e.update({k: v for k, v in (("name", name), ("active", active)) if v is not None})
        return e

    def has_administrator(self, slug, email):
        u = self.db[slug]["users"].get(email.lower())
        return bool(u and u["role"] == "Administrator")

    def set_password(self, slug, email, h):
        u = self.db[slug]["users"].get(email.lower())
        if u:
            u["pw"] = h
        return bool(u)

    def note(self, slug, actor, action, etype="organisation", eid=None, after=None):
        self.db[slug]["audit"].append((actor, action, after))


def make_state(signup=True):
    reg = Registry(":memory:")
    reg.platform_admin_set("owner@me.com", hash_password("owner-password-1"))
    tenants = FakeTenants(reg)
    st = SimpleNamespace(settings=SimpleNamespace(secret_key="k" * 32, auth_mode="local", signup_enabled=signup, public_url="https://app.example.com", platform=True),
                         registry=reg, tenants=tenants, stores=SimpleNamespace(purge=lambda s: tenants.db.pop(s, None)))
    ops.HITS.clear()
    return st


def fails(status, fn, *a, **k):
    try:
        fn(*a, **k)
    except OpError as e:
        return e.status == status
    return False


class TestSecondStep(unittest.TestCase):
    def test_rfc6238_vectors(self):
        s = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.assertEqual((totp(s, 59, 8), totp(s, 1111111109, 8), totp(s, 1234567890, 8)), ("94287082", "07081804", "89005924"))

    def test_window_and_wrong_code(self):
        s = new_totp_secret()
        self.assertTrue(totp_ok(s, totp(s)) and totp_ok(s, totp(s, __import__("time").time() - 30)))
        self.assertFalse(totp_ok(s, "000000") and totp_ok(s, ""))


class TestOwnerLogin(unittest.TestCase):
    def test_login_and_lockout(self):
        st = make_state()
        out = ops.owner_login(st, "Owner@me.com", "owner-password-1", "", "1.1.1.1")
        c = read_claims(st.settings.secret_key, out["token"])
        self.assertEqual((c["o"], c["e"]), ("_platform", "owner@me.com"))
        for _ in range(5):
            self.assertTrue(fails(401, ops.owner_login, st, "owner@me.com", "wrong", "", "2.2.2.2"))
        self.assertTrue(fails(429, ops.owner_login, st, "owner@me.com", "owner-password-1", "", "3.3.3.3"))  # locked even for the right password, from anywhere

    def test_two_step(self):
        st = make_state()
        k = ops.two_step_start(st, "owner@me.com")["secret"]
        self.assertTrue(fails(422, ops.two_step_confirm, st, "owner@me.com", "000000"))
        ops.two_step_confirm(st, "owner@me.com", totp(k))
        self.assertTrue(fails(401, ops.owner_login, st, "owner@me.com", "owner-password-1", "", "1.1.1.1"))
        self.assertTrue(fails(401, ops.owner_login, st, "owner@me.com", "owner-password-1", "123456", "1.1.1.2"))
        self.assertTrue(ops.owner_login(st, "owner@me.com", "owner-password-1", totp(k), "1.1.1.3")["two_step"])
        self.assertTrue(fails(409, ops.two_step_start, st, "owner@me.com"))

    def test_customer_token_is_not_an_owner_token(self):
        st = make_state()
        out = ops.create_customer(st, "owner@me.com", "Acme", "company", "A", "a@acme.com", "team", [], "https://x")
        tok = ops.complete_setup(st, out["setup_url"].split("code=")[1], "a-long-password-1", "9.9.9.9")["token"]
        self.assertNotEqual(read_claims(st.settings.secret_key, tok)["o"], "_platform")


class TestRequests(unittest.TestCase):
    def test_request_then_approve(self):
        st = make_state()
        self.assertIsNone(ops.submit_request(st, "Acme Ltd", "company", "Ann", "ann@acme.com", "hello", "5.5.5.5"))
        (r,) = st.registry.request_list("pending")
        self.assertEqual((r["organisation"], r["email"], r["status"]), ("Acme Ltd", "ann@acme.com", "pending"))
        self.assertEqual(st.registry.list_orgs(), [])  # asking creates nothing
        out = ops.approve_request(st, "owner@me.com", r["id"], "team", [{"code": "qat", "name": "Qatar"}], "ok", "https://x")
        self.assertEqual(st.registry.request_get(r["id"])["status"], "approved")
        self.assertEqual(st.registry.org_for("ann@acme.com"), out["org"])
        self.assertTrue(out["setup_url"].startswith("https://app.example.com/setup?code="))  # the configured public address wins
        self.assertTrue(fails(404, ops.approve_request, st, "owner@me.com", r["id"], "team", [], "", "https://x"))  # cannot approve twice

    def test_decline(self):
        st = make_state()
        ops.submit_request(st, "Nope Co", "company", "N", "n@nope.com", "", "5.5.5.5")
        rid = st.registry.request_list("pending")[0]["id"]
        ops.decline_request(st, "owner@me.com", rid, "not a fit")
        self.assertEqual((st.registry.request_get(rid)["status"], st.registry.list_orgs()), ("declined", []))

    def test_no_account_enumeration_and_no_duplicates(self):
        st = make_state()
        ops.create_customer(st, "owner@me.com", "Acme", "company", "A", "a@acme.com", "team", [], "https://x")
        self.assertIsNone(ops.submit_request(st, "Other", "company", "X", "a@acme.com", "", "6.6.6.6"))  # same reply as a new person
        self.assertEqual(st.registry.request_list(), [])
        ops.submit_request(st, "Two", "company", "Y", "y@two.com", "", "6.6.6.6")
        ops.submit_request(st, "Two again", "company", "Y", "Y@two.com", "", "6.6.6.6")
        self.assertEqual(len(st.registry.request_list()), 1)

    def test_closed_invalid_and_flood(self):
        self.assertTrue(fails(403, ops.submit_request, make_state(signup=False), "Acme", "company", "A", "a@b.com", "", "1.1.1.1"))
        st = make_state()
        self.assertTrue(fails(422, ops.submit_request, st, "Acme", "company", "A", "not-an-email", "", "1.1.1.1"))
        self.assertTrue(fails(422, ops.submit_request, st, "A", "company", "A", "a@b.com", "", "1.1.1.1"))
        self.assertTrue(fails(422, ops.submit_request, st, "Acme", "government", "A", "a@b.com", "", "1.1.1.1"))
        st = make_state()
        for i in range(5):
            ops.submit_request(st, "Co %d" % i, "company", "N", "u%d@x.com" % i, "", "7.7.7.7")
        self.assertTrue(fails(429, ops.submit_request, st, "Co 9", "company", "N", "u9@x.com", "", "7.7.7.7"))


class TestSetupLinks(unittest.TestCase):
    def setUp(self):
        self.st = make_state()
        self.out = ops.create_customer(self.st, "owner@me.com", "Acme", "company", "Ann", "ann@acme.com", "team", [], "https://x")
        self.code = self.out["setup_url"].split("code=")[1]

    def test_administrator_has_no_password_until_the_link_is_used(self):
        self.assertIsNone(self.st.tenants.db[self.out["org"]]["users"]["ann@acme.com"]["pw"])
        res = ops.complete_setup(self.st, self.code, "a-long-password-1", "8.8.8.8")
        self.assertEqual(read_claims(self.st.settings.secret_key, res["token"])["o"], self.out["org"])
        self.assertTrue(self.st.tenants.db[self.out["org"]]["users"]["ann@acme.com"]["pw"].startswith("scrypt$"))

    def test_single_use_expiry_and_short_password(self):
        self.assertTrue(fails(422, ops.complete_setup, self.st, self.code, "short", "8.8.8.8"))
        ops.complete_setup(self.st, self.code, "a-long-password-1", "8.8.8.8")
        self.assertTrue(fails(400, ops.complete_setup, self.st, self.code, "another-long-pw-1", "8.8.8.8"))
        raw, _ = self.st.registry.setup_code_create("ann@acme.com", self.out["org"], days=-1)
        self.assertTrue(fails(400, ops.complete_setup, self.st, raw, "a-long-password-1", "8.8.8.8"))
        self.assertTrue(fails(400, ops.complete_setup, self.st, "guess", "a-long-password-1", "8.8.8.8"))

    def test_a_new_link_cancels_the_old_one_and_only_a_hash_is_stored(self):
        new = ops.reset_administrator(self.st, "owner@me.com", self.out["org"], "ann@acme.com", "https://x")["setup_url"].split("code=")[1]
        self.assertTrue(fails(400, ops.complete_setup, self.st, self.code, "a-long-password-1", "8.8.8.8"))
        ops.complete_setup(self.st, new, "a-long-password-1", "8.8.8.8")
        stored = " ".join(str(r) for r in self.st.registry.conn.execute("SELECT * FROM setup_code").fetchall())
        self.assertNotIn(new, stored)
        self.assertNotIn(new, " ".join(str(a) for a in self.st.registry.platform_audit_list()))

    def test_reset_is_for_administrators_of_that_organisation_only(self):
        other = ops.create_customer(self.st, "owner@me.com", "Other", "company", "O", "o@other.com", "team", [], "https://x")["org"]
        self.assertTrue(fails(404, ops.reset_administrator, self.st, "owner@me.com", self.out["org"], "viewer@x.com", "https://x"))  # not an Administrator
        self.assertTrue(fails(404, ops.reset_administrator, self.st, "owner@me.com", other, "ann@acme.com", "https://x"))  # belongs to another organisation


class TestStructureIsTheOwners(unittest.TestCase):
    def test_owner_sets_up_entities_and_plan_limits_apply(self):
        st = make_state()
        slug = ops.create_customer(st, "owner@me.com", "Acme", "company", "A", "a@acme.com", "trial", [{"code": "qat", "name": "Qatar"}, {"code": "kwt", "name": "Kuwait"}], "https://x")["org"]
        self.assertEqual(sorted(e["code"] for e in ops.customer_entities(st, slug) if e["level"] == "opco"), ["KWT", "QAT"])
        ops.add_entity(st, "owner@me.com", slug, "omn", "Oman")
        self.assertTrue(fails(402, ops.add_entity, st, "owner@me.com", slug, "tun", "Tunisia"))  # trial allows 3
        ops.change_customer(st, "owner@me.com", slug, plan="enterprise")
        ops.add_entity(st, "owner@me.com", slug, "tun", "Tunisia")
        ops.edit_entity(st, "owner@me.com", slug, "tun", name="Tunisia Telecom", active=False)
        self.assertEqual(st.tenants.db[slug]["entities"]["TUN"], {"name": "Tunisia Telecom", "active": False})
        self.assertIn(("platform:owner@me.com", "add_entity"), st.tenants.db[slug]["audit"])

    def test_bad_entities_are_refused(self):
        st = make_state()
        for ents in ([{"code": "x", "name": "Too short code"}], [{"code": "AAA", "name": ""}], [{"code": "AAA", "name": "A"}, {"code": "aaa", "name": "B"}], [{"code": "A%1", "name": "Bad"}]):
            self.assertTrue(fails(422, ops.create_customer, st, "owner@me.com", "Acme", "company", "A", "a@acme.com", "enterprise", ents, "https://x"))
        self.assertEqual(st.registry.list_orgs(), [])
        self.assertTrue(fails(422, ops.create_customer, st, "owner@me.com", "Acme", "company", "A", "a@acme.com", "trial", [{"code": c, "name": c} for c in ("AA", "BB", "CC", "DD")], "https://x"))

    def test_individual_gets_one_entity_and_the_individual_plan(self):
        st = make_state()
        slug = ops.create_customer(st, "owner@me.com", "Solo", "individual", "S", "s@solo.com", "individual", [], "https://x")["org"]
        self.assertEqual([e["code"] for e in ops.customer_entities(st, slug) if e["level"] == "opco"], ["MAIN"])


class TestOrganisationCodeAndStructureAtSetUp(unittest.TestCase):
    """Every customer has its own organisation code and name, set by the owner when the customer is created and editable later. Nothing is called 'Ooredoo' unless the customer is."""

    def make(self, st, org="Acme Telecom Ltd", code="", ents=None, plan="enterprise", email="a@acme.com"):
        return ops.create_customer(st, "owner@me.com", org, "company", "A", email, plan, ents or [], "https://x", code)["org"]

    def test_owner_gives_the_organisation_its_own_code_and_name(self):
        st = make_state()
        slug = self.make(st, "Acme Telecom Ltd", "acme", [{"code": "uk", "name": "Acme UK"}, {"code": "de", "name": "Acme Germany"}])
        row = {r["slug"]: r for r in ops.list_customers(st)}[slug]
        self.assertEqual((row["name"], row["code"], row["entities"]), ("Acme Telecom Ltd", "ACME", 2))
        self.assertNotIn("OOREDOO", str(st.tenants.db[slug]))

    def test_a_code_is_made_from_the_name_when_none_is_given(self):
        st = make_state()
        self.assertEqual(st.tenants.counts(self.make(st, "Acme Telecom Ltd"))["code"], "ATL")
        self.assertEqual(st.tenants.counts(self.make(st, "Beta", email="b@beta.com"))["code"], "BETA")
        self.assertEqual(st.tenants.counts(self.make(st, "Gamma Co", ents=[{"code": "GC", "name": "Gamma Core"}], email="g@g.com"))["code"], "GC2")  # never the same as one of its entities

    def test_two_customers_may_use_the_same_code_because_they_are_separate(self):
        st = make_state()
        a, b = self.make(st, "Acme", "ABC"), self.make(st, "Another", "ABC", email="b@b.com")
        self.assertEqual((st.tenants.counts(a)["code"], st.tenants.counts(b)["code"]), ("ABC", "ABC"))

    def test_bad_organisation_codes_are_refused_and_nothing_is_created(self):
        st = make_state()
        for bad in ("A", "has space", "WAY-TOO-LONG-CODE", "a%b"):
            self.assertTrue(fails(422, self.make, st, "Acme", bad))
        self.assertTrue(fails(409, self.make, st, "Acme", "uk", [{"code": "UK", "name": "Acme UK"}]))  # the organisation's code cannot also be an entity
        self.assertEqual(st.registry.list_orgs(), [])

    def test_the_owner_can_correct_the_name_and_give_a_code_when_approving_a_request(self):
        st = make_state()
        ops.submit_request(st, "acme telecom", "company", "Ann", "ann@acme.com", "", "5.5.5.5")
        rid = st.registry.request_list("pending")[0]["id"]
        out = ops.approve_request(st, "owner@me.com", rid, "enterprise", [{"code": "uk", "name": "Acme UK"}], "", "https://x", "Acme Telecom Ltd", "acme")
        self.assertEqual((st.registry.get_org(out["org"])["name"], st.tenants.counts(out["org"])["code"]), ("Acme Telecom Ltd", "ACME"))

    def test_the_owner_can_edit_the_organisation_later_and_it_is_recorded(self):
        st = make_state()
        slug = self.make(st, "Acme", "acm", [{"code": "UK", "name": "Acme UK"}])
        out = ops.edit_organisation(st, "owner@me.com", slug, code="acme", name="Acme Telecom Ltd")
        self.assertEqual(out, {"code": "ACME", "name": "Acme Telecom Ltd"})
        self.assertEqual(st.registry.get_org(slug)["name"], "Acme Telecom Ltd")  # the name shown in the owner's list and at sign-in follows
        self.assertEqual({r["slug"]: r for r in ops.list_customers(st)}[slug]["code"], "ACME")
        self.assertIn(("platform:owner@me.com", "edit_organisation"), st.tenants.db[slug]["audit"])
        self.assertEqual(st.registry.platform_audit_list()[0]["action"], "edit_organisation")
        ops.edit_organisation(st, "owner@me.com", slug, name="Acme Group")  # name only
        self.assertEqual(st.tenants.counts(slug)["code"], "ACME")

    def test_editing_the_organisation_is_checked(self):
        st = make_state()
        slug = self.make(st, "Acme", "acm", [{"code": "UK", "name": "Acme UK"}])
        self.assertTrue(fails(422, ops.edit_organisation, st, "owner@me.com", slug))  # nothing to change
        self.assertTrue(fails(422, ops.edit_organisation, st, "owner@me.com", slug, code="x"))
        self.assertTrue(fails(422, ops.edit_organisation, st, "owner@me.com", slug, name="A"))
        self.assertTrue(fails(409, ops.edit_organisation, st, "owner@me.com", slug, code="uk"))  # an entity already has it
        self.assertTrue(fails(404, ops.edit_organisation, st, "owner@me.com", "nosuchorg", code="ABC"))
        ops.change_customer(st, "owner@me.com", slug, status="suspended")
        self.assertTrue(fails(409, ops.edit_organisation, st, "owner@me.com", slug, code="ABC"))
        self.assertEqual(st.tenants.db[slug]["org"], {"code": "ACM", "name": "Acme"})  # every refusal left it untouched

    def test_entities_can_be_added_in_bulk_all_or_nothing_within_the_plan(self):
        st = make_state()
        slug = self.make(st, "Acme", "acm", [{"code": "UK", "name": "Acme UK"}], plan="trial")  # trial allows 3
        self.assertTrue(fails(402, ops.add_entities, st, "owner@me.com", slug, [{"code": c, "name": c} for c in ("DE", "FR", "ES")]))  # 1 + 3 > 3
        self.assertTrue(fails(422, ops.add_entities, st, "owner@me.com", slug, [{"code": "DE", "name": "Germany"}, {"code": "x", "name": "Bad"}]))
        self.assertTrue(fails(409, ops.add_entities, st, "owner@me.com", slug, [{"code": "DE", "name": "Germany"}, {"code": "uk", "name": "Again"}]))
        self.assertTrue(fails(422, ops.add_entities, st, "owner@me.com", slug, []))
        self.assertEqual(st.tenants.counts(slug)["entities"], 1)  # none of the failed lists left anything behind
        self.assertEqual(ops.add_entities(st, "owner@me.com", slug, [{"code": "de", "name": "Germany"}, {"code": "fr", "name": "France"}]), {"codes": ["DE", "FR"]})
        self.assertEqual(st.registry.platform_audit_list()[0]["action"], "add_entities")

    def test_structure_rules_on_their_own(self):
        self.assertEqual((suggest_code("Ooredoo"), suggest_code("Acme Telecom Ltd"), suggest_code("  "), suggest_code("X")), ("OOREDOO", "ATL", "ORG", "XORG"))
        self.assertEqual(suggest_code("Acme Telecom Ltd", taken=["atl", "ATL2"]), "ATL3")
        self.assertEqual(check_code(" ab1 "), "AB1")
        self.assertEqual(check_entities([{"code": "qa", "name": " Qatar "}]), [("QA", "Qatar")])


class TestCustomersAreSeparate(unittest.TestCase):
    def test_lists_counts_suspend_and_delete(self):
        st = make_state()
        a = ops.create_customer(st, "owner@me.com", "Acme", "company", "A", "a@acme.com", "team", [{"code": "QAT", "name": "Q"}], "https://x")["org"]
        b = ops.create_customer(st, "owner@me.com", "Beta", "company", "B", "b@beta.com", "team", [], "https://x")["org"]
        rows = {r["slug"]: r for r in ops.list_customers(st)}
        self.assertEqual((rows[a]["entities"], rows[b]["entities"], rows[a]["users"]), (1, 0, 2))
        self.assertTrue(fails(409, ops.create_customer, st, "owner@me.com", "Dup", "company", "D", "A@acme.com", "team", [], "https://x"))  # one e-mail, one organisation
        ops.change_customer(st, "owner@me.com", a, status="suspended")
        self.assertIsNone({r["slug"]: r for r in ops.list_customers(st)}[a]["users"])
        self.assertTrue(fails(409, ops.start_support, st, "owner@me.com", a, "looking into a ticket"))  # a suspended organisation cannot be opened
        self.assertTrue(fails(422, ops.delete_customer, st, "owner@me.com", a, "wrong"))
        ops.delete_customer(st, "owner@me.com", a, a)
        self.assertEqual([r["slug"] for r in ops.list_customers(st)], [b])
        self.assertIsNone(st.registry.org_for("a@acme.com"))


class TestSupportAccess(unittest.TestCase):
    def setUp(self):
        self.st = make_state()
        self.a = ops.create_customer(self.st, "owner@me.com", "Acme", "company", "A", "a@acme.com", "enterprise", [], "https://x")["org"]
        self.b = ops.create_customer(self.st, "owner@me.com", "Beta", "company", "B", "b@beta.com", "enterprise", [], "https://x")["org"]

    def test_reason_required_and_visit_recorded_both_places(self):
        self.assertTrue(fails(422, ops.start_support, self.st, "owner@me.com", self.a, "short"))
        out = ops.start_support(self.st, "owner@me.com", self.a, "Investigating ticket 1042 about the supplier load")
        c = read_claims(self.st.settings.secret_key, out["token"])
        self.assertEqual((c["o"], c["s"], c["e"]), (self.a, 1, "owner@me.com"))
        mine = self.st.registry.platform_audit_list()[0]
        self.assertEqual((mine["action"], mine["org"]), ("support_session", self.a))
        theirs = self.st.tenants.db[self.a]["audit"][-1]
        self.assertEqual((theirs[1], theirs[2]["reason"]), ("support_access", "Investigating ticket 1042 about the supplier load"))
        self.assertEqual(self.st.tenants.db[self.b]["audit"], [])  # the other customer sees nothing

    def test_support_token_is_read_only_and_bound_to_one_organisation(self):
        st = self.st
        tok = ops.start_support(st, "owner@me.com", self.a, "Investigating ticket 1042")["token"]
        h = {"authorization": "Bearer " + tok}
        org, t, support, err = resolve(st.settings, st.registry, st.tenants, "GET", "/api/data/status", h)
        self.assertEqual((org, support, err), (self.a, True, None))
        for m in ("POST", "PUT", "DELETE", "PATCH"):
            self.assertEqual(resolve(st.settings, st.registry, st.tenants, m, "/api/admin/users", h)[3], (403, "Platform support sessions are read-only"))
        # the token names organisation A; nothing the caller can send makes it Beta
        self.assertEqual(resolve(st.settings, st.registry, st.tenants, "GET", "/api/data/status", {**h, "x-api-key": "sk_%s_%s" % (self.b, "x" * 30)})[0], self.a)

    def test_support_ends_when_the_owner_is_removed_or_the_customer_is_suspended(self):
        st = self.st
        tok = ops.start_support(st, "owner@me.com", self.a, "Investigating ticket 1042")["token"]
        h = {"authorization": "Bearer " + tok}
        ops.change_customer(st, "owner@me.com", self.a, status="suspended")
        self.assertEqual(resolve(st.settings, st.registry, st.tenants, "GET", "/api/x", h)[3][0], 403)
        ops.change_customer(st, "owner@me.com", self.a, status="active")
        st.registry.conn.execute("DELETE FROM platform_admin")
        self.assertEqual(resolve(st.settings, st.registry, st.tenants, "GET", "/api/x", h)[:3], (None, None, False))

    def test_forged_or_tampered_tokens_get_nowhere(self):
        st = self.st
        good = ops.start_support(st, "owner@me.com", self.a, "Investigating ticket 1042")["token"]
        body, sig = good.split(".")
        for tok in (body + "." + "0" * 64, make_token("another-secret-" * 3, "owner@me.com", org=self.a, support=True), "junk"):
            self.assertEqual(resolve(st.settings, st.registry, st.tenants, "GET", "/api/x", {"authorization": "Bearer " + tok})[:3], (None, None, False))

    def test_plan_features_still_apply_to_support_and_owner_tokens_bind_no_organisation(self):
        st = self.st
        ops.change_customer(st, "owner@me.com", self.a, plan="individual")
        tok = ops.start_support(st, "owner@me.com", self.a, "Investigating ticket 1042")["token"]
        self.assertEqual(resolve(st.settings, st.registry, st.tenants, "GET", "/api/data/risk", {"authorization": "Bearer " + tok})[3][0], 402)
        owner = ops.owner_login(st, "owner@me.com", "owner-password-1", "", "1.1.1.1")["token"]
        self.assertEqual(resolve(st.settings, st.registry, st.tenants, "GET", "/api/platform/orgs", {"authorization": "Bearer " + owner})[:3], (None, None, False))


class TestIntegrationKeysAndOrdinaryTokens(unittest.TestCase):
    def test_ordinary_token_binds_its_own_organisation(self):
        st = make_state()
        a = ops.create_customer(st, "owner@me.com", "Acme", "company", "A", "a@acme.com", "team", [], "https://x")["org"]
        tok = make_token(st.settings.secret_key, "a@acme.com", org=a)
        self.assertEqual(resolve(st.settings, st.registry, st.tenants, "POST", "/api/admin/users", {"authorization": "Bearer " + tok})[0], a)  # writes are allowed for real users
        key = "sk_%s_%s" % (a, "A" * 30)
        self.assertEqual(resolve(st.settings, st.registry, st.tenants, "POST", "/api/integration/load/po", {"x-api-key": key})[0], a)
        self.assertEqual(resolve(st.settings, st.registry, st.tenants, "POST", "/api/other", {"x-api-key": key})[0], None)  # keys work only on the load endpoint


if __name__ == "__main__":
    unittest.main()
