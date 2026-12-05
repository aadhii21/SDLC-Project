"""Independent web and mobile design tracks.

* workflow_runs.lane / triggered_by: one active run per feature x lane.
* figma_references.design_type / page_url / page_name: file URL and page URL
  stored separately, per design type.
* The former single "design" stage becomes "design_web" (its frames covered
  desktop/tablet/mobile; the web track is the closest successor). Runs that
  were paused inside the old "design" graph nodes cannot resume (those nodes
  no longer exist) and are marked superseded; the web design track can be
  continued from its latest version with Revise / Generate.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-05 10:00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_STAGE_COLUMNS = [("artifacts", "stage"), ("approval_requests", "stage"), ("workflow_stage_states", "stage"),
                  ("execution_logs", "stage"), ("workflow_runs", "start_stage"), ("workflow_runs", "current_stage")]


def upgrade() -> None:
    op.add_column("workflow_runs", sa.Column("lane", sa.String(length=32), server_default="main", nullable=False))
    op.add_column("workflow_runs", sa.Column("triggered_by", sa.String(length=128), nullable=True))
    op.create_index("ix_workflow_runs_lane", "workflow_runs", ["lane"])
    op.create_index("ix_workflow_runs_triggered_by", "workflow_runs", ["triggered_by"])

    op.add_column("figma_references", sa.Column("design_type", sa.String(length=16), nullable=True))
    op.add_column("figma_references", sa.Column("page_url", sa.String(length=500), nullable=True))
    op.add_column("figma_references", sa.Column("page_name", sa.String(length=300), nullable=True))
    op.create_index("ix_figma_references_design_type", "figma_references", ["design_type"])

    # Legacy single design stage -> web design track.
    op.execute("""UPDATE workflow_runs SET status = 'superseded', error = 'design stage split into web/mobile tracks'
                  WHERE status IN ('running', 'waiting')
                    AND (current_stage = 'design' OR waiting_on->>'stage' = 'design')""")
    for table, column in _STAGE_COLUMNS:
        op.execute(f"UPDATE {table} SET {column} = 'design_web' WHERE {column} = 'design'")
    op.execute("UPDATE workflow_runs SET lane = 'design_web' WHERE start_stage = 'design_web'")
    op.execute("UPDATE features SET current_stage = 'design_web' WHERE current_stage = 'design'")
    op.execute("UPDATE figma_references SET design_type = 'web', page_url = file_url WHERE design_type IS NULL")


def downgrade() -> None:
    op.execute("UPDATE features SET current_stage = 'design' WHERE current_stage IN ('design_web', 'design_mobile')")
    for table, column in _STAGE_COLUMNS:
        op.execute(f"UPDATE {table} SET {column} = 'design' WHERE {column} = 'design_web'")
    op.drop_index("ix_figma_references_design_type", table_name="figma_references")
    op.drop_column("figma_references", "page_name")
    op.drop_column("figma_references", "page_url")
    op.drop_column("figma_references", "design_type")
    op.drop_index("ix_workflow_runs_triggered_by", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_lane", table_name="workflow_runs")
    op.drop_column("workflow_runs", "triggered_by")
    op.drop_column("workflow_runs", "lane")
