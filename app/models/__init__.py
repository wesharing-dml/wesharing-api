from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from sqlalchemy import String, Text, JSON, Boolean, event
from sqlalchemy.dialects.postgresql import JSONB


from sqlalchemy import DateTime, BigInteger, func, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, declarative_mixin, mapped_column, Mapped
from sqlalchemy.ext.compiler import compiles

from datetime import datetime


class Base(DeclarativeBase):
    pass


def _normalize_null_like_value(value):
    """입력 payload의 'null'/'\"null\"' 문자열을 None으로 정규화한다."""
    if isinstance(value, str):
        stripped = value.strip()
        lowered = stripped.lower()
        if lowered == "null" or stripped == '"null"':
            return None
        return value
    if isinstance(value, list):
        return [_normalize_null_like_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _normalize_null_like_value(item) for key, item in value.items()}
    return value


def _normalize_target_null_like_values(target) -> None:
    table = getattr(target, "__table__", None)
    if table is None:
        return

    for column in table.columns:
        key = column.key
        if not hasattr(target, key):
            continue
        value = getattr(target, key)

        if isinstance(column.type, (JSON, JSONB)):
            normalized = _normalize_null_like_value(value)
            if normalized != value:
                setattr(target, key, normalized)
            continue

        if isinstance(column.type, (String, Text)) and isinstance(value, str):
            normalized = _normalize_null_like_value(value)
            if normalized is None:
                setattr(target, key, None)


@declarative_mixin
class BaseModel(Base):
    def to_dict(self):
        return {field.name: getattr(self, field.name) for field in self.__table__.c}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, sort_order=-4, comment="ID")
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        sort_order=-3,
        comment="생성 시각",
        default=datetime.utcnow,
        server_default=func.now(),
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        sort_order=-2,
        comment="수정 시각",
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        server_default=func.now(),
        server_onupdate=func.now(),
    )
    deleted_at: Mapped[datetime] = mapped_column(DateTime, nullable=True, sort_order=-1, comment="삭제 시각", index=True)

    __abstract__ = True
    __table_args__ = {"mysql_engine": "InnoDB"}
    __mapper_args__ = {"always_refresh": True}


@event.listens_for(BaseModel, "before_insert", propagate=True)
def _set_timestamps_before_insert(mapper, connection, target) -> None:  # noqa: ARG001
    """DB 기본값 누락 환경에서도 created_at/updated_at을 항상 보장한다."""
    _normalize_target_null_like_values(target)
    now = datetime.utcnow()
    if getattr(target, "created_at", None) is None:
        setattr(target, "created_at", now)
    if getattr(target, "updated_at", None) is None:
        setattr(target, "updated_at", now)


@event.listens_for(BaseModel, "before_update", propagate=True)
def _set_timestamp_before_update(mapper, connection, target) -> None:  # noqa: ARG001
    """모든 업데이트에서 updated_at을 서버 코드 기준으로 갱신한다."""
    _normalize_target_null_like_values(target)
    setattr(target, "updated_at", datetime.utcnow())
