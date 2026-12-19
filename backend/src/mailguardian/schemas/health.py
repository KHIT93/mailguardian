"""Health response schema."""

from pydantic import BaseModel


class Health(BaseModel):
    """Service health report."""

    status: str
    version: str
