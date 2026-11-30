"""Builds and caches one runtime per organisation: its data store, its own user/organisation-structure database and its own analysis cache."""
import os
import secrets
import threading
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker
from .audit import audit
from .db import Base, make_engine
from .models import AppUser, OrgUnit
from .structure import ENTITIES, change_entity, change_organisation, create_entities, create_entity, list_entities, root_row, seed_org
from .security import hash_password


class Tenant:
    def __init__(self, org, repo, engine, factory, settings):
        self.org, self.repo, self.engine, self.session_factory, self.settings = org, repo, engine, factory, settings
        self._an_sig = self._an_val = self._rep_val = None  # analysis cache: per organisation, never shared


class TenantManager:
    def __init__(self, settings, registry, stores):
        self.settings, self.registry, self.stores, self._cache, self._lock = settings, registry, stores, {}, threading.RLock()

    def get(self, slug):
        org = self.registry.get_org(slug)
        if not org or org["status"] != "active":
            return None
        with self._lock:
            t = self._cache.get(slug)
            if t:
                t.org = org
                return t
            repo = self.stores.repo(slug)  # creates the organisation's store (and PostgreSQL schema) first
            if self.stores.pg_url:
                engine = make_engine(self.stores.pg_url, schema=slug)
            elif self.stores.data_dir:
                engine = make_engine("sqlite:///" + self.stores.path(slug, "control.db"))
            else:
                engine = make_engine("sqlite://")
            Base.metadata.create_all(engine)
            t = self._cache[slug] = Tenant(org, repo, engine, sessionmaker(engine, expire_on_commit=False), self.settings)
            return t

    def forget(self, slug):
        with self._lock:
            t = self._cache.pop(slug, None)
            if t:
                t.engine.dispose()

    def default_slug(self):
        orgs = self.registry.list_orgs()
        return orgs[0]["slug"] if orgs else None

    def provision(self, name, kind, email, display_name, password_hash, plan="trial", entities=None, code=None):
        """New organisation: its own store, its own structure (its own code and name, and the entities the owner lists; none are pre-filled), and its first Administrator."""
        slug = self.registry.create_org(name, kind, plan)
        try:
            self.registry.add_account(email, slug)
            t = self.get(slug)
            with t.session_factory() as db:
                seed_org(db, name, entities if entities is not None else ([("MAIN", "Personal")] if kind == "individual" else []), code=code)
                db.add(AppUser(email=email.strip().lower(), display_name=display_name, role="Administrator", password_hash=password_hash, is_category_manager=True))
                db.commit()
        except Exception:
            self.registry.remove_org(slug)
            self.stores.purge(slug)
            self.forget(slug)
            raise
        return slug

    def ensure_default(self):
        """First start of a single-organisation deployment: create the default organisation and its administrator."""
        s = self.settings
        if self.registry.list_orgs():
            return self.default_slug()
        dev = s.auth_mode == "dev"
        email = "dev-admin@local" if dev else (os.getenv("ADMIN_EMAIL") or "admin@spendiq.local").strip().lower()
        pw = os.getenv("ADMIN_PASSWORD")
        shown = "" if (pw or dev) else secrets.token_urlsafe(12)
        slug = self.provision(s.default_org_name, "company", email, "Administrator", hash_password(pw or shown or "dev-only-password"), plan="enterprise",
                              entities=ENTITIES if s.default_org_name.strip().lower() == "ooredoo" else [])
        print(f"[SpendIQ] First start: organisation '{s.default_org_name}' and administrator {email} created." + (f" One-time password: {shown}" if shown else ""))
        return slug

    # ---- operations used by the platform owner. Each opens only the named organisation's own database.
    def counts(self, slug):
        t = self.get(slug)
        if not t:
            return None
        with t.session_factory() as db:
            top = root_row(db)
            return {"users": db.scalar(select(func.count(AppUser.id))), "entities": db.scalar(select(func.count(OrgUnit.id)).where(OrgUnit.level == "opco")), "code": top.code if top else None}

    def entities(self, slug):
        with self.get(slug).session_factory() as db:
            return list_entities(db)

    def add_entity(self, slug, actor, code, name):
        t = self.get(slug)
        with t.session_factory() as db:
            return create_entity(db, actor, code, name, t.org["plan"])

    def add_entities(self, slug, actor, items):
        t = self.get(slug)
        with t.session_factory() as db:
            return create_entities(db, actor, items, t.org["plan"])

    def edit_entity(self, slug, actor, code, name=None, active=None):
        with self.get(slug).session_factory() as db:
            return change_entity(db, actor, code, name, active)

    def edit_organisation(self, slug, actor, code=None, name=None):
        with self.get(slug).session_factory() as db:
            return change_organisation(db, actor, code, name)

    def has_administrator(self, slug, email):
        with self.get(slug).session_factory() as db:
            return bool(db.scalar(select(AppUser).where(AppUser.email == email.strip().lower(), AppUser.role == "Administrator")))

    def set_password(self, slug, email, password_hash):
        with self.get(slug).session_factory() as db:
            u = db.scalar(select(AppUser).where(AppUser.email == email.strip().lower()))
            if not u:
                return False
            u.password_hash, u.is_active = password_hash, True
            audit(db, u.email, "set_password", "app_user", u.id)
            db.commit()
            return True

    def note(self, slug, actor, action, etype="organisation", eid=None, after=None):
        """Writes to the organisation's OWN audit log, so its administrators can see what the platform owner did."""
        with self.get(slug).session_factory() as db:
            audit(db, actor, action, etype, eid or slug, after=after)
            db.commit()
