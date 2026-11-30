import os
from contextlib import asynccontextmanager
from typing import Any, Optional
from pathlib import Path
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from .auth import current_user, get_db, require_roles, visible_opco_ids
from .config import Settings
from .context import resolve
from .account_api import router as account_router
from .entitlements import features
from .tenancy import Registry, TenantStores
from .tenant_runtime import TenantManager
from .models import AppUser, AuditLog, ConfigEntry, OpCo
from .audit import audit
from .auth_api import router as auth_router
from .org_api import router as org_router, owner_only, seed_org
from .platform_api import router as platform_router
from .review_api import router as review_router
from .translation_api import router as translation_router
from .data_api import router as data_router
from .demo_data import load_demo
from .manage import seed_demo_users
from .security import hash_password
from .navigation import NAVIGATION


class OpCoIn(BaseModel):
    code: str
    name: str
    country: Optional[str] = None
    local_currency: Optional[str] = None


class ConfigIn(BaseModel):
    value: Any


def create_app(database_url: Optional[str] = None, data_url: Optional[str] = None) -> FastAPI:
    settings = Settings()
    memory = bool(database_url)  # tests: everything in memory
    if settings.platform and not memory:  # a hosted, many-customer deployment refuses to start in an unsafe configuration
        if len(os.getenv("SECRET_KEY", "")) < 32:
            raise RuntimeError("Platform mode needs SECRET_KEY (32 or more characters), so that sign-ins survive restarts and cannot be forged")
        if settings.auth_mode != "local":
            raise RuntimeError("Platform mode needs AUTH_MODE=local")
    pg = (data_url or settings.data_url) if (data_url or settings.data_url).startswith(("postgres://", "postgresql://")) else None
    data_dir = None if (memory or pg) else settings.data_dir
    if memory:
        registry = Registry(":memory:")
    elif pg:
        registry = Registry(pg)
    else:
        os.makedirs(data_dir, exist_ok=True)
        registry = Registry(f"sqlite:///{os.path.join(data_dir, 'registry.db')}")
    stores = TenantStores(data_dir, pg)
    tenants = TenantManager(settings, registry, stores)

    @asynccontextmanager
    async def lifespan(app):
        owner = (os.getenv("PLATFORM_ADMIN_EMAIL") or "").strip().lower()
        if owner and os.getenv("PLATFORM_ADMIN_PASSWORD"):
            registry.platform_admin_set(owner, hash_password(os.getenv("PLATFORM_ADMIN_PASSWORD")))
        if owner and os.getenv("PLATFORM_ADMIN_RESET_MFA", "").lower() == "true":  # lost the authenticator phone: clears the second step once
            registry.mfa_clear(owner)
        if settings.platform:
            yield  # the owner creates every customer: no default organisation, no demonstration data
            return
        slug = tenants.ensure_default()
        t = tenants.get(slug)
        with t.session_factory() as db:
            seed_org(db, settings.default_org_name)
        if os.getenv("SEED_DEMO", "").lower() == "true":  # demonstration environments only
            if not t.repo.rows("po"):
                load_demo(t.repo)
            if os.getenv("DEMO_PASSWORD"):
                with t.session_factory() as db:
                    seed_demo_users(db, os.getenv("DEMO_PASSWORD"))
        yield

    docs = None if settings.platform else "/docs"  # a hosted platform does not publish its interface description
    app = FastAPI(title="SpendIQ", version="0.3.0", lifespan=lifespan, docs_url=docs, redoc_url=None, openapi_url=None if settings.platform else "/openapi.json")
    app.state.settings, app.state.registry, app.state.stores, app.state.tenants = settings, registry, stores, tenants

    @app.middleware("http")
    async def tenant_context(request: Request, call_next):
        """Binds the request to ONE organisation, taken from the SIGNED token (or the integration key), never from anything the client can edit.
        A platform support session may read one organisation and change nothing."""
        org, t, support, err = resolve(settings, registry, tenants, request.method, request.url.path, dict(request.headers))
        if err:
            return JSONResponse({"detail": err[1]}, status_code=err[0])
        if t:
            request.state.tenant, request.state.repo, request.state.session_factory, request.state.org, request.state.support = t, t.repo, t.session_factory, org, support
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        h = resp.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "no-referrer")
        if settings.platform:
            h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        return resp

    app.include_router(account_router)
    app.include_router(platform_router)
    app.include_router(auth_router)
    app.include_router(org_router)
    app.include_router(review_router)
    app.include_router(translation_router)
    app.include_router(data_router)
    ui = Path(__file__).resolve().parents[2] / "frontend"
    for route, f in (("/app", "app.html"), ("/console", "console.html"), ("/prototype", "prototype.html"), ("/signup", "signup.html"), ("/setup", "setup.html"), ("/owner", "owner.html")):
        app.add_api_route(route, (lambda f=f: FileResponse(ui / f)), include_in_schema=False)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "auth_mode": settings.auth_mode, "ai_provider": settings.ai_provider, "signup_enabled": settings.signup_enabled, "structure_by_owner": settings.platform}

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/signup" if settings.signup_enabled else "/app")

    @app.get("/api/me")
    def me(request: Request, user: AppUser = Depends(current_user)):
        o = request.state.tenant.org
        return {"email": user.email, "name": user.display_name, "role": user.role, "category_manager": bool(user.is_category_manager) or user.role == "Administrator",
                "org": {"name": o["name"], "kind": o["kind"], "plan": o["plan"]}, "features": features(o["plan"]), "support": bool(getattr(request.state, "support", False))}

    @app.get("/api/navigation")
    def navigation(user: AppUser = Depends(current_user)):
        return [{"key": k, "label": l, "available_from_phase": p} for k, l, p in NAVIGATION]

    @app.get("/api/opcos")
    def list_opcos(user: AppUser = Depends(current_user), db: Session = Depends(get_db)):
        ids = visible_opco_ids(user, db, settings)
        rows = db.scalars(select(OpCo).order_by(OpCo.code)).all()
        return [dict(id=o.id, code=o.code, name=o.name, country=o.country, local_currency=o.local_currency)
                for o in rows if o.code != "ALL" and (ids is None or o.id in ids)]

    @app.post("/api/opcos", status_code=201)
    def create_opco(body: OpCoIn, request: Request, user: AppUser = Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
        owner_only(request)
        if db.scalar(select(OpCo).where(OpCo.code == body.code)):
            raise HTTPException(409, "OpCo code exists")
        o = OpCo(**body.model_dump())
        db.add(o)
        db.flush()
        audit(db, user.email, "create", "opco", o.id, after=body.model_dump())
        db.commit()
        return {"id": o.id, **body.model_dump()}

    @app.get("/api/config/{key}")
    def get_config(key: str, user: AppUser = Depends(current_user), db: Session = Depends(get_db)):
        c = db.get(ConfigEntry, key)
        if not c:
            raise HTTPException(404, "Not configured")
        return {"key": key, "value": c.value}

    @app.put("/api/config/{key}")
    def put_config(key: str, body: ConfigIn, user: AppUser = Depends(require_roles("Administrator")),
                   db: Session = Depends(get_db)):
        c = db.get(ConfigEntry, key)
        before = c.value if c else None
        if c:
            c.value, c.updated_by = {"v": body.value}, user.email
        else:
            db.add(ConfigEntry(key=key, value={"v": body.value}, updated_by=user.email))
        audit(db, user.email, "update_config", "config_entry", key, before=before, after={"v": body.value})
        db.commit()
        return {"key": key, "value": {"v": body.value}}

    @app.get("/api/audit")
    def audit_log(limit: int = 100, user: AppUser = Depends(require_roles("Administrator")), db: Session = Depends(get_db)):
        rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 500))).all()
        return [dict(ts=r.ts.isoformat(), actor=r.actor_email, action=r.action, entity=r.entity_type,
                     entity_id=r.entity_id, before=r.before, after=r.after) for r in rows]

    return app
