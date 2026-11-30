"""Actual caller transactions: clean reads, bulk/text/connection SQL and savepoints."""
import pytest
from sqlalchemy import create_engine, MetaData, Table, Column, Integer, select, update, text
from sqlalchemy.orm import Session
from core.orm_transaction_ownership import caller_has_orm_writes

@pytest.fixture
def caller(tmp_path):
    engine = create_engine('sqlite:///' + str(tmp_path/'caller.db'))
    table = Table('ownership_probe', MetaData(), Column('id',Integer,primary_key=True),Column('value',Integer))
    table.metadata.create_all(engine)
    with engine.begin() as connection: connection.execute(table.insert().values(id=1,value=0))
    with Session(engine) as session: yield session,table,engine
    engine.dispose()

@pytest.mark.parametrize('style',['bulk','text','connection'])
def test_caller_sql_remains_private_until_caller_commit(caller,style):
    session,table,engine=caller
    assert session.execute(select(table.c.value)).scalar_one()==0
    assert not caller_has_orm_writes(session)
    if style=='bulk': session.execute(update(table).values(value=7))
    elif style=='text': session.execute(text('UPDATE ownership_probe SET value=7'))
    else: session.connection().exec_driver_sql('UPDATE ownership_probe SET value=7')
    assert caller_has_orm_writes(session)
    with engine.connect() as reader: assert reader.execute(select(table.c.value)).scalar_one()==0
    session.commit()
    assert not caller_has_orm_writes(session)
    with engine.connect() as reader: assert reader.execute(select(table.c.value)).scalar_one()==7


def test_savepoint_rollback_does_not_erase_outer_caller_write(caller):
    session,table,engine=caller
    session.execute(update(table).values(value=7))
    nested=session.begin_nested()
    session.execute(update(table).values(value=9))
    nested.rollback()
    assert caller_has_orm_writes(session)
    assert session.execute(select(table.c.value)).scalar_one()==7
    session.commit()
    assert not caller_has_orm_writes(session)


def test_closed_session_can_be_reused_for_clean_reads(caller):
    session,table,engine=caller
    session.execute(update(table).values(value=7))
    assert caller_has_orm_writes(session)
    session.close()
    assert session.execute(select(table.c.value)).scalar_one()==0
    assert not caller_has_orm_writes(session)


def test_unknown_ownership_is_a_refusal_not_a_cleanup(caller,monkeypatch):
    session,table,engine=caller
    session.execute(select(table.c.value))
    def unavailable(*args,**kwargs):raise RuntimeError('controlled bind inspection failure')
    with monkeypatch.context() as patch:
        patch.setattr(session,'get_bind',unavailable)
        assert caller_has_orm_writes(session)
    assert session.in_transaction()
    session.rollback()
