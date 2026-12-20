from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.learning import StudentInteraction, UserSkillState
    from app.models.planning import Reflection, StrategyExperiment, StudyTask
    from app.models.rag import StudyMaterial


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    profile: Mapped[Optional["LearnerProfile"]] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    skill_states: Mapped[list["UserSkillState"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    interactions: Mapped[list["StudentInteraction"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    study_tasks: Mapped[list["StudyTask"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    strategy_experiments: Mapped[list["StrategyExperiment"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    reflections: Mapped[list["Reflection"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    study_materials: Mapped[list["StudyMaterial"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class LearnerProfile(Base):
    __tablename__ = "learner_profiles"
    __table_args__ = (
        CheckConstraint("current_cycle_stage >= 1 AND current_cycle_stage <= 6", name="cycle_stage_range"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    current_study: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    goals: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    comfortable_subjects: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    hard_topics: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    stuck_reaction: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    difficulty_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    preferred_format: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    daily_study_hours: Mapped[float] = mapped_column(Float, default=1.5, nullable=False)
    schedule_preference: Mapped[str] = mapped_column(String(64), default="flexible", nullable=False)
    planning_barriers: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    academic_baseline: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    current_cycle_stage: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="profile")
