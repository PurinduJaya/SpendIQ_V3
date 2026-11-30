"""Creates review items (and notifications) for newly loaded or changed enrichment. Idempotent: lines that already have a review item are left alone."""
from sqlalchemy import select
from .auth import visible_opco_ids
from .engine.review_actions import accept_item, reclassify_item, sync_core  # noqa: F401
from .models import AppUser, OpCo
from .notify import send_email


def user_dict(db, settings, u):
    allowed = visible_opco_ids(u, db, settings)
    codes = None if allowed is None else ({o.code for o in db.scalars(select(OpCo).where(OpCo.id.in_(allowed)))} if allowed else set())
    return {"email": u.email, "role": u.role, "cm": bool(getattr(u, "is_category_manager", False)), "opcos": codes,
            "l1": [x.strip() for x in (getattr(u, "cm_l1", "") or "").split(",") if x.strip()]}


def user_dicts(db, settings):
    return [user_dict(db, settings, u) for u in db.scalars(select(AppUser).where(AppUser.is_active == True))]  # noqa: E712


def sync(settings, db, repo, a):
    return sync_core(repo, a, user_dicts(db, settings), send_email)
