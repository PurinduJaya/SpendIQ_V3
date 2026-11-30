"""Administrator tool. Creates (or resets) an Administrator without putting a password in any file or shell history.
Usage:  python -m app.manage someone@company.com        (asks for the password)"""
import argparse
import getpass
import os
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from .config import Settings
from .db import Base, make_engine
from .models import AppUser, OpCo, UserOpCoAccess
from .security import hash_password


def seed_demo_users(db, pw):
    """Demonstration accounts: one steward and one reviewer for Qatar, a Kuwait steward, and a group-level steward."""
    for email, name, role, ops in (("steward.qat@demo.local", "Qatar data steward", "OpCoDataSteward", ["QAT"]), ("reviewer.qat@demo.local", "Qatar data reviewer", "OpCoDataReviewer", ["QAT"]),
                                   ("steward.kwt@demo.local", "Kuwait data steward", "OpCoDataSteward", ["KWT"]), ("steward.group@demo.local", "Group data steward", "OpCoDataSteward", ["ALL"])):
        if not db.scalar(select(AppUser).where(AppUser.email == email)):
            u = AppUser(email=email, display_name=name, role=role, password_hash=hash_password(pw))
            db.add(u)
            db.flush()
            for c in ops:
                o = db.scalar(select(OpCo).where(OpCo.code == c)) or OpCo(code=c, name=c)
                db.add(o)
                db.flush()
                db.add(UserOpCoAccess(user_id=u.id, opco_id=o.id))
    db.commit()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("email")
    ap.add_argument("--name", default="Administrator")
    a = ap.parse_args()
    pw = os.getenv("ADMIN_PASSWORD") or getpass.getpass("Password (10+ characters): ")
    if len(pw) < 10:
        raise SystemExit("Password must be at least 10 characters")
    eng = make_engine(Settings().database_url)
    Base.metadata.create_all(eng)
    with sessionmaker(eng)() as db:
        em = a.email.strip().lower()
        u = db.scalar(select(AppUser).where(AppUser.email == em))
        if u:
            u.password_hash, u.role, u.is_active = hash_password(pw), "Administrator", True
        else:
            db.add(AppUser(email=em, display_name=a.name, role="Administrator", password_hash=hash_password(pw)))
        db.commit()
    print("Administrator ready:", em)


if __name__ == "__main__":
    main()
