from locker_server.core.exceptions.app import CoreException


class EmergencyAccessException(CoreException):
    """
    Base EmergencyAccess Exception
    """


class EmergencyAccessDoesNotExistException(EmergencyAccessException):
    """
    The EmergencyAccess does not exist
    """


class EmergencyAccessGranteeExistedException(EmergencyAccessException):
    """
    The grantee existed
    """


class EmergencyAccessEmailExistedException(EmergencyAccessException):
    """
    The emergency access email existed
    """


class EmergencyAccessRecoveryInProgressException(EmergencyAccessException):
    """
    A recovery is in progress (requested or approved): the key can not be replaced (409)
    """


class EmergencyAccessKeyInvalidException(EmergencyAccessException):
    """
    The emergency access key can not be replaced: the grantee has no post-quantum key or the contact has no key (400)
    """
