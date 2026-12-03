import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.enums import Role
from app.db.models import AuditLog, Department, DepartmentMember, Membership, User
from app.schemas.member import MemberDepartmentSummary, MemberOut
from app.services.platform_guard import assert_not_super_admin

ADMIN_MANAGEABLE = frozenset({Role.BUILDER, Role.REVIEWER, Role.VIEWER})
LAST_OWNER_MESSAGE = "A company must keep at least one Owner"

def can_manage(actor_role: Role, target_role: Role, new_role: Role | None = None) -> bool:
    if actor_role == Role.OWNER:
        return True
    if actor_role == Role.ADMIN:
        if target_role not in ADMIN_MANAGEABLE:
            return False
        return new_role is None or new_role in ADMIN_MANAGEABLE
    return False

def forbidden() -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, "Your role does not allow this action")

def _lock_owner_ids(db: Session, tenant_id: uuid.UUID) -> list[uuid.UUID]:
    """Lock the Owner rows so two concurrent requests cannot both remove the last Owner."""
    return list(
        db.scalars(
            select(Membership.user_id)
            .where(Membership.tenant_id == tenant_id, Membership.role == Role.OWNER)
            .order_by(Membership.id)
            .with_for_update()
        )
    )

def _get_membership(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> Membership:
    membership = db.scalar(
        select(Membership)
        .where(Membership.tenant_id == tenant_id, Membership.user_id == user_id)
        .with_for_update()
    )
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")
    return membership

def _member_query(tenant_id: uuid.UUID):
    return (
        select(
            Membership.user_id,
            User.email,
            User.full_name,
            Membership.role,
            Membership.created_at.label("joined_at"),
        )
        .join(User, User.id == Membership.user_id)
        .where(Membership.tenant_id == tenant_id)
    )

def _attach_departments(db: Session, tenant_id: uuid.UUID, members: list[MemberOut]) -> list[MemberOut]:
    if not members:
        return members
    dept_rows = db.execute(
        select(
            DepartmentMember.user_id,
            DepartmentMember.role.label("dept_role"),
            Department.id,
            Department.name,
            Department.code,
            Department.status,
        )
        .join(
            Department,
            (Department.id == DepartmentMember.department_id)
            & (Department.tenant_id == DepartmentMember.tenant_id),
        )
        .where(DepartmentMember.tenant_id == tenant_id)
        .order_by(Department.name.asc())
    ).all()

    tenant_role_by_user = {m.user_id: m.role for m in members}
    by_user: dict[uuid.UUID, list[MemberDepartmentSummary]] = {}
    for row in dept_rows:
        t_role = tenant_role_by_user.get(row.user_id, Role.VIEWER)
        eff_role = (
            t_role
            if t_role in (Role.OWNER, Role.ADMIN)
            else (Role(row.dept_role.value) if row.dept_role is not None else t_role)
        )
        by_user.setdefault(row.user_id, []).append(
            MemberDepartmentSummary(
                id=row.id,
                name=row.name,
                code=row.code,
                status=row.status.value if hasattr(row.status, "value") else str(row.status),
                role=row.dept_role,
                effective_role=eff_role,
            )
        )

    enriched: list[MemberOut] = []
    for m in members:
        depts = by_user.get(m.user_id, [])
        enriched.append(
            m.model_copy(
                update={
                    "departments": depts,
                    "assignment_status": "assigned" if depts else "unassigned",
                }
            )
        )
    return enriched


def list_members(db: Session, tenant_id: uuid.UUID) -> list[MemberOut]:
    rows = db.execute(_member_query(tenant_id).order_by(Membership.created_at, User.email))
    base = [MemberOut(**row._mapping) for row in rows]
    return _attach_departments(db, tenant_id, base)


def _load_member(db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> MemberOut:
    row = db.execute(_member_query(tenant_id).where(Membership.user_id == user_id)).one()
    return _attach_departments(db, tenant_id, [MemberOut(**row._mapping)])[0]

def change_role(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: Role,
    target_id: uuid.UUID,
    new_role: Role,
) -> MemberOut:
    assert_not_super_admin(db, user_id=target_id)
    owners = _lock_owner_ids(db, tenant_id)
    membership = _get_membership(db, tenant_id, target_id)
    if not can_manage(actor_role, membership.role, new_role):
        raise forbidden()
    if membership.role == new_role:
        return _load_member(db, tenant_id, target_id)
    if membership.role == Role.OWNER and len(owners) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, LAST_OWNER_MESSAGE)

    old_role = membership.role
    membership.role = new_role
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor_id,
            action="member.role_changed",
            entity_type="membership",
            entity_id=str(target_id),
            details={"user_id": str(target_id), "old": old_role.value, "new": new_role.value},
        )
    )
    db.flush()
    return _load_member(db, tenant_id, target_id)

def remove_member(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_role: Role,
    target_id: uuid.UUID,
) -> None:
    assert_not_super_admin(db, user_id=target_id)
    owners = _lock_owner_ids(db, tenant_id)
    membership = _get_membership(db, tenant_id, target_id)
    is_self = target_id == actor_id
    if not is_self and not can_manage(actor_role, membership.role):
        raise forbidden()
    if membership.role == Role.OWNER and len(owners) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, LAST_OWNER_MESSAGE)

    role = membership.role
    db.query(DepartmentMember).filter(
        DepartmentMember.tenant_id == tenant_id,
        DepartmentMember.user_id == target_id,
    ).delete(synchronize_session=False)
    db.delete(membership)
    db.add(
        AuditLog(
            tenant_id=tenant_id,
            actor_user_id=actor_id,
            action="member.left" if is_self else "member.removed",
            entity_type="membership",
            entity_id=str(target_id),
            details={"user_id": str(target_id), "role": role.value},
        )
    )
    db.flush()
