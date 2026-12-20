"""Node management endpoints."""

import uuid as uuidlib

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from mailguardian.api.deps import SessionDep
from mailguardian.models import Node
from mailguardian.schemas.node import NodeCreate, NodeRead

router = APIRouter(prefix="/nodes", tags=["nodes"])


async def _get_node_or_404(session: SessionDep, node_uuid: uuidlib.UUID) -> Node:
    node = (
        await session.exec(select(Node).where(Node.uuid == node_uuid))
    ).first()
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Node not found"
        )
    return node


@router.get("", response_model=list[NodeRead])
async def list_nodes(session: SessionDep) -> list[Node]:
    """List all registered nodes."""
    result = await session.exec(select(Node).order_by(Node.id))  # type: ignore[attr-defined]
    return list(result.all())


@router.post(
    "",
    response_model=NodeRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_node(payload: NodeCreate, session: SessionDep) -> Node:
    """Register a new node."""
    existing = (
        await session.exec(select(Node).where(Node.hostname == payload.hostname))
    ).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A node with this hostname already exists",
        )

    node = Node(**payload.model_dump())
    session.add(node)
    await session.commit()
    await session.refresh(node)
    return node


@router.get("/{node_uuid}", response_model=NodeRead)
async def get_node(node_uuid: uuidlib.UUID, session: SessionDep) -> Node:
    """Fetch a single node by its uuid."""
    return await _get_node_or_404(session, node_uuid)
