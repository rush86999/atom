"""Trusted direct saves may not take ownership of caller transactions."""
import pytest
from sqlalchemy import update,select
from sqlalchemy.orm import sessionmaker
from core.models import User,ConversationEvent
from core.conversation_learning import load_candidate,save_candidate
from tests.test_conversation_learning_routes import route_env,_create_candidate

@pytest.mark.parametrize('style',['pending','flushed','session_sql','connection_sql'])
def test_direct_save_preserves_unrelated_caller_work(route_env,style):
    env=route_env
    row=_create_candidate(env)['candidate']
    candidate=load_candidate(env['db'],'thread-1',row['candidate_id'])
    factory=sessionmaker(bind=env['db'].get_bind())
    with factory() as fresh:before=fresh.query(ConversationEvent).count()
    if style in ('pending','flushed'):
        env['user'].first_name='Caller save edit'
        if style=='flushed':env['db'].flush()
    elif style=='session_sql':
        env['db'].execute(update(User).where(User.id=='user-1').values(first_name='Caller save edit'))
    else:
        env['db'].connection().exec_driver_sql('UPDATE users SET first_name=? WHERE id=?',('Caller save edit','user-1'))
    try:save_candidate(env['db'],candidate)
    except ValueError as error:assert str(error)=='caller_transaction_pending'
    with factory() as fresh:
        assert fresh.get(User,'user-1').first_name=='M'
        assert fresh.query(ConversationEvent).count()==before
    assert env['db'].execute(select(User.first_name).where(User.id=='user-1')).scalar_one()=='Caller save edit'
    env['db'].commit()
    with factory() as fresh:assert fresh.get(User,'user-1').first_name=='Caller save edit'
