"""One shared caller-transaction ownership signal for learning writers.

ORM flush tracking originated in AlphaEvolver. Session DML and physical
transactions also count: absence from Session.dirty never proves read-only.
No helper commits, rolls back, flushes, or parses caller SQL.
"""
import weakref
from sqlalchemy import event
from sqlalchemy.orm import Session

_FLUSHED_CALLER_SESSIONS = weakref.WeakSet()

@event.listens_for(Session, 'after_flush')
def _mark_flushed_caller(session, flush_context):
    _FLUSHED_CALLER_SESSIONS.add(session)

@event.listens_for(Session, 'do_orm_execute')
def _mark_session_dml(state):
    # Public SQLAlchemy execute-event flags cover ORM and Core bulk DML.
    if state.is_insert or state.is_update or state.is_delete:
        _FLUSHED_CALLER_SESSIONS.add(state.session)

@event.listens_for(Session, 'after_transaction_end')
def _clear_finished_root(session, transaction):
    # A savepoint rollback must not erase the outer caller's write signal.
    if transaction.parent is None:
        _FLUSHED_CALLER_SESSIONS.discard(session)


def caller_has_emitted_writes(session):
    if not isinstance(session, Session) or not session.in_transaction():
        return False
    if session in _FLUSHED_CALLER_SESSIONS:
        return True
    try:
        dialect = session.get_bind().dialect
        connection = session.connection()  # Does not autoflush.
        if dialect.name == 'sqlite':
            # DBAPI state covers textual and direct-Connection writes too.
            # Explicit caller BEGIN is conservatively caller-owned.
            return bool(connection.connection.driver_connection.in_transaction)
        if dialect.name == 'postgresql':
            version = dialect.server_version_info
            if not version or version < (13,):
                return True
            # Non-assigning read: preserve an existing caller XID/write.
            # PostgreSQL16 functions-info.html documents this primitive.
            return bool(connection.exec_driver_sql(
                'SELECT pg_current_xact_id_if_assigned() IS NOT NULL').scalar_one())
        return True  # Unknown transaction semantics never grant ownership.
    except Exception:
        return True


def caller_has_orm_writes(session):
    """Compatibility name; now also recognizes emitted SQL caller writes."""
    return isinstance(session, Session) and bool(
        session.new or session.dirty or session.deleted or
        caller_has_emitted_writes(session))
