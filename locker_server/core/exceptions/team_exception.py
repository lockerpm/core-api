from locker_server.core.exceptions.app import CoreException


class TeamException(CoreException):
    """
    Base exception
    """


class TeamDoesNotExistException(TeamException):
    """
    The Team does not exist
    """


class TeamLockedException(TeamException):
    """
    The Team is locked
    """


class TeamGroupDoesNotExistException(TeamException):
    """
    The sharing group does not exist
    """

class SharingRotateInvalidException(TeamException):
    """
    The share key rotation request is not valid (400)
    """
    def __init__(self, details=None, message="The share key rotation is not valid"):
        super().__init__(message)
        self._details = details or {}

    @property
    def details(self):
        return self._details


class SharingMembersChangedException(TeamException):
    """
    A member who holds a key of the share is neither given a new key nor removed (409 members_changed)
    """


class SharingKeyChangedException(TeamException):
    """
    The share key was rotated: the request does not send the ID of the current key (409 share_key_changed)
    """
