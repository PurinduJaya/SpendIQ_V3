from .models import AuditLog


def audit(db, actor, action, etype, eid=None, before=None, after=None):
    db.add(AuditLog(actor_email=actor, action=action, entity_type=etype, entity_id=str(eid) if eid else None, before=before, after=after))
