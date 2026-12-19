"""Database models (SQLModel).

Importing every model module here keeps ``SQLModel.metadata`` complete
for Alembic and test table creation.
"""

from mailguardian.models.node import Node

__all__ = ["Node"]
