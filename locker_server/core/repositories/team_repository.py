from typing import Union, Dict, Optional, List, Callable, TypeVar
from abc import ABC, abstractmethod

from locker_server.core.entities.team.collection import Collection
from locker_server.core.entities.team.team import Team

T = TypeVar("T")


class TeamRepository(ABC):
    # ------------------------ List Team resource ------------------- #
    @abstractmethod
    def list_team_collection_ids(self, team_id: str) -> List[str]:
        pass

    @abstractmethod
    def list_team_collection_ids_by_teams(self, team_ids: List[str]) -> Dict[str, List[str]]:
        pass

    @abstractmethod
    def list_default_collection_ids_by_teams(self, team_ids: List[str]) -> Dict[str, str]:
        pass

    @abstractmethod
    def list_owner_sharing_ids(self, user_id: int) -> List[str]:
        pass

    # ------------------------ Get Team resource --------------------- #
    @abstractmethod
    def get_by_id(self, team_id: str) -> Optional[Team]:
        pass

    @abstractmethod
    def get_default_collection(self, team_id: str) -> Optional[Collection]:
        pass

    @abstractmethod
    def get_team_collection_by_id(self, team_id: str, collection_id: str) -> Optional[Collection]:
        pass

    # ------------------------ Create Team resource --------------------- #

    # ------------------------ Update Team resource --------------------- #
    @abstractmethod
    def run_locked_share_write(self, team_id: Optional[str], key_id: Optional[str], write: Callable[[], T]) -> T:
        """
        Run `write` in one transaction. If `team_id` is set, lock the share row first (as the key rotation does) and
        check the key ID: raise SharingKeyChangedException if the share has a key ID and `key_id` is missing or
        different. The check and the write can not interleave with a rotation
        """
        pass

    # ------------------------ Delete Team resource --------------------- #
    @abstractmethod
    def delete_multiple_teams(self, team_ids: List[str]):
        pass

    @abstractmethod
    def delete_sharing_with_me(self, user_id: int):
        pass
