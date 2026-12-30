"""Node management endpoints (GLOSSARY: Node, Primary, Agent).

Registering a node is the deliberate act that lets a machine join the
fleet (#240): the admin creates the row here (or through ``mgctl
nodes``), and the node's process refuses to run without it. The
node's own state — heartbeat stamp and snapshot — is written by the
``node.heartbeat`` task, not by these endpoints.

Dispatch (GLOSSARY: the console asking a node to do local work) is
uniform across the fleet, the primary included: queue actions and
forcing the policy re-render become ``node_commands`` rows the node's
``node.dispatch`` poll claims, runs and answers. The primary's own
instant path stays on the Dashboard endpoints (#232); nothing here
ever runs a command inline.
"""

import uuid as uuidlib

from fastapi import APIRouter, HTTPException, status
from sqlmodel import select

from mailguardian.api.deps import AdminUserDep, SessionDep
from mailguardian.audit import log_action
from mailguardian.models import Node, NodeCommand
from mailguardian.models.node_command import STATUS_PENDING
from mailguardian.schemas.node import (
    NodeCommandRead,
    NodeCreate,
    NodeQueuePage,
    NodeRead,
    NodeUpdate,
)
from mailguardian.services import system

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
async def list_nodes(
    _admin: AdminUserDep, session: SessionDep
) -> list[Node]:
    """List all registered nodes with their fleet state."""
    result = await session.exec(select(Node).order_by(Node.id))  # type: ignore[attr-defined]
    return list(result.all())


@router.post(
    "",
    response_model=NodeRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_node(
    payload: NodeCreate, admin: AdminUserDep, session: SessionDep
) -> Node:
    """Register a new node — the act that lets a machine join the fleet."""
    if payload.kind not in ("primary", "agent"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Node kind must be 'primary' or 'agent'",
        )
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
    await log_action(
        session,
        action="node.create",
        actor_id=admin.id,
        target_type="node",
        target_id=str(node.uuid),
        detail={"hostname": node.hostname, "kind": node.kind},
    )
    await session.commit()
    await session.refresh(node)
    return node


@router.get("/{node_uuid}", response_model=NodeRead)
async def get_node(
    node_uuid: uuidlib.UUID, _admin: AdminUserDep, session: SessionDep
) -> Node:
    """Fetch a single node by its uuid."""
    return await _get_node_or_404(session, node_uuid)


@router.patch("/{node_uuid}", response_model=NodeRead)
async def update_node(
    node_uuid: uuidlib.UUID,
    payload: NodeUpdate,
    admin: AdminUserDep,
    session: SessionDep,
) -> Node:
    """Update a node — enabling and disabling is the retire switch.

    A disabled node stops being dispatched to and stops raising
    offline notices; its agent process also refuses to start.
    """
    node = await _get_node_or_404(session, node_uuid)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Nothing to update",
        )
    for field, value in changes.items():
        setattr(node, field, value)
    session.add(node)
    await log_action(
        session,
        action="node.update",
        actor_id=admin.id,
        target_type="node",
        target_id=str(node.uuid),
        detail=changes,
    )
    await session.commit()
    await session.refresh(node)
    return node


@router.get("/{node_uuid}/queue")
async def node_queue(
    node_uuid: uuidlib.UUID, _admin: AdminUserDep, session: SessionDep
) -> NodeQueuePage:
    """The node's Postfix queue, from its latest heartbeat snapshot.

    As fresh as the node's last report — the same cadence the console's
    numbers already live at. The live instant path stays on the
    Dashboard for the primary's own queue (#232).
    """
    node = await _get_node_or_404(session, node_uuid)
    queue = dict(node.last_report.get("queue") or {})
    if not queue:
        return NodeQueuePage(available=False)
    return NodeQueuePage(
        available=True,
        as_of=node.last_seen_at,
        depth=int(queue.get("depth") or 0),
        entries=list(queue.get("entries") or []),
    )


async def _dispatch(
    session: SessionDep,
    admin: AdminUserDep,
    node: Node,
    command: str,
    payload: dict[str, object],
) -> NodeCommand:
    """Queue one command for a node; audit it; return the pending row."""
    if not node.enabled:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Node {node.hostname} is disabled",
        )
    row = NodeCommand(
        node_id=node.id,
        command=command,
        payload=dict(payload),
        status=STATUS_PENDING,
        requested_by=admin.id,
    )
    session.add(row)
    await session.flush()
    await log_action(
        session,
        action=f"node.{command}",
        actor_id=admin.id,
        target_type="node",
        target_id=str(node.uuid),
        detail={**payload, "command_uuid": str(row.uuid)},
    )
    await session.commit()
    await session.refresh(row)
    return row


@router.post(
    "/{node_uuid}/queue/{queue_id}/{action}",
    response_model=NodeCommandRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def dispatch_queue_action(
    node_uuid: uuidlib.UUID,
    queue_id: str,
    action: str,
    admin: AdminUserDep,
    session: SessionDep,
) -> NodeCommand:
    """Act on one queued message on a node: delete, hold, release, requeue.

    Dispatched, not executed here: the node's poll claims the command,
    runs postsuper locally, and records the outcome on the row.
    """
    node = await _get_node_or_404(session, node_uuid)
    if action not in system.QUEUE_ACTIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown queue action: {action}",
        )
    if not system.QUEUE_ID_PATTERN.match(queue_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Malformed queue id",
        )
    return await _dispatch(
        session, admin, node, f"queue.{action}", {"queue_id": queue_id}
    )


@router.post(
    "/{node_uuid}/policy-sync",
    response_model=NodeCommandRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def dispatch_policy_sync(
    node_uuid: uuidlib.UUID, admin: AdminUserDep, session: SessionDep
) -> NodeCommand:
    """Ask a node to re-render the live policy maps.

    The same renderer the primary's policy.sync job runs, executed by
    the node against the fleet's shared Redis.
    """
    node = await _get_node_or_404(session, node_uuid)
    return await _dispatch(session, admin, node, "policy.sync", {})


@router.get("/{node_uuid}/commands", response_model=list[NodeCommandRead])
async def list_node_commands(
    node_uuid: uuidlib.UUID,
    _admin: AdminUserDep,
    session: SessionDep,
    limit: int = 50,
) -> list[NodeCommand]:
    """The node's recent dispatched commands and how they ended."""
    node = await _get_node_or_404(session, node_uuid)
    result = await session.exec(
        select(NodeCommand)
        .where(NodeCommand.node_id == node.id)
        .order_by(NodeCommand.id.desc())  # type: ignore[attr-defined]
        .limit(min(max(limit, 1), 200))
    )
    return list(result.all())
