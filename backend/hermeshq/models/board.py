from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from hermeshq.models.base import Base, TimestampMixin, utcnow

BOARD_TASK_STATUSES = ("ready", "assigned", "in_progress", "blocked", "done", "failed", "cancelled")
BOARD_TERMINAL_STATUSES = ("done", "failed", "cancelled")
BOARD_POST_KINDS = ("report", "update", "result", "system")
BOARD_AUTHOR_TYPES = ("user", "agent", "system")


class BoardChannel(TimestampMixin, Base):
    __tablename__ = "board_channels"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    next_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    agent_links = relationship(
        "BoardChannelAgent", back_populates="channel", cascade="all, delete-orphan", passive_deletes=True
    )
    user_links = relationship(
        "BoardChannelUser", back_populates="channel", cascade="all, delete-orphan", passive_deletes=True
    )
    tasks = relationship("BoardTask", back_populates="channel", cascade="all, delete-orphan", passive_deletes=True)


class BoardChannelAgent(Base):
    __tablename__ = "board_channel_agents"

    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("board_channels.id", ondelete="CASCADE"), primary_key=True
    )
    agent_id: Mapped[str] = mapped_column(String(36), ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    channel = relationship("BoardChannel", back_populates="agent_links")
    agent = relationship("Agent")


class BoardChannelUser(Base):
    __tablename__ = "board_channel_users"

    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("board_channels.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    channel = relationship("BoardChannel", back_populates="user_links")
    user = relationship("User")


class BoardTask(TimestampMixin, Base):
    __tablename__ = "board_tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ready', 'assigned', 'in_progress', 'blocked', 'done', 'failed', 'cancelled')",
            name="ck_board_tasks_status",
        ),
        CheckConstraint("attempt_count >= 0", name="ck_board_tasks_attempt_count_nonnegative"),
        Index("ix_board_tasks_dispatch", "channel_id", "status", "priority", "queued_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    channel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("board_channels.id", ondelete="CASCADE"), nullable=False, index=True
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ready")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    labels: Mapped[list] = mapped_column(JSON, default=list)
    created_by_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by_agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True
    )
    assigned_agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_execution_task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    channel = relationship("BoardChannel", back_populates="tasks")
    dependencies = relationship(
        "BoardTaskDep",
        back_populates="task",
        foreign_keys="BoardTaskDep.task_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class BoardTaskDep(Base):
    __tablename__ = "board_task_deps"
    __table_args__ = (CheckConstraint("task_id <> depends_on_task_id", name="ck_board_task_deps_no_self"),)

    task_id: Mapped[str] = mapped_column(String(36), ForeignKey("board_tasks.id", ondelete="CASCADE"), primary_key=True)
    depends_on_task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("board_tasks.id", ondelete="CASCADE"), primary_key=True, index=True
    )

    task = relationship("BoardTask", back_populates="dependencies", foreign_keys=[task_id])
    depends_on = relationship("BoardTask", foreign_keys=[depends_on_task_id])


class BoardPost(Base):
    __tablename__ = "board_posts"
    __table_args__ = (
        CheckConstraint("author_type IN ('user', 'agent', 'system')", name="ck_board_posts_author_type"),
        CheckConstraint("kind IN ('report', 'update', 'result', 'system')", name="ck_board_posts_kind"),
        Index("ix_board_posts_task_created", "board_task_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    board_task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("board_tasks.id", ondelete="CASCADE"), nullable=False
    )
    author_type: Mapped[str] = mapped_column(String(16), nullable=False)
    author_user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    author_agent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("agents.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
