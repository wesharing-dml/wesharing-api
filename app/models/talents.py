from typing import Optional
from sqlalchemy import String, Text
from sqlalchemy.orm import mapped_column, Mapped, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.models import BaseModel


class Talent(BaseModel):
    __tablename__ = "talents"

    custom_id: Mapped[str] = mapped_column(String, nullable=False, unique=True, index=True)
    talent_type: Mapped[str] = mapped_column(String, nullable=False)  # "talents" or "onet"

    category_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    name: Mapped[str] = mapped_column(String, nullable=False)

    surface_tags: Mapped[Optional[str]] = mapped_column(JSONB, nullable=True)
    essence_tags: Mapped[Optional[str]] = mapped_column(JSONB, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

# Define relationship after class definition
def _setup_talent_user_relationship():
    from app.models.user_talents import UserTalent
    Talent.users = relationship("User", secondary=UserTalent.__table__, back_populates="talents", overlaps="talent")

_setup_talent_user_relationship()

