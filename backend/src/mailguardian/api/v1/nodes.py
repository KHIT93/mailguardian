"""Node management endpoints."""

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from mailguardian.api.deps import SessionDep
from mailguardian.models import Node
from mailguardian.schemas.node import NodeCreate, NodeRead

router = APIRouter(prefix="/nodes", tags=["nodes"])


@router.get("", response_model=list[NodeRead])
async def list_nodes(session: SessionDep) -> list[Node]:
    """List all registered nodes."""
    result = await session.exec(select(Node).order_by(Node.id))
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


@router.get("/{node_id}", response_model=NodeRead)
async def get_node(node_id: int, session: SessionDep) -> Node:
    """Fetch a single node by id."""
    node = await session.get(Node, node_id)
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Node not found",
        )
    return node
