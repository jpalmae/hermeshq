from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2b3c4d5e6f7"
down_revision: str | Sequence[str] | None = "e1a2b3c4d5f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "board_channels",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("next_number", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "board_channel_agents",
        sa.Column(
            "channel_id", sa.String(36), sa.ForeignKey("board_channels.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "board_channel_users",
        sa.Column(
            "channel_id", sa.String(36), sa.ForeignKey("board_channels.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "board_tasks",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("channel_id", sa.String(36), sa.ForeignKey("board_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'ready'")),
        sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("5")),
        sa.Column("labels", sa.JSON(), nullable=False),
        sa.Column("created_by_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by_agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("assigned_agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_execution_task_id", sa.String(36), nullable=True),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("blocked_reason", sa.Text(), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('ready', 'assigned', 'in_progress', 'blocked', 'done', 'failed', 'cancelled')",
            name="ck_board_tasks_status",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_board_tasks_attempt_count_nonnegative"),
    )
    op.create_index("ix_board_tasks_channel_id", "board_tasks", ["channel_id"])
    op.create_index("ix_board_tasks_dispatch", "board_tasks", ["channel_id", "status", "priority", "queued_at"])
    op.create_table(
        "board_task_deps",
        sa.Column("task_id", sa.String(36), sa.ForeignKey("board_tasks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column(
            "depends_on_task_id",
            sa.String(36),
            sa.ForeignKey("board_tasks.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.CheckConstraint("task_id <> depends_on_task_id", name="ck_board_task_deps_no_self"),
    )
    op.create_index("ix_board_task_deps_depends_on_task_id", "board_task_deps", ["depends_on_task_id"])
    op.create_table(
        "board_posts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("board_task_id", sa.String(36), sa.ForeignKey("board_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("author_type", sa.String(16), nullable=False),
        sa.Column("author_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("author_agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("author_type IN ('user', 'agent', 'system')", name="ck_board_posts_author_type"),
        sa.CheckConstraint("kind IN ('report', 'update', 'result', 'system')", name="ck_board_posts_kind"),
    )
    op.create_index("ix_board_posts_task_created", "board_posts", ["board_task_id", "created_at"])


def downgrade() -> None:
    op.drop_table("board_posts")
    op.drop_table("board_task_deps")
    op.drop_index("ix_board_tasks_dispatch", table_name="board_tasks")
    op.drop_index("ix_board_tasks_channel_id", table_name="board_tasks")
    op.drop_table("board_tasks")
    op.drop_table("board_channel_users")
    op.drop_table("board_channel_agents")
    op.drop_table("board_channels")
