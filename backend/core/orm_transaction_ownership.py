"""Shared caller-write ownership signal, extracted from the evolution writer.

A flushed ORM write is absent from Session.dirty. Keep the existing public
SQLAlchemy event tracker in one place so learning writers do not mistake it
for a clean read transaction. This module never commits or rolls back.
"""
import weakref
from sqlalchemy import event
from sqlalchemy.orm import Session

_FLUSHED_CALLER_SESSIONS = weakref.WeakSet()

@event.listens_for(Session, 'after_flush')
def _mark_flushed_caller(session, flush_context):
    _FLUSHED_CALLER_SESSIONS.add(session)

@event.listens_for(Session, 'after_commit')
@event.listens_for(Session, 'after_rollback')
def _clear_flushed_caller(session):
    _FLUSHED_CALLER_SESSIONS.discard(session)

def caller_has_orm_writes(session):
    return isinstance(session, Session) and bool(
        session.new or session.dirty or session.deleted or
        session in _FLUSHED_CALLER_SESSIONS)
