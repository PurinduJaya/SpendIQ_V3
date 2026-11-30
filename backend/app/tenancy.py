"""Multi-tenancy. Every customer organisation (a company, or an individual who signs up) gets its OWN data store. No table that holds customer data is
shared between organisations, so no query, however written, can read another organisation's rows. The registry below holds only account routing and plan data."""
import os
import re
import secrets
import shutil
import hashlib
import threading
from datetime import datetime, timedelta, timezone

from .engine.repo import Repo, connect

SLUG = re.compile(r"[a-z0-9]{6,32}")
API_KEY = re.compile(r"sk_([a-z0-9]{6,32})_[A-Za-z0-9_\-]{20,}")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_slug():
    return "o" + secrets.token_hex(7)


def valid_slug(s):
    return bool(s) and bool(SLUG.fullmatch(s))


def make_api_key(slug):
    return f"sk_{slug}_{secrets.token_urlsafe(32)}"


def org_from_api_key(key):
    m = API_KEY.fullmatch(key or "")
    return m.group(1) if m else None


class Registry:
    """Which organisation an e-mail belongs to, its plan and status, and the platform administrators. Never holds customer business data."""

    def __init__(self, url=":memory:"):
        self.conn, self.d = connect(url)
        self.lock = threading.RLock()
        for ddl in ("CREATE TABLE IF NOT EXISTS organization(slug TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, plan TEXT NOT NULL, status TEXT NOT NULL, created TEXT)",
                    "CREATE TABLE IF NOT EXISTS account(email TEXT PRIMARY KEY, org_slug TEXT NOT NULL)",
                    "CREATE TABLE IF NOT EXISTS platform_admin(email TEXT PRIMARY KEY, password_hash TEXT NOT NULL)",
                    "CREATE TABLE IF NOT EXISTS signup_request(id TEXT PRIMARY KEY, organisation TEXT NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL, message TEXT, status TEXT NOT NULL, created TEXT, decided TEXT, decided_by TEXT, note TEXT)",
                    "CREATE TABLE IF NOT EXISTS setup_code(code_hash TEXT PRIMARY KEY, email TEXT NOT NULL, org_slug TEXT NOT NULL, expires TEXT NOT NULL, used INTEGER NOT NULL)",
                    "CREATE TABLE IF NOT EXISTS platform_mfa(email TEXT PRIMARY KEY, secret TEXT NOT NULL, enabled INTEGER NOT NULL)",
                    "CREATE TABLE IF NOT EXISTS platform_audit(id TEXT PRIMARY KEY, ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, org_slug TEXT, detail TEXT)"):
            self._x(ddl)
        self.conn.commit()

    def _x(self, sql, p=()):
        cur = self.conn.cursor()
        cur.execute(sql if self.d == "sqlite" else sql.replace("?", "%s"), p)
        return cur

    def create_org(self, name, kind, plan="trial"):
        slug = new_slug()
        with self.lock:
            self._x("INSERT INTO organization(slug,name,kind,plan,status,created) VALUES(?,?,?,?,?,?)", (slug, name.strip(), kind, plan, "active", datetime.now(timezone.utc).isoformat(timespec="seconds")))
            self.conn.commit()
        return slug

    def add_account(self, email, slug):
        email = email.strip().lower()
        with self.lock:
            if self._x("SELECT 1 FROM account WHERE email=?", (email,)).fetchone():
                raise ValueError("An account with this e-mail already exists")
            self._x("INSERT INTO account(email,org_slug) VALUES(?,?)", (email, slug))
            self.conn.commit()

    def org_for(self, email):
        with self.lock:
            r = self._x("SELECT org_slug FROM account WHERE email=?", (email.strip().lower(),)).fetchone()
        return r[0] if r else None

    def get_org(self, slug):
        with self.lock:
            r = self._x("SELECT slug,name,kind,plan,status,created FROM organization WHERE slug=?", (slug,)).fetchone()
        return dict(zip(("slug", "name", "kind", "plan", "status", "created"), r)) if r else None

    def list_orgs(self):
        with self.lock:
            return [dict(zip(("slug", "name", "kind", "plan", "status", "created"), r)) for r in self._x("SELECT slug,name,kind,plan,status,created FROM organization ORDER BY created").fetchall()]

    def set_plan(self, slug, plan):
        with self.lock:
            self._x("UPDATE organization SET plan=? WHERE slug=?", (plan, slug))
            self.conn.commit()

    def set_name(self, slug, name):
        with self.lock:
            self._x("UPDATE organization SET name=? WHERE slug=?", (name.strip(), slug))
            self.conn.commit()

    def set_status(self, slug, status):
        with self.lock:
            self._x("UPDATE organization SET status=? WHERE slug=?", (status, slug))
            self.conn.commit()

    def remove_org(self, slug):
        with self.lock:
            self._x("DELETE FROM account WHERE org_slug=?", (slug,))
            self._x("DELETE FROM setup_code WHERE org_slug=?", (slug,))
            self._x("DELETE FROM organization WHERE slug=?", (slug,))
            self.conn.commit()

    def platform_admin_set(self, email, password_hash):
        with self.lock:
            self._x("DELETE FROM platform_admin WHERE email=?", (email.lower(),))
            self._x("INSERT INTO platform_admin(email,password_hash) VALUES(?,?)", (email.lower(), password_hash))
            self.conn.commit()

    def platform_admin_get(self, email):
        with self.lock:
            r = self._x("SELECT password_hash FROM platform_admin WHERE email=?", (email.strip().lower(),)).fetchone()
        return r[0] if r else None

    # ---- people asking for an account (the platform owner decides)
    def request_add(self, organisation, kind, name, email, message=""):
        email = email.strip().lower()
        with self.lock:
            if self._x("SELECT 1 FROM account WHERE email=?", (email,)).fetchone() or self._x("SELECT 1 FROM signup_request WHERE email=? AND status=?", (email, "pending")).fetchone():
                raise ValueError("A request or an account with this e-mail already exists")
            rid = secrets.token_hex(6)
            self._x("INSERT INTO signup_request(id,organisation,kind,name,email,message,status,created) VALUES(?,?,?,?,?,?,?,?)", (rid, organisation.strip(), kind, name.strip(), email, (message or "").strip()[:1000], "pending", _now()))
            self.conn.commit()
        return rid

    _RQ = ("id", "organisation", "kind", "name", "email", "message", "status", "created", "decided", "decided_by", "note")

    def request_get(self, rid):
        with self.lock:
            r = self._x("SELECT " + ",".join(self._RQ) + " FROM signup_request WHERE id=?", (rid,)).fetchone()
        return dict(zip(self._RQ, r)) if r else None

    def request_list(self, status=None):
        with self.lock:
            rows = self._x("SELECT " + ",".join(self._RQ) + " FROM signup_request" + (" WHERE status=?" if status else "") + " ORDER BY created DESC", (status,) if status else ()).fetchall()
        return [dict(zip(self._RQ, r)) for r in rows]

    def request_decide(self, rid, status, by, note=""):
        with self.lock:
            self._x("UPDATE signup_request SET status=?, decided=?, decided_by=?, note=? WHERE id=?", (status, _now(), by, (note or "")[:500], rid))
            self.conn.commit()

    # ---- one-time set-up links (first password, or an administrator who is locked out). Only a hash of the code is stored.
    def setup_code_create(self, email, slug, days=7):
        raw, email = secrets.token_urlsafe(32), email.strip().lower()
        exp = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")
        with self.lock:
            self._x("DELETE FROM setup_code WHERE email=?", (email,))  # a new link cancels the older one
            self._x("INSERT INTO setup_code(code_hash,email,org_slug,expires,used) VALUES(?,?,?,?,?)", (hashlib.sha256(raw.encode()).hexdigest(), email, slug, exp, 0))
            self.conn.commit()
        return raw, exp

    def setup_code_take(self, raw):
        """Returns (email, organisation) once for a valid, unused, unexpired code; None otherwise."""
        with self.lock:
            h = hashlib.sha256((raw or "").encode()).hexdigest()
            r = self._x("SELECT email,org_slug,expires,used FROM setup_code WHERE code_hash=?", (h,)).fetchone()
            if not r or r[3] or r[2] < _now():
                return None
            self._x("UPDATE setup_code SET used=1 WHERE code_hash=?", (h,))
            self.conn.commit()
        return r[0], r[1]

    # ---- the owner's second sign-in step (authenticator app)
    def mfa_get(self, email):
        with self.lock:
            r = self._x("SELECT secret,enabled FROM platform_mfa WHERE email=?", (email.strip().lower(),)).fetchone()
        return (r[0], bool(r[1])) if r else None

    def mfa_set(self, email, secret, enabled):
        with self.lock:
            self._x("DELETE FROM platform_mfa WHERE email=?", (email.strip().lower(),))
            self._x("INSERT INTO platform_mfa(email,secret,enabled) VALUES(?,?,?)", (email.strip().lower(), secret, 1 if enabled else 0))
            self.conn.commit()

    def mfa_clear(self, email):
        with self.lock:
            self._x("DELETE FROM platform_mfa WHERE email=?", (email.strip().lower(),))
            self.conn.commit()

    # ---- what the owner did, and when
    def platform_audit_add(self, actor, action, slug=None, detail=""):
        with self.lock:
            self._x("INSERT INTO platform_audit(id,ts,actor,action,org_slug,detail) VALUES(?,?,?,?,?,?)", (secrets.token_hex(8), datetime.now(timezone.utc).isoformat(timespec="microseconds"), actor, action, slug, (detail or "")[:1000]))  # microseconds: actions in the same second keep their order
            self.conn.commit()

    def platform_audit_list(self, limit=200):
        with self.lock:
            rows = self._x("SELECT ts,actor,action,org_slug,detail FROM platform_audit ORDER BY ts DESC", ()).fetchall()
        return [dict(zip(("ts", "actor", "action", "org", "detail"), r)) for r in rows[:max(1, min(int(limit), 1000))]]


class TenantStores:
    """One data store per organisation: a file (SQLite) or a schema (PostgreSQL) named by the organisation's random slug. data_dir=None keeps everything in memory (tests)."""

    def __init__(self, data_dir=None, pg_url=None):
        self.data_dir, self.pg_url, self._repos, self._lock = data_dir, pg_url, {}, threading.RLock()
        if data_dir:
            os.makedirs(data_dir, exist_ok=True)

    def path(self, slug, suffix="db"):
        if not valid_slug(slug):
            raise ValueError("invalid organisation id")  # also blocks path traversal
        return os.path.join(self.data_dir, f"{slug}.{suffix}")

    def repo(self, slug):
        if not valid_slug(slug):
            raise ValueError("invalid organisation id")
        with self._lock:
            if slug not in self._repos:
                if self.pg_url:
                    self._repos[slug] = Repo(self.pg_url, schema=slug)
                else:
                    self._repos[slug] = Repo(f"sqlite:///{self.path(slug)}" if self.data_dir else ":memory:")
            return self._repos[slug]

    def purge(self, slug):
        """Permanently removes an organisation's data (offboarding). Irreversible."""
        with self._lock:
            r = self._repos.pop(slug, None) or (self.repo(slug) if self.pg_url else None)
            if r:
                r.drop_schema()
                r.close()
            if self.data_dir:
                for suffix in ("db", "control.db"):
                    p = self.path(slug, suffix)
                    if os.path.exists(p):
                        os.remove(p)
