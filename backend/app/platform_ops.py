"""What the platform owner can do: approve sign-up requests, create customers, set up their organisation structure, change plans, reset an administrator's access, and open an
audited READ-ONLY support session. Plain functions (no web framework), so every rule is tested directly; platform_api.py exposes them over HTTP.
`st` is the application state: .settings, .registry (routing only) and .tenants (one database per customer)."""
import os
import re
import time
from .entitlements import PLANS
from .errors import OpError
from .notify import send_email
from .security import hash_password, make_token, new_totp_secret, totp_ok, verify_password
from .structure_rules import check_code, check_entities, suggest_code
from .tenancy import valid_slug

HITS = {}  # (bucket, key) -> (count, window start): simple limits against guessing and spam
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
KINDS = ("company", "individual")


def _blocked(bucket, key, limit, window, now):
    n, t0 = HITS.get((bucket, key), (0, now))
    return n >= limit and now - t0 < window


def _hit(bucket, key, window, now):
    n, t0 = HITS.get((bucket, key), (0, now))
    HITS[(bucket, key)] = (n + 1, t0) if now - t0 < window else (1, now)


# ---------------------------------------------------------------- the owner's own sign-in
def owner_login(st, email, password, code, ip, now=None):
    now, email = now or time.time(), email.strip().lower()
    keys = (("e", email), ("i", ip))
    if any(_blocked("owner-login", k, 5, 900, now) for k in keys):
        raise OpError(429, "Too many attempts; try again in a few minutes")
    h, m = st.registry.platform_admin_get(email), st.registry.mfa_get(email)
    ok = bool(h and verify_password(password, h)) and (not (m and m[1]) or totp_ok(m[0], code))
    if not ok:
        for k in keys:
            _hit("owner-login", k, 900, now)
        st.registry.platform_audit_add(email, "login_failed", None, "from " + ip)
        raise OpError(401, "Invalid e-mail, password or code")
    for k in keys:
        HITS.pop(("owner-login", k), None)
    st.registry.platform_audit_add(email, "login", None, "from " + ip)
    return {"token": make_token(st.settings.secret_key, email, ttl=3600, org="_platform"), "email": email, "two_step": bool(m and m[1])}


def two_step_start(st, who):
    m = st.registry.mfa_get(who)
    if m and m[1]:
        raise OpError(409, "Two-step sign-in is already on")
    secret = new_totp_secret()
    st.registry.mfa_set(who, secret, False)
    return {"secret": secret, "uri": f"otpauth://totp/SpendIQ%20owner:{who}?secret={secret}&issuer=SpendIQ"}


def two_step_confirm(st, who, code):
    m = st.registry.mfa_get(who)
    if not m or not totp_ok(m[0], code):
        raise OpError(422, "That code is not right. Check the phone's clock and try the next code.")
    st.registry.mfa_set(who, m[0], True)
    st.registry.platform_audit_add(who, "two_step_on")
    return {"two_step": True}


# ---------------------------------------------------------------- people asking for an account
def submit_request(st, organisation, kind, name, email, message, ip, now=None):
    now = now or time.time()
    if not st.settings.signup_enabled:
        raise OpError(403, "Sign-up is closed")
    if _blocked("signup", ip, 5, 3600, now):
        raise OpError(429, "Too many requests from this address; try again later")
    _hit("signup", ip, 3600, now)
    email = email.strip().lower()
    if kind not in KINDS or not EMAIL.fullmatch(email) or not 2 <= len(organisation.strip()) <= 80:
        raise OpError(422, "Check the organisation name, type and e-mail")
    try:
        st.registry.request_add(organisation, kind, name.strip() or email, email, message)
    except ValueError:
        return  # the visitor sees the same reply either way, so nobody can use this form to find out who already has an account
    owner = os.getenv("PLATFORM_ADMIN_EMAIL")
    if owner:
        send_email(owner, "New SpendIQ sign-up request", f"{organisation.strip()} ({kind}) asked for an account: {name.strip()} <{email}>. Open the owner console to approve or decline.")


def decline_request(st, actor, rid, note=""):
    r = st.registry.request_get(rid)
    if not r or r["status"] != "pending":
        raise OpError(404, "No pending request with that id")
    st.registry.request_decide(rid, "declined", actor, note)
    st.registry.platform_audit_add(actor, "decline_request", None, f"{r['organisation']} <{r['email']}>")


def approve_request(st, actor, rid, plan, entities, note, base_url, organisation="", code=""):
    """The owner may correct the organisation's name and give it its own code when approving."""
    r = st.registry.request_get(rid)
    if not r or r["status"] != "pending":
        raise OpError(404, "No pending request with that id")
    out = create_customer(st, actor, (organisation or "").strip() or r["organisation"], r["kind"], r["name"], r["email"], plan or ("individual" if r["kind"] == "individual" else "trial"), entities, base_url, code)
    st.registry.request_decide(rid, "approved", actor, note)
    return out


# ---------------------------------------------------------------- customers
def _entities(entities, plan, org_code=None):
    """The starting entities, checked as a whole (codes valid, not repeated, not the organisation's own code, within the plan)."""
    out = check_entities(entities, taken=[org_code] if org_code else [])
    cap = PLANS[plan]["limits"]["entities"]
    if cap is not None and len(out) > cap:
        raise OpError(422, f"The {PLANS[plan]['label']} plan allows {cap} entities")
    return out


def _setup_link(st, actor, slug, email, base_url, action, detail):
    raw, exp = st.registry.setup_code_create(email, slug)
    url = (st.settings.public_url or base_url).rstrip("/") + "/setup?code=" + raw
    sent = send_email(email, "Set up your SpendIQ account", f"Welcome to SpendIQ.\n\nChoose your password here. The link works once and expires on {exp[:10]}:\n{url}\n")
    st.registry.platform_audit_add(actor, action, slug, detail)  # the link itself is never written to the log
    return {"org": slug, "setup_url": url, "expires": exp, "emailed": sent}


def create_customer(st, actor, organisation, kind, name, email, plan, entities, base_url, code=""):
    """New organisation with its own empty data store, its own code and name, the entities the owner lists, and its first Administrator.
    The administrator has no password yet: they choose one through a one-time link. If no code is given, one is made from the name."""
    if plan not in PLANS:
        raise OpError(422, "Unknown plan")
    email = email.strip().lower()
    if kind not in KINDS or not EMAIL.fullmatch(email) or not 2 <= len(organisation.strip()) <= 80:
        raise OpError(422, "Check the organisation name, type and e-mail")
    top = check_code(code, "The organisation code") if (code or "").strip() else None
    ents = _entities(entities, plan, top)
    top = top or suggest_code(organisation, taken=[c for c, _ in ents])
    if st.registry.org_for(email):
        raise OpError(409, "That e-mail already belongs to an organisation")
    try:
        slug = st.tenants.provision(organisation.strip(), kind, email, name.strip() or email, None, plan, entities=ents if (ents or kind != "individual") else None, code=top)
    except ValueError as e:
        raise OpError(409, str(e))
    return _setup_link(st, actor, slug, email, base_url, "create_org", f"{organisation.strip()} [{top}]; plan {plan}; {len(ents)} entities; administrator {email}")


def list_customers(st):
    out = []
    for o in st.registry.list_orgs():
        c = st.tenants.counts(o["slug"]) if o["status"] == "active" else None
        out.append({**o, "code": c["code"] if c else None, "users": c["users"] if c else None, "entities": c["entities"] if c else None})
    return out


def _org(st, slug):
    if not valid_slug(slug) or not st.registry.get_org(slug):
        raise OpError(404, "No such organisation")
    return st.registry.get_org(slug)


def _active(st, slug):
    _org(st, slug)
    if not st.tenants.get(slug):
        raise OpError(409, "This organisation is suspended; reactivate it first")


def change_customer(st, actor, slug, plan="", status=""):
    _org(st, slug)
    if plan:
        if plan not in PLANS:
            raise OpError(422, "Unknown plan")
        st.registry.set_plan(slug, plan)
        st.registry.platform_audit_add(actor, "change_plan", slug, plan)
    if status:
        if status not in ("active", "suspended"):
            raise OpError(422, "Status must be active or suspended")
        st.registry.set_status(slug, status)
        st.tenants.forget(slug)
        st.registry.platform_audit_add(actor, "set_" + status, slug)
    return st.registry.get_org(slug)


def delete_customer(st, actor, slug, confirm):
    """Offboarding: permanently deletes the organisation and ALL its data. The caller must repeat the organisation id."""
    if confirm != slug or not valid_slug(slug) or not st.registry.get_org(slug):
        raise OpError(422, "Repeat the organisation id in 'confirm' to delete it")
    name = st.registry.get_org(slug)["name"]
    st.tenants.forget(slug)
    st.stores.purge(slug)
    st.registry.remove_org(slug)
    st.registry.platform_audit_add(actor, "delete_org", slug, name)
    return {"deleted": slug}


# ---------------------------------------------------------------- organisation structure: set by the owner only
def customer_entities(st, slug):
    _active(st, slug)
    return st.tenants.entities(slug)


def add_entity(st, actor, slug, code, name):
    _active(st, slug)
    c = st.tenants.add_entity(slug, "platform:" + actor, code, name)
    st.registry.platform_audit_add(actor, "add_entity", slug, f"{c} {name.strip()}")
    return {"code": c}


def add_entities(st, actor, slug, entities):
    """Several entities at once (for example a pasted list). All are added or none."""
    _active(st, slug)
    codes = st.tenants.add_entities(slug, "platform:" + actor, entities)
    st.registry.platform_audit_add(actor, "add_entities", slug, ", ".join(codes))
    return {"codes": codes}


def edit_organisation(st, actor, slug, code=None, name=None):
    """Changes the organisation's own code and/or name, at any time. (Entity codes never change; entities are renamed or deactivated.)"""
    _active(st, slug)
    if name is None and not (code or "").strip():
        raise OpError(422, "Give a new code or a new name")
    if name is not None and not 2 <= len(name.strip()) <= 80:
        raise OpError(422, "The organisation name must be 2-80 characters")
    out = st.tenants.edit_organisation(slug, "platform:" + actor, check_code(code, "The organisation code") if (code or "").strip() else None, name)
    if name is not None:
        st.registry.set_name(slug, name)
    st.registry.platform_audit_add(actor, "edit_organisation", slug, f"code={out['code']} name={out['name']}")
    return out


def edit_entity(st, actor, slug, code, name=None, active=None):
    _active(st, slug)
    out = st.tenants.edit_entity(slug, "platform:" + actor, code, name, active)
    st.registry.platform_audit_add(actor, "edit_entity", slug, f"{code} name={name} active={active}")
    return out


# ---------------------------------------------------------------- locked-out administrators and support access
def reset_administrator(st, actor, slug, email, base_url):
    _active(st, slug)
    if not st.tenants.has_administrator(slug, email):
        raise OpError(404, "That e-mail is not an Administrator of this organisation")
    st.tenants.note(slug, "platform:" + actor, "admin_reset_link", "app_user", email.strip().lower())
    return _setup_link(st, actor, slug, email.strip().lower(), base_url, "admin_reset", email.strip().lower())


def start_support(st, actor, slug, reason):
    """A one-hour READ-ONLY view of one organisation. A reason is required; the visit is recorded in the owner's log AND in the customer's own audit log."""
    _active(st, slug)
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise OpError(422, "Write the reason for opening this organisation (at least 10 characters). The customer's administrators can see it.")
    st.registry.platform_audit_add(actor, "support_session", slug, reason)
    st.tenants.note(slug, "platform:" + actor, "support_access", after={"reason": reason, "read_only": True, "minutes": 60})
    return {"token": make_token(st.settings.secret_key, actor, ttl=3600, org=slug, support=True), "expires_in": 3600}


# ---------------------------------------------------------------- the customer's administrator sets a password from the one-time link
def complete_setup(st, code, password, ip, now=None):
    now = now or time.time()
    if len(password) < 10:
        raise OpError(422, "Password must be at least 10 characters")
    if _blocked("setup", ip, 20, 3600, now):
        raise OpError(429, "Too many attempts; try again later")
    _hit("setup", ip, 3600, now)
    got = st.registry.setup_code_take(code)
    if not got:
        raise OpError(400, "This link is not valid any more (already used, or expired). Ask for a new one.")
    email, slug = got
    if not st.tenants.get(slug):
        raise OpError(403, "Organisation not found or suspended")
    if not st.tenants.set_password(slug, email, hash_password(password)):
        raise OpError(404, "No such user")
    o = st.registry.get_org(slug)
    return {"token": make_token(st.settings.secret_key, email, org=slug), "org": {"name": o["name"], "kind": o["kind"], "plan": o["plan"]}}
