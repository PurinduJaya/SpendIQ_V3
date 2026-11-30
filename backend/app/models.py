from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base

ROLES = ("Administrator", "OpCoDataSteward", "OpCoDataReviewer")  # steward: everything except administration; reviewer: same but cannot load data


def now():
    return datetime.now(timezone.utc)


class OpCo(Base):
    __tablename__ = "opco"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    country: Mapped[Optional[str]] = mapped_column(String(100))
    local_currency: Mapped[Optional[str]] = mapped_column(String(3))


class AppUser(Base):
    __tablename__ = "app_user"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(30))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    password_hash: Mapped[Optional[str]] = mapped_column(String(255))
    is_category_manager: Mapped[bool] = mapped_column(Boolean, default=False)  # approves AI-enriched data for their OpCos (ALL = Group category manager)
    cm_l1: Mapped[Optional[str]] = mapped_column(String(500))  # comma-separated L1 categories; blank = all


class OrgUnit(Base):  # Ooredoo (group) > operating entities
    __tablename__ = "org_unit"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    level: Mapped[str] = mapped_column(String(10))  # group | opco
    parent_code: Mapped[Optional[str]] = mapped_column(String(20))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class ErpSource(Base):  # an ERP (e.g. on-premises Oracle) allowed to push data for specific OpCos
    __tablename__ = "erp_source"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    system_type: Mapped[str] = mapped_column(String(100), default="standard")  # standard | sap_s4hana | oracle_ebs | oracle_fusion
    opco_codes: Mapped[str] = mapped_column(String(500))
    opco_map: Mapped[Optional[str]] = mapped_column(String(2000))  # JSON: ERP company code / org id -> OpCo code
    field_map: Mapped[Optional[str]] = mapped_column(String(2000))  # JSON: overrides of the adapter field names
    api_key_hash: Mapped[str] = mapped_column(String(64))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_load_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class UserOpCoAccess(Base):
    __tablename__ = "user_opco_access"
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id"), primary_key=True)
    opco_id: Mapped[int] = mapped_column(ForeignKey("opco.id"), primary_key=True)


class Upload(Base):  # versioned dataset registry; used from Phase 2
    __tablename__ = "upload"
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_type: Mapped[str] = mapped_column(String(50), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="uploaded")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)  # demo data must be flagged
    row_count: Mapped[Optional[int]] = mapped_column(Integer)
    error_summary: Mapped[Optional[dict]] = mapped_column(JSON)
    uploaded_by: Mapped[Optional[str]] = mapped_column(String(255))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ProcessingJob(Base):
    __tablename__ = "processing_job"
    id: Mapped[int] = mapped_column(primary_key=True)
    upload_id: Mapped[Optional[int]] = mapped_column(ForeignKey("upload.id"))
    stage: Mapped[str] = mapped_column(String(40))  # raw|dq|standardize|enrich|classify|match|analytics
    status: Mapped[str] = mapped_column(String(20), default="queued")
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    detail: Mapped[Optional[dict]] = mapped_column(JSON)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    actor_email: Mapped[str] = mapped_column(String(255))
    action: Mapped[str] = mapped_column(String(60))
    entity_type: Mapped[str] = mapped_column(String(60))
    entity_id: Mapped[Optional[str]] = mapped_column(String(100))
    before: Mapped[Optional[dict]] = mapped_column(JSON)
    after: Mapped[Optional[dict]] = mapped_column(JSON)


class BusinessRule(Base):  # classification/addressability/matching rules live in data, not code
    __tablename__ = "business_rule"
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_type: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(200))
    definition: Mapped[dict] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ConfigEntry(Base):
    __tablename__ = "config_entry"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_by: Mapped[Optional[str]] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
