from typing import List, Optional, Dict

from locker_server.core.entities.cipher.cipher import Cipher
from locker_server.core.entities.member.team_member import TeamMember
from locker_server.core.entities.user.user import User
from locker_server.core.exceptions.cipher_exception import FolderDoesNotExistException, CipherMaximumReachedException, \
    CipherDoesNotExistException, CipherRevisionConflictException
from locker_server.core.exceptions.collection_exception import CollectionDoesNotExistException, \
    CollectionCannotRemoveException, CollectionCannotAddException
from locker_server.core.exceptions.team_exception import TeamDoesNotExistException, TeamLockedException
from locker_server.core.exceptions.team_member_exception import OnlyAllowOwnerUpdateException
from locker_server.core.repositories.cipher_repository import CipherRepository
from locker_server.core.repositories.folder_repository import FolderRepository
from locker_server.core.repositories.team_member_repository import TeamMemberRepository
from locker_server.core.repositories.team_repository import TeamRepository
from locker_server.core.repositories.user_plan_repository import UserPlanRepository
from locker_server.shared.constants.ciphers import CIPHER_TYPE_TOTP, CIPHER_TYPE_MASTER_PASSWORD
from locker_server.shared.constants.members import *
from locker_server.shared.utils.app import diff_list
from locker_server.shared.utils.pq_keys import revision_date_is_before


class CipherService:
    """
    This class represents Use Cases related Cipher
    """

    def __init__(self, cipher_repository: CipherRepository,
                 folder_repository: FolderRepository,
                 team_repository: TeamRepository,
                 team_member_repository: TeamMemberRepository,
                 user_plan_repository: UserPlanRepository):
        self.cipher_repository = cipher_repository
        self.folder_repository = folder_repository
        self.team_repository = team_repository
        self.team_member_repository = team_member_repository
        self.user_plan_repository = user_plan_repository

    def _validate_folder(self, user_id: int, folder_id: str) -> str:
        if folder_id:
            if not self.cipher_repository.get_user_folder(folder_id=folder_id, user_id=user_id):
                raise FolderDoesNotExistException
        return folder_id

    def _validated_team(self, user: User, data, view_action: str, specific_validate_collections_func: str = None):
        organization_id = data.get("organization_id") or data.get("organizationId")
        collection_ids = data.get("collection_ids", []) or data.get("collectionIds", [])
        # Check the permission in the organization_id
        allow_roles = [MEMBER_ROLE_OWNER]
        if view_action in ["update", "create"]:
            allow_roles.append(MEMBER_ROLE_ADMIN)
        if organization_id:
            team_member = self.team_member_repository.get_user_team_member(
                user_id=user.user_id, team_id=organization_id
            )
            # A pending member (invited, or accepted but not confirmed by the owner) can not write to the team
            if not team_member or team_member.status != PM_MEMBER_STATUS_CONFIRMED:
                raise TeamDoesNotExistException
            if team_member.role.name not in allow_roles:
                group_member_roles = self.team_member_repository.list_group_member_roles(team_member=team_member)
                is_allowed = any(role_id in allow_roles for role_id in group_member_roles)
                if not is_allowed:
                    raise TeamDoesNotExistException
            # Get team object and check team is locked?
            team_obj = team_member.team
            if not team_obj.key:
                raise TeamDoesNotExistException
            if team_obj.locked:
                raise TeamLockedException
            data["team"] = team_obj
            if specific_validate_collections_func == "validate_update_collections":
                validate_collection_ids = self._validate_update_collections(
                    team_member=team_member, collection_ids=collection_ids
                )
            else:
                validate_collection_ids = self._validate_collections(
                    team_member=team_member, collection_ids=collection_ids
                )
            data["collectionIds"] = validate_collection_ids
            data["collection_ids"] = validate_collection_ids
        else:
            data["organizationId"] = None
            data["collectionIds"] = []
            data["collection_ids"] = []
            data["team"] = None
        return data

    def _validate_collections(self, team_member: TeamMember, collection_ids: List[str]):
        team_obj = team_member.team
        role_id = team_member.role.name
        if not collection_ids:
            default_collection = self.team_repository.get_default_collection(team_id=team_obj.team_id)
            if not default_collection:
                raise TeamDoesNotExistException
            return [default_collection.collection_id]
        else:
            if role_id in [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN]:
                team_collections_ids = self.team_repository.list_team_collection_ids(team_id=team_obj.team_id)
            else:
                team_collections_ids = self.team_member_repository.list_member_collection_ids(
                    team_member_id=team_member.team_member_id
                )
            for collection_id in collection_ids:
                if collection_id not in list(team_collections_ids):
                    raise CollectionDoesNotExistException(collection_id=collection_id)

            return list(set(collection_ids))

    def _validate_update_collections(self, team_member: TeamMember, collection_ids: List[str]):
        team_obj = team_member.team
        if not collection_ids:
            default_collection = self.team_repository.get_default_collection(team_id=team_obj.team_id)
            if not default_collection:
                return []
            return [default_collection.collection_id]
        else:
            team_collections_ids = self.team_repository.list_team_collection_ids(team_id=team_obj.team_id)
            for collection_id in collection_ids:
                if collection_id not in list(team_collections_ids):
                    raise CollectionDoesNotExistException(collection_id=collection_id)
            return list(set(collection_ids))

    def _validated_plan(self, user: User, data):
        # 12 Feb, 2025: Only check total items
        cipher_type = data.get("type")
        params = {}
        if cipher_type == CIPHER_TYPE_TOTP:
            allow = cipher_type
            params.update({"type": cipher_type})
        elif cipher_type == CIPHER_TYPE_MASTER_PASSWORD:
            allow = cipher_type
            params.update({"type": cipher_type})
        else:
            allow = "limit_total"
            params.update({"exclude_types": [CIPHER_TYPE_TOTP, CIPHER_TYPE_MASTER_PASSWORD]})

        existed_ciphers_count = self.cipher_repository.count_ciphers_created_by_user(
            user_id=user.user_id, **params
        )
        allow_cipher_type = self.user_plan_repository.get_max_allow_cipher_type(user=user)
        if allow_cipher_type.get(allow) and existed_ciphers_count >= allow_cipher_type.get(allow):
            raise CipherMaximumReachedException
        return data

        # cipher_type = data.get("type")
        # # Get limit cipher type from personal and team plans
        # allow_cipher_type = self.user_plan_repository.get_max_allow_cipher_type(user=user)
        # existed_ciphers_count = self.cipher_repository.count_ciphers_created_by_user(
        #     user_id=user.user_id, **{"type": cipher_type}
        # )
        # if allow_cipher_type.get(cipher_type) and existed_ciphers_count >= allow_cipher_type.get(cipher_type):
        #     raise CipherMaximumReachedException
        # return data

    def get_master_pwd_item(self, user_id: int) -> Optional[Cipher]:
        return self.cipher_repository.get_master_pwd_item(user_id=user_id)

    def create_cipher(self, user: User, cipher_data: Dict, view_action: str = None, check_plan: bool = True,
                      key_id: str = None) -> Cipher:
        # Check folder id
        self._validate_folder(user_id=user.user_id, folder_id=cipher_data.get("folderId"))
        # Check team and collection ids
        cipher_data = self._validated_team(
            user=user, data=cipher_data, view_action=view_action
        )
        # Check the current plan of the user
        if check_plan:
            cipher_data = self._validated_plan(user=user, data=cipher_data)
        team = cipher_data.get("team")
        if not team:
            return self.cipher_repository.create_cipher(cipher_data=cipher_data)
        # The item is encrypted with the share key: the client must hold the current one
        return self.team_repository.run_locked_share_write(
            team_id=team.team_id, key_id=key_id,
            write=lambda: self.cipher_repository.create_cipher(cipher_data=cipher_data)
        )

    def update_cipher(self, cipher: Cipher, user: User, cipher_data: Dict, view_action: str = None,
                      key_id: str = None) -> Cipher:
        user_id = user.user_id
        # Check the folder id
        self._validate_folder(user_id=user_id, folder_id=cipher_data.get("folderId"))

        # Validate team and collection ids
        cipher_data = self._validated_team(
            user=user, data=cipher_data, view_action=view_action,
            specific_validate_collections_func="validate_update_collections"
        )
        team = cipher_data.get("team")

        # Only the owner can move the cipher out of its team (to the personal vault or to another team)
        if cipher.team and (not team or team.team_id != cipher.team.team_id):
            team_member = self.team_member_repository.get_user_team_member(user_id=user_id, team_id=cipher.team.team_id)
            if not team_member or team_member.role.name != MEMBER_ROLE_OWNER:
                raise OnlyAllowOwnerUpdateException

        # Validate collection ids
        if team and cipher.team and team.team_id == cipher.team.team_id:
            team_member = self.team_member_repository.get_user_team_member(user_id=user_id, team_id=cipher.team.team_id)
            if not team_member:
                raise TeamDoesNotExistException

            group_member_roles = self.team_member_repository.list_group_member_roles(team_member=team_member)
            real_role = min([MAP_MEMBER_TYPE_BW.get(r) for r in group_member_roles + [team_member.role.name]])
            role_id = MAP_MEMBER_TYPE_FROM_BW.get(real_role)
            if role_id not in [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN]:
                raise TeamDoesNotExistException

            cipher_collection_ids = self.cipher_repository.list_cipher_collection_ids(cipher_id=cipher.cipher_id)
            collection_ids = cipher_data.get("collectionIds", [])
            if role_id in [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN]:
                member_collection_ids = self.team_repository.list_team_collection_ids(team_id=team.team_id)
            else:
                member_collection_ids = self.team_member_repository.list_member_collection_ids(
                    team_member_id=team_member.team_member_id
                )
            remove_collection_ids = diff_list(cipher_collection_ids, collection_ids)
            add_collection_ids = diff_list(collection_ids, cipher_collection_ids)
            if remove_collection_ids:
                for member_collection_id in member_collection_ids:
                    if member_collection_id not in remove_collection_ids:
                        raise CollectionCannotRemoveException(collection_id=member_collection_id)
            if add_collection_ids:
                for member_collection_id in member_collection_ids:
                    if member_collection_id not in add_collection_ids:
                        raise CollectionCannotAddException(collection_id=member_collection_id)

        if not cipher.team and not team:
            return self.cipher_repository.update_cipher(cipher_id=cipher.cipher_id, cipher_data=cipher_data)

        last_known_revision_date = cipher_data.get("lastKnownRevisionDate")

        def write() -> Cipher:
            # The item changed after the client read it (e.g. the share key was rotated): the client may hold an old
            # copy, encrypted with the old key. The stored date is read with the row locked
            if cipher.team and revision_date_is_before(
                last_known_revision_date,
                self.cipher_repository.get_revision_date_for_update(cipher_id=cipher.cipher_id)
            ):
                raise CipherRevisionConflictException
            return self.cipher_repository.update_cipher(cipher_id=cipher.cipher_id, cipher_data=cipher_data)

        # The key ID is checked against the share whose key encrypts the new data
        return self.team_repository.run_locked_share_write(
            team_id=team.team_id if team else None, key_id=key_id, write=write
        )

    def update_cipher_use(self, cipher: Cipher, cipher_use_data: Dict) -> Cipher:
        cipher = self.cipher_repository.update_cipher_use(cipher_id=cipher.cipher_id, cipher_use_data=cipher_use_data)
        if not cipher:
            raise CipherDoesNotExistException
        return cipher

    def move_multiple_cipher(self, cipher_ids: List[str], user_id_moved: int, folder_id: str):
        if folder_id:
            folder = self.folder_repository.get_by_id(folder_id=folder_id)
            if not folder or folder.user.user_id != user_id_moved:
                raise FolderDoesNotExistException
        moved_cipher_ids = self.cipher_repository.move_multiple_cipher(
            cipher_ids=cipher_ids, user_id_moved=user_id_moved, folder_id=folder_id
        )
        return moved_cipher_ids

    def check_member_belongs_cipher_collections(self, cipher: Cipher, member: TeamMember) -> bool:
        return self.cipher_repository.check_member_belongs_cipher_collections(cipher, member)

    def get_by_id(self, cipher_id: str) -> Optional[Cipher]:
        cipher = self.cipher_repository.get_by_id(cipher_id=cipher_id)
        if not cipher:
            raise CipherDoesNotExistException
        return cipher

    def list_password_histories(self, cipher_id: str) -> List:
        return self.cipher_repository.list_password_histories(cipher_id=cipher_id)

    def get_multiple_by_ids(self, cipher_ids: List[str]) -> List[Cipher]:
        return self.cipher_repository.get_multiple_by_ids(cipher_ids=cipher_ids)

    def get_multiple_by_user(self, user_id: int, only_personal=False, only_managed_team=False,
                             only_edited=False, only_deleted=False,
                             exclude_team_ids=None, filter_ids=None, exclude_types=None) -> List[Cipher]:
        return self.cipher_repository.get_multiple_by_user(
            user_id=user_id, only_personal=only_personal, only_managed_team=only_managed_team,
            only_edited=only_edited, only_deleted=only_deleted, exclude_team_ids=exclude_team_ids,
            filter_ids=filter_ids, exclude_types=exclude_types
        )

    def sync_and_statistic_ciphers(self, user_id: int, only_personal=False, only_managed_team=False,
                                   only_edited=False, only_deleted=False,
                                   exclude_team_ids=None, filter_ids=None, exclude_types=None,
                                   **ciphers_filter) -> Dict:
        return self.cipher_repository.sync_and_statistic_ciphers(
            user_id=user_id, only_personal=only_personal, only_managed_team=only_managed_team,
            only_edited=only_edited, only_deleted=only_deleted,
            exclude_team_ids=exclude_team_ids, filter_ids=filter_ids, exclude_types=exclude_types,
            **ciphers_filter
        )

    def sync_count_ciphers(self, user_id: int, only_personal=False, only_managed_team=False,
                           only_edited=False, only_deleted=False,
                           exclude_team_ids=None, filter_ids=None, exclude_types=None,
                           **ciphers_filter) -> Dict:
        return self.cipher_repository.sync_count_ciphers(
            user_id=user_id, only_personal=only_personal, only_managed_team=only_managed_team,
            only_edited=only_edited, only_deleted=only_deleted,
            exclude_team_ids=exclude_team_ids, filter_ids=filter_ids, exclude_types=exclude_types,
            **ciphers_filter
        )

    def delete_multiple_ciphers(self, cipher_ids: List[str], user_id_deleted: int) -> List[str]:
        return self.cipher_repository.delete_multiple_cipher(
            cipher_ids=cipher_ids, user_id_deleted=user_id_deleted
        )

    def delete_permanent_multiple_cipher(self, cipher_ids: List[str], user_id_deleted) -> List[str]:
        return self.cipher_repository.delete_permanent_multiple_cipher(
            cipher_ids=cipher_ids, user_id_deleted=user_id_deleted
        )

    def restore_multiple_ciphers(self, cipher_ids: List[str], user_id_restored: int) -> List[str]:
        return self.cipher_repository.restore_multiple_cipher(
            cipher_ids=cipher_ids, user_id_restored=user_id_restored
        )

    def sync_personal_cipher_offline(self, user: User, ciphers, folders, folder_relationships):
        return self.cipher_repository.sync_personal_cipher_offline(
            user_id=user.user_id, ciphers=ciphers, folders=folders, folder_relationships=folder_relationships
        )

    def import_multiple_ciphers(self, user: User, ciphers: List):
        allow_cipher_type = self.user_plan_repository.get_max_allow_cipher_type(user=user)
        self.cipher_repository.import_multiple_ciphers(user=user, ciphers=ciphers, allow_cipher_type=allow_cipher_type)

    # TODO: Use this func if the user needs to import ciphers with sharing teams
    def import_multiple_ciphers_with_teams(self, user: User, ciphers: List):
        allow_cipher_type = self.user_plan_repository.get_max_allow_cipher_type(user=user)
        # Authorize every referenced organization before importing. This mirrors the create flow's
        # _validated_team (membership + OWNER/ADMIN role + unlocked team + collection validation) but
        # validates all referenced orgs in a constant number of batched queries instead of per cipher.
        self._validate_import_teams(user=user, ciphers=ciphers)
        self.cipher_repository.import_multiple_ciphers_with_teams(user=user, ciphers=ciphers, allow_cipher_type=allow_cipher_type)

    def _validate_import_teams(self, user: User, ciphers: List):
        allow_roles = [MEMBER_ROLE_OWNER, MEMBER_ROLE_ADMIN]
        org_ids = list({cipher.get("organizationId") for cipher in ciphers if cipher.get("organizationId")})

        org_access = {}  # org_id -> {"allowed": set[str], "default": str|None}
        if org_ids:
            authz = self.team_member_repository.get_user_teams_authz_map(user_id=user.user_id, team_ids=org_ids)
            # Any referenced org the user is not a member of => reject the whole import
            for org_id in org_ids:
                if org_id not in authz:
                    raise TeamDoesNotExistException

            # Only escalate-check group roles for members whose direct role is insufficient
            need_group = [a["member_id"] for a in authz.values() if a["role"] not in allow_roles]
            group_roles = self.team_member_repository.list_group_member_roles_by_members(
                member_ids=need_group
            ) if need_group else {}

            owner_admin_team_ids = []
            member_member_ids = []
            for org_id, a in authz.items():
                role_ok = a["role"] in allow_roles or any(
                    r in allow_roles for r in group_roles.get(a["member_id"], [])
                )
                if not role_ok or not a["key"]:
                    raise TeamDoesNotExistException
                if a["locked"]:
                    raise TeamLockedException
                if a["role"] in allow_roles:
                    owner_admin_team_ids.append(org_id)
                else:
                    member_member_ids.append(a["member_id"])

            team_cols = self.team_repository.list_team_collection_ids_by_teams(team_ids=owner_admin_team_ids)
            member_cols = self.team_member_repository.list_member_collection_ids_by_members(
                member_ids=member_member_ids
            )
            defaults = self.team_repository.list_default_collection_ids_by_teams(team_ids=org_ids)
            for org_id, a in authz.items():
                allowed = set(
                    team_cols.get(org_id, []) if a["role"] in allow_roles
                    else member_cols.get(a["member_id"], [])
                )
                org_access[org_id] = {"allowed": allowed, "default": defaults.get(org_id)}

        # Resolve each cipher's collections in memory (no queries)
        for cipher in ciphers:
            org_id = cipher.get("organizationId")
            if not org_id:
                cipher["organizationId"] = None
                cipher["collection_ids"] = []
                continue
            access = org_access[org_id]
            requested = cipher.get("collectionIds") or []
            if not requested:
                if not access["default"]:
                    raise TeamDoesNotExistException
                cipher["collection_ids"] = [access["default"]]
            else:
                for collection_id in requested:
                    if collection_id not in access["allowed"]:
                        raise CollectionDoesNotExistException(collection_id=collection_id)
                cipher["collection_ids"] = list(set(requested))

    def statistic_created_ciphers(self, user_id: int) -> Dict:
        return self.cipher_repository.statistic_created_ciphers(
            user_id=user_id
        )

    def statistic_multiple_cipher_by_user_id(self, user_id: int, only_personal=False, only_managed_team=False,
                                             only_edited=False, only_deleted=False,
                                             exclude_team_ids=None, filter_ids=None, exclude_types=None) -> Dict:
        return self.cipher_repository.statistic_multiple_cipher_by_user_id(
            user_id=user_id,
            only_personal=only_personal,
            only_managed_team=only_managed_team,
            only_edited=only_edited,
            only_deleted=only_deleted,
            exclude_team_ids=exclude_team_ids,
            filter_ids=filter_ids,
            exclude_types=exclude_types
        )

    # def get_limit_history(self, user_id: int):
    #     allow_cipher_type = self.user_plan_repository.get_max_allow_cipher_type(user_id)
    #     return allow_cipher_type.get("limit_history")
