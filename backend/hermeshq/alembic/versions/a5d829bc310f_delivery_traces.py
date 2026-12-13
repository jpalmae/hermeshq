import sqlalchemy as sa
from alembic import op

revision = "a5d829bc310f"
down_revision = "f2b3c4d5e6f7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "delivery_traces",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("agent_id", sa.String(36), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("recipient_user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("task_id", sa.String(36)),
        sa.Column("schedule_id", sa.String(36)),
        sa.Column("origin", sa.String(32)),
        sa.Column("destination", sa.String(400)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("events", sa.JSON(), nullable=False),
        sa.Column("failure", sa.String(32)),
    )
    op.create_index("ix_delivery_agent_created", "delivery_traces", ["agent_id", "created_at"])
    op.create_index("ix_delivery_task", "delivery_traces", ["task_id"])
    op.execute(
        """
        INSERT INTO delivery_traces
            (id, agent_id, recipient_user_id, task_id, schedule_id, origin, destination, created_at, events)
        SELECT n.id, n.agent_id, n.recipient_user_id, n.task_id, n.schedule_id, n.origin,
               coalesce(b.display_name, 'Chat') || ' · ' || k.label, n.created_at,
               CASE WHEN n.status='delivered' AND n.delivered_at IS NOT NULL
                    THEN json_build_object('ack', n.delivered_at) ELSE '{}'::json END
        FROM public_chat_notifications n
        JOIN public_chat_api_keys k ON k.id=n.api_key_id
        LEFT JOIN bot_channels b ON b.id=n.bot_channel_id
        """
    )


def downgrade() -> None:
    op.drop_table("delivery_traces")
