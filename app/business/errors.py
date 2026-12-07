class BusinessError(Exception):
    """Base class for expected, user-facing business failures."""


class NotFound(BusinessError):
    pass


class UnknownSession(BusinessError):
    pass


class SessionClosed(BusinessError):
    pass


class AccessDenied(BusinessError):
    """The session's role or scope does not permit this operation."""


class IdentityNotVerified(AccessDenied):
    """Private retailer data requested before identity verification (CS15)."""


class CallNotPermitted(BusinessError):
    """Outbound contact is not allowed (e.g. do-not-call)."""
