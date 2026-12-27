from app.core.exceptions import InsufficientPermission
from app.models import CompanyMember, Conversation, JobRecord
from app.schemas.enums import CompanyRoleEnum

ROLE_RANK: dict[str, int] = {
    CompanyRoleEnum.OWNER.value: 5,
    CompanyRoleEnum.ADMIN.value: 4,
    CompanyRoleEnum.HR_MANAGER.value: 3,
    CompanyRoleEnum.RECRUITER.value: 2,
    CompanyRoleEnum.VIEWER.value: 1,
}

_JOB_ADMIN_ROLES = {
    CompanyRoleEnum.OWNER.value,
    CompanyRoleEnum.ADMIN.value,
    CompanyRoleEnum.HR_MANAGER.value,
}


class PermissionService:
    """Centralized tenant isolation, record ownership, and RBAC escalation checks."""

    @staticmethod
    def _ensure_same_company(membership: CompanyMember, resource_company_id) -> None:
        if membership.company_id != resource_company_id:
            raise InsufficientPermission("Cross-company access denied.")

    @classmethod
    def ensure_can_read_job(cls, membership: CompanyMember, job: JobRecord) -> None:
        cls._ensure_same_company(membership, job.company_id)

    @classmethod
    def ensure_can_create_job(cls, membership: CompanyMember) -> None:
        if membership.role == CompanyRoleEnum.VIEWER.value:
            raise InsufficientPermission("Viewers cannot create jobs.")

    @classmethod
    def ensure_can_modify_job(cls, membership: CompanyMember, job: JobRecord) -> None:
        cls._ensure_same_company(membership, job.company_id)
        if membership.role in _JOB_ADMIN_ROLES:
            return
        if membership.role == CompanyRoleEnum.RECRUITER.value and job.created_by == membership.user_id:
            return
        raise InsufficientPermission("You can only modify jobs you created.")

    @classmethod
    def ensure_can_manage_conversation(cls, membership: CompanyMember, conversation: Conversation) -> None:
        cls._ensure_same_company(membership, conversation.company_id)
        if membership.role in _JOB_ADMIN_ROLES or conversation.user_id == membership.user_id:
            return
        raise InsufficientPermission("You do not have access to this conversation.")

    @staticmethod
    def ensure_can_manage_members(membership: CompanyMember) -> None:
        if membership.role not in _JOB_ADMIN_ROLES:
            raise InsufficientPermission("Only Owner, Admin, or HR Manager can manage workspace members.")

    @classmethod
    def ensure_can_assign_role(
        cls,
        actor: CompanyMember,
        target_role: CompanyRoleEnum,
        existing_target: CompanyMember | None = None,
        active_owner_count: int | None = None,
    ) -> None:
        cls.ensure_can_manage_members(actor)

        actor_rank = ROLE_RANK.get(actor.role, 0)
        target_rank = ROLE_RANK.get(target_role.value, 0)
        if target_rank > actor_rank:
            raise InsufficientPermission("Cannot assign a role higher than your own.")

        if existing_target is not None:
            cls._ensure_same_company(actor, existing_target.company_id)
            existing_rank = ROLE_RANK.get(existing_target.role, 0)
            if existing_rank > actor_rank:
                raise InsufficientPermission("Cannot modify a member with a higher role.")

            is_demoting_owner = (
                existing_target.role == CompanyRoleEnum.OWNER.value
                and target_role != CompanyRoleEnum.OWNER
            )
            if is_demoting_owner and active_owner_count is not None and active_owner_count <= 1:
                raise InsufficientPermission("Company must retain at least one active owner.")


permission_service = PermissionService()
