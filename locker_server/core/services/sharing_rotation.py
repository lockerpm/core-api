"""
Rotate the key of a personal share (post-quantum migration, phase 4).

`build_rotation_plan` is a pure function: the repository loads the share state inside a locked transaction, calls it,
then applies the returned plan. A raised exception rolls the transaction back.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from locker_server.core.exceptions.cipher_exception import CipherRevisionConflictException
from locker_server.core.exceptions.team_exception import SharingRotateInvalidException, \
    SharingMembersChangedException
from locker_server.shared.utils.pq_keys import revision_date_matches


@dataclass
class RotationMemberState:
    member_id: str
    user_id: Optional[int]
    key: Optional[str]
    has_pq_public_key: bool = False
    # The enterprise group ids of the share groups this member belongs to
    group_ids: List[str] = field(default_factory=list)


@dataclass
class RotationState:
    owner_member_id: str
    members: Dict[str, RotationMemberState]
    # The enterprise group ids of the share groups
    group_ids: Set[str]
    # Cipher id => stored revision date
    cipher_revision_dates: Dict[str, float]
    # The collection id if the share is a folder
    collection_id: Optional[str] = None


@dataclass
class RotationPlan:
    sharing_key: str
    # Member id => the new key
    member_keys: Dict[str, str]
    # Members removed from the share
    deleted_member_ids: List[str]
    # Members removed as direct members who stay in the share by a group
    moved_to_group_member_ids: List[str]
    # Cipher id => cipher data (same shape as the share cipher data)
    ciphers: Dict[str, Dict]
    folder_name: Optional[str] = None
    # The ID of the new share key, checked on every write. None: the writes are not checked
    key_id: Optional[str] = None


@dataclass
class RotationResult:
    # The user ids of the removed members
    deleted_user_ids: List[int]
    # The user ids of the members (owner included) who hold a copy of the new key
    key_holder_user_ids: List[int]
    # The re-encrypted items: every cipher of the share
    cipher_ids: List[str]
    # The collection id if the share is a folder
    collection_id: Optional[str] = None


def _str_id(value) -> str:
    return str(value) if value is not None else value


def build_rotation_plan(state: RotationState, request: Dict) -> RotationPlan:
    """
    :param state: the current share state, loaded in the locked transaction
    :param request: the validated request: sharing_key, cipher | folder (name, ciphers), members [{id, key}],
        groups [{id, members [{user_id, key}]}], remove_members [member ids]
    """
    cipher = request.get("cipher")
    folder = request.get("folder")
    remove_member_ids = [_str_id(m) for m in request.get("remove_members") or []]
    owner_id = _str_id(state.owner_member_id)

    # ------------- 1. Request shape (400) ------------- #
    if state.collection_id and not folder:
        raise SharingRotateInvalidException(details={"folder": ["This share is a folder: the folder is required"]})
    if not state.collection_id and not cipher:
        raise SharingRotateInvalidException(details={"cipher": ["This share is an item: the cipher is required"]})
    if folder and _str_id(folder.get("id")) != _str_id(state.collection_id):
        raise SharingRotateInvalidException(details={"folder": ["The folder is not the folder of this share"]})
    if owner_id in remove_member_ids:
        raise SharingRotateInvalidException(details={"remove_members": ["The owner can not be removed"]})

    member_keys: Dict[str, str] = {}

    def assign_key(member_id: str, key: str):
        if member_id in member_keys and member_keys[member_id] != key:
            raise SharingRotateInvalidException(details={"members": [f"The member {member_id} has two different keys"]})
        member_keys[member_id] = key

    # Direct members
    for member_data in request.get("members") or []:
        member_id = _str_id(member_data.get("id"))
        if member_id == owner_id:
            raise SharingRotateInvalidException(details={"members": ["The owner key is the sharing key"]})
        if member_id in remove_member_ids:
            raise SharingRotateInvalidException(details={
                "members": [f"The member {member_id} is given a key and removed"]
            })
        if member_id not in state.members:
            raise SharingMembersChangedException
        assign_key(member_id, member_data.get("key"))

    # Group members
    for group_data in request.get("groups") or []:
        group_id = _str_id(group_data.get("id"))
        if group_id not in state.group_ids:
            raise SharingMembersChangedException
        for group_member_data in group_data.get("members") or []:
            user_id = group_member_data.get("user_id")
            member = next(
                (m for m in state.members.values()
                 if user_id is not None and m.user_id == user_id and group_id in m.group_ids), None
            )
            if member is None:
                raise SharingMembersChangedException
            if member.member_id == owner_id:
                raise SharingRotateInvalidException(details={"groups": ["The owner key is the sharing key"]})
            assign_key(member.member_id, group_member_data.get("key"))

    # Removed members
    for member_id in remove_member_ids:
        if member_id not in state.members:
            raise SharingMembersChangedException

    # ------------- 2. Every member who holds a key gets a new key or is removed (409) ------------- #
    for member_id in member_keys:
        # A member without a key (invited, or accepted but not confirmed) keeps the null key
        if not state.members[member_id].key:
            raise SharingMembersChangedException
    deleted_member_ids = []
    moved_to_group_member_ids = []
    for member_id, member in state.members.items():
        if member_id == owner_id:
            continue
        if member_id in remove_member_ids:
            if member.group_ids:
                # As stopping sharing for a member: the member stays in the share by a group, with a new key
                moved_to_group_member_ids.append(member_id)
                if member.key and member_id not in member_keys:
                    raise SharingMembersChangedException
            else:
                deleted_member_ids.append(member_id)
            continue
        if member.key and member_id not in member_keys:
            raise SharingMembersChangedException

    # ------------- 3. Every member who gets a key has a post-quantum public key (400) ------------- #
    members_without_pq = [m for m in member_keys if not state.members[m].has_pq_public_key]
    if members_without_pq:
        raise SharingRotateInvalidException(details={
            "members": ["These members have no post-quantum public key: {}".format(", ".join(members_without_pq))]
        })

    # ------------- 4. Every cipher of the share is in the request (400), unchanged since read (409) ------------- #
    request_ciphers = [cipher] if cipher else (folder.get("ciphers") or [])
    ciphers = {}
    for cipher_data in request_ciphers:
        ciphers[_str_id(cipher_data.get("id"))] = cipher_data
    stored_ids = {_str_id(cipher_id) for cipher_id in state.cipher_revision_dates}
    if set(ciphers.keys()) != stored_ids or len(ciphers) != len(request_ciphers):
        raise SharingRotateInvalidException(details={"ciphers": ["Every cipher of the share is required"]})
    for cipher_id, revision_date in state.cipher_revision_dates.items():
        if not revision_date_matches(revision_date, ciphers[_str_id(cipher_id)].get("last_known_revision_date")):
            raise CipherRevisionConflictException

    return RotationPlan(
        sharing_key=request.get("sharing_key"),
        member_keys=member_keys,
        deleted_member_ids=deleted_member_ids,
        moved_to_group_member_ids=moved_to_group_member_ids,
        ciphers=ciphers,
        folder_name=folder.get("name") if folder else None,
        key_id=request.get("key_id"),
    )
