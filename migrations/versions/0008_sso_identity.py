"""Allow legacy and SSO users to keep separate accounts with the same employee number."""
from alembic import op

revision = "0008_sso_identity"
down_revision = "0007_research_task_notices"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_index("ix_users_employee_no", table_name="users")
    op.create_index("ix_users_employee_no", "users", ["employee_no"], unique=False)


def downgrade():
    # Duplicate employee numbers must be resolved explicitly before downgrading.
    op.drop_index("ix_users_employee_no", table_name="users")
    op.create_index("ix_users_employee_no", "users", ["employee_no"], unique=True)
