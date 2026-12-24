import logging
from typing import Any, Optional
from fastapi import Depends, HTTPException, Query, WebSocket, status
from sqlalchemy.orm import Session

from core.auth import decode_token, get_current_user, credential_session_matches
from core.models import User
from core.rbac_service import Permission, RBACService

logger = logging.getLogger(__name__)

#: Legacy sentinel ids a client sends to mean "the authenticated caller"
#: ("current", "default_user", ...). No ``User.id`` can equal one of these
#: (ids are UUIDs), so a request carrying one is resolved to the caller
#: instead of refused. Shared by every route that accepts a ``user_id``.
PLACEHOLDER_USER_IDS = frozenset(
    {"current", "default_user", "default", "anonymous", "guest", ""}
)


def require_own_user_id(requested_user_id: Any, current_user: User) -> str:
    """Bind a client-supplied ``user_id`` to the authenticated caller.

    Routes that take a ``user_id`` from the path, query string or request body
    and hand it to a per-user service must pass it through here and give the
    service the RETURNED value — never the client's own string. The service
    layers resolve "whose data" purely from that argument (a stored OAuth
    token, a LanceDB filter, an owner column), so an unchecked client value is
    an authorization bypass: any authenticated user names another user's id
    and reads, writes or deletes that user's mailbox / documents / queue
    (VCCVD-03040).

    Resolution:

    * empty or a placeholder -> the caller's id (legacy "me" sentinels)
    * exactly the caller's id -> the caller's id
    * anything else -> ``403``, and the attempt is logged

    There is deliberately no role or admin override: acting with another
    user's stored credentials is a product decision, not a default.
    """
    own_id = getattr(current_user, "id", None)
    if not own_id:
        # An authenticated principal without an id owns nothing. Fail closed
        # rather than fall back to the client's value.
        logger.error(
            "Refused user-scoped request: authenticated caller has no id"
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authenticated user has no identity",
        )

    requested_text = "" if requested_user_id is None else str(requested_user_id)
    if not requested_text or requested_text in PLACEHOLDER_USER_IDS:
        return own_id
    if requested_text == str(own_id):
        return own_id

    # %r keeps attacker-controlled ids from forging log lines.
    logger.warning(
        "Refused cross-user access: caller %r requested user_id %r",
        str(own_id),
        requested_text[:200],
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Not authorized to access another user's data",
    )


def require_permission(permission: Permission):
    """Factory for permission dependency"""
    async def permission_checker(user: User = Depends(get_current_user)):
        if not RBACService.check_permission(user, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Operation requires permission: {permission.value}"
            )
        return user
    return permission_checker


async def get_current_user_websocket(
    websocket: WebSocket,
    token: str = Query(...),
    db: Session = Depends(lambda: None)  # Will be passed from caller
) -> Optional[User]:
    """
    Get current user from WebSocket connection using JWT token.

    Args:
        websocket: WebSocket connection
        token: JWT token from query params
        db: Database session (optional, passed by caller)

    Returns:
        User object if token is valid, None otherwise
    """
    try:
        payload = decode_token(token)
        user_id = payload.get("sub")

        if not user_id:
            return None

        if db:
            from core.models import User
            user = db.query(User).filter(User.id == user_id).populate_existing().first()
            return user if user and credential_session_matches(payload, user, db=db) else None

        return None

    except Exception:
        return None
