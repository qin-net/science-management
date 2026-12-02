"""Keep a paper's BibTeX key independent of export order and later metadata edits."""

from itertools import groupby

import sqlalchemy as sa
from alembic import op

from researchos.citations import unique_keys

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("papers", sa.Column("citation_key", sa.String(96)))
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT id, project_id, title, authors, year FROM papers "
            "WHERE title IS NOT NULL ORDER BY project_id, created_at DESC, id"
        )
    )
    for _, group in groupby(rows, key=lambda r: r.project_id):
        papers = [paper for paper in group if paper.title.strip()]
        if papers:
            conn.execute(
                sa.text("UPDATE papers SET citation_key = :key WHERE id = :id"),
                [
                    {"key": key, "id": paper.id}
                    for paper, key in zip(papers, unique_keys(papers), strict=True)
                ],
            )
    op.create_index(
        "uq_papers_project_citation_key", "papers", ["project_id", "citation_key"], unique=True
    )


def downgrade() -> None:
    op.drop_index("uq_papers_project_citation_key", table_name="papers")
    op.drop_column("papers", "citation_key")
