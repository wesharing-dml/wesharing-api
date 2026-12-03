"""Confirmed facts only. Original reviews, documents and images stay in their source stores."""
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import BaseModel


class OperatingCase(BaseModel):
    __tablename__ = "operating_cases"
    event_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    space_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class OperatingCaseRevision(BaseModel):
    __tablename__ = "operating_case_revisions"
    event_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    __table_args__ = (UniqueConstraint("event_id", "revision"),)


class OperatingEvaluation(BaseModel):
    __tablename__ = "operating_evaluations"
    event_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    __table_args__ = (UniqueConstraint("event_id", "fingerprint"),)


class OperatingRuleProposal(BaseModel):
    __tablename__ = "operating_rule_proposals"
    proposal_id: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    apind_proposal_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    space_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    group_key: Mapped[str] = mapped_column(String(64), nullable=False)
    baseline_revision_id: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN")
    items: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    evidence_version: Mapped[str] = mapped_column(String(64), nullable=False)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    __table_args__ = (Index("uq_operating_rule_proposals_apind_proposal_id", "apind_proposal_id", unique=True),
                     Index("uq_operating_open_group", "space_id", "group_key", unique=True,
                           postgresql_where=text("status = 'OPEN'")),)


class OperatingDecision(BaseModel):
    __tablename__ = "operating_decisions"
    space_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    proposal_id: Mapped[str] = mapped_column(String(60), nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # Only IDs mark consumed opinions; no raw evidence is copied into a decision.
    consumed_opinions: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    __table_args__ = (UniqueConstraint("space_id", "user_id", "request_id"),)


class OperatingFoodNotice(BaseModel):
    __tablename__ = "operating_food_notices"
    space_id: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    history_id: Mapped[int] = mapped_column(Integer, nullable=False)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    acknowledged_by: Mapped[int | None] = mapped_column(Integer, nullable=True)


class OperatingOutbox(BaseModel):
    __tablename__ = "operating_outbox"
    action_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
