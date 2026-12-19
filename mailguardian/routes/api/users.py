import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from sqlmodel import Session, delete, select

from mailguardian.app.auth.utils import (
    hash_password,
    validate_new_password,
    verify_password,
)
from mailguardian.app.dependencies import (
    get_current_user,
    get_database_session,
    oauth2_scheme,
    requires_app_admin,
)
from mailguardian.app.http.pagination import paginate
from mailguardian.app.models.domain import Domain
from mailguardian.app.models.user import User, UserSession
from mailguardian.app.schemas.audit_log import AuditAction
from mailguardian.app.schemas.pagination import PaginatedResponse
from mailguardian.app.schemas.user import ChangePassword, UserCreation
from mailguardian.app.schemas.user import User as UserSchema
from mailguardian.app.utils.audit import audit_interaction

router = APIRouter(
    prefix='/users',
    dependencies=[Depends(oauth2_scheme), Depends(requires_app_admin)],
    tags=['Users']
)

# TODO: Find a way to more centrally define what is accessible
# For the initial implementation we will perform that logic in the routes directly,
# since the CLI tools are only used by admins


@router.get('', summary='List all users', description='Returns a list of all users in the system')
async def index(q: Annotated[str, Query()] = '', page: Annotated[int, Query(ge=1)] = 1, per_page: Annotated[int, Query(ge=0)] = 20) -> PaginatedResponse[User]:
    query = select(User)
    if q:
        query = query.where(User.email.contains(q))
    return await paginate(query=query, page=page, per_page=per_page)


@router.post('', summary='Create a new user', description='Creates a new user in the system')
async def store(db: Annotated[Session, Depends(get_database_session)], user: UserCreation) -> User:
    validate_new_password(plain_password=user.passwd)
    res: User = User.model_validate(user, update={'password': hash_password(password=user.passwd)})
    db.add(res)
    db.commit()
    db.refresh(res)

    return res


@router.get('/{id}', summary='Output the details of a specific user', description='Using the UUID of a given user, the details of this is returned')
async def show(db: Annotated[Session, Depends(get_database_session)], id: uuid.UUID) -> User:
    res: User = db.exec(select(User).where(User.uuid == id)).first()
    if not res:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
        )
    return res


@router.put('/{id}', summary='Update a user', description='Updates the full user record in the system')
async def update(db: Annotated[Session, Depends(get_database_session)], id: uuid.UUID, user: UserSchema) -> User:
    res: User = db.exec(select(User).where(User.uuid == id)).first()
    if not res:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
        )
    user_data: dict[str, Any] = user.model_dump()
    res.sqlmodel_update(user_data)
    db.add(res)
    db.commit()
    db.refresh(res)

    return res


@router.patch('/{id}', summary='Partial update of a user', description='Updates the provided fields on a user')
async def partial_update(db: Annotated[Session, Depends(get_database_session)], id: uuid.UUID, user: UserSchema) -> User:
    res: User = db.exec(select(User).where(User.uuid == id)).first()
    if not res:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
        )
    user_data: dict[str, Any] = user.model_dump(exclude_unset=True)
    res.sqlmodel_update(user_data)
    db.add(res)
    db.commit()
    db.refresh(res)

    return res


@router.post('/{id}/password/change', summary='Change the password of the user', description='Changes the password of the selected user')
async def change_password(db: Annotated[Session, Depends(get_database_session)], request: Request, authenticated_user: Annotated[User, Depends(get_current_user)], id: uuid.UUID, data: ChangePassword) -> None:
    if not data.password == data.confirm_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Entered passwords do not match. Please ensure that they match and try again')

    res: User = db.exec(select(User).where(User.uuid == id)).first()
    try:
        validate_new_password(data.password)
    except ValueError as exc:
        raise RequestValidationError(errors=[
            {
                'loc': [
                    'body',
                    'password'
                ],
                'msg': str(exc),
                'type': 'ValueError'
            }
        ])

    new_password: str = hash_password(data.password)
    if new_password == res.password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='You cannot set your current password as the new one')

    res.password = new_password

    db.add(res)

    audit_interaction(
        action=AuditAction.DELETE,
        model=User.__name__,
        res_id=res.id,
        actor_id=authenticated_user.id,
        request=request,
        message=f'{authenticated_user.email} changed the password for {res.email}({id})'
    )

    if data.terminate_sessions:
        db.exec(delete(UserSession).where(UserSession.user_id == id))

    db.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete('/{id}', response_model=User, summary='Delete a user', description='Deletes a user from the system, after which we will no longer process data for it')
async def destroy(db: Annotated[Session, Depends(get_database_session)], id: uuid.UUID) -> None:
    res: User = db.exec(select(User).where(User.uuid == id)).first()
    if not res:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
        )
    db.delete(res)
    db.commit()


@router.get('/{id}/domains', summary='List the users domains', description='Lists the domains that this user can manage')
async def show_domains(db: Annotated[Session, Depends(get_database_session)], id: uuid.UUID) -> list[Domain]:
    res: User = db.exec(select(User).where(User.uuid == id)).first()
    if not res:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
        )
    return res.domains


@router.post('/{id}/domains/{domain_uuid}', response_model=User, summary='Add a domain to a user', description='Adds the link between the user and the domain, which results in the user being able to manage it')
async def add_domain(db: Annotated[Session, Depends(get_database_session)], id: uuid.UUID, domain_uuid: uuid.UUID) -> list[Domain]:
    res: User = db.exec(select(User).where(User.uuid == id)).first()
    if not res:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
        )
    domain: Domain = db.exec(select(Domain).where(Domain.uuid == domain_uuid)).first()
    if not domain:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
        )
    res.domains.append(domain)
    db.add(res)
    db.commit()
    db.refresh(res)
    return res.domains


@router.delete('/{id}/domains/{domain_uuid}', response_model=User, summary='Delete a domain from a user', description='Deletes the link between the user and the domain, which results in the user no longer being able to manage it')
async def destroy_domain(db: Annotated[Session, Depends(get_database_session)], id: uuid.UUID, domain_uuid: uuid.UUID) -> None:
    res: User = db.exec(select(User).where(User.uuid == id)).first()
    if not res:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
        )
    domain: Domain = db.exec(select(Domain).where(Domain.uuid == domain_uuid)).first()
    if not domain:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
        )
    res.domains.remove(domain)
    db.add(res)
    db.commit()
