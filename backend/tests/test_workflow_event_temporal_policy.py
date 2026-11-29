"""Shared temporal policy is source-domain independent and receipt-first."""
import asyncio
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import pytest
from core.workflow_event_activation import binding_digest, event_timestamp, event_after_activation
from core.workflow_event_admission import WorkflowEventAdmissionCoordinator, EventAdmissionError, EventPayloadConflict
from core.workflow_event_intake import _receipt_from_state
from tests.test_workflow_event_admission import _ReceiptStore, _workflow, _event

CUTOFF=datetime(2026,11,28,12,tzinfo=timezone.utc)


def policy():
    workflow=_workflow()
    binding=workflow['event_subscriptions'][0]
    workflow['event_activation']={binding['id']:{'binding_digest':binding_digest(binding),'active_since':CUTOFF.isoformat()}}
    return workflow


@pytest.mark.parametrize('seconds,allowed',[(-1,False),(0,True),(1,True)])
def test_exact_cutoff_inclusive_without_historical_admission(seconds,allowed):
    store=_ReceiptStore();coordinator=WorkflowEventAdmissionCoordinator(store.lookup,store.reserve)
    event=replace(_event(),occurred_at=(CUTOFF+timedelta(seconds=seconds)).isoformat())
    result=asyncio.run(coordinator.admit(event,policy()))
    assert (result is not None) is allowed
    assert len(store.rows)==int(allowed)
    if result:
        assert result.receipt.occurred_at==event.occurred_at
        assert result.context['occurred_at']==result.input_data['event']['occurred_at']==event.occurred_at


@pytest.mark.parametrize('change',['missing','digest','naive','wrong_type','scope','disabled'])
def test_missing_or_refuted_binding_is_not_a_history_window(change):
    workflow=policy();binding=workflow['event_subscriptions'][0]
    if change=='missing':workflow.pop('event_activation')
    elif change=='digest':workflow['event_activation'][binding['id']]['binding_digest']='wrong'
    elif change=='naive':workflow['event_activation'][binding['id']]['active_since']='2026-11-28T12:00:00'
    elif change=='wrong_type':workflow['event_activation'][binding['id']]['active_since']=True
    elif change=='scope':binding['connection_id']='changed'
    else:binding['enabled']=False
    store=_ReceiptStore();coordinator=WorkflowEventAdmissionCoordinator(store.lookup,store.reserve)
    assert asyncio.run(coordinator.admit(replace(_event(),occurred_at=CUTOFF.isoformat()),workflow)) is None
    assert not store.rows


@pytest.mark.parametrize('value',[None,True,1,1.5,'', 'private-invalid-time','2026-11-28T12:00:00',datetime(2026,11,28)])
def test_producer_time_is_explicit_aware_and_errors_code_only(value):
    with pytest.raises(ValueError) as result:event_timestamp(value)
    assert str(result.value)=='EVENT_TIME_UNAVAILABLE'


def test_timezone_equivalence_normalizes_to_utc():
    assert event_timestamp('2026-11-28T17:30:00+05:30')==CUTOFF
    assert event_after_activation(policy(),policy()['event_subscriptions'][0],'2026-11-28T12:00:00Z')


def test_known_receipt_replays_before_new_activation_and_disable_checks():
    store=_ReceiptStore();coordinator=WorkflowEventAdmissionCoordinator(store.lookup,store.reserve)
    event=replace(_event(),occurred_at=CUTOFF.isoformat())
    original=asyncio.run(coordinator.admit(event,policy()))
    workflow=policy();workflow['enabled']=False;workflow.pop('event_activation')
    replay=asyncio.run(coordinator.admit(event,workflow))
    assert replay.duplicate and replay.receipt==original.receipt and len(store.rows)==1


def test_changed_occurrence_cannot_acknowledge_a_known_timed_receipt():
    store=_ReceiptStore();coordinator=WorkflowEventAdmissionCoordinator(store.lookup,store.reserve)
    event=replace(_event(),occurred_at=CUTOFF.isoformat())
    asyncio.run(coordinator.admit(event,policy()))
    with pytest.raises(EventPayloadConflict):
        asyncio.run(coordinator.admit(replace(event,occurred_at=(CUTOFF+timedelta(seconds=1)).isoformat()),policy()))
    assert len(store.rows)==1


def test_legacy_receipt_default_does_not_rewrite_or_infer_time():
    store=_ReceiptStore();coordinator=WorkflowEventAdmissionCoordinator(store.lookup,store.reserve)
    original=asyncio.run(coordinator.admit(_event(),_workflow()))
    assert 'occurred_at' not in original.context and 'occurred_at' not in original.input_data['event']
    replay=asyncio.run(coordinator.admit(replace(_event(),occurred_at=CUTOFF.isoformat()),policy()))
    assert replay.duplicate and replay.receipt==original.receipt
    state=dict(execution_id=original.event_id,context={'_atom_event_admission':original.context},input_data=original.input_data)
    assert _receipt_from_state(state)==original.receipt


@pytest.mark.parametrize('change',['null','missing_context','missing_input','different_input','mandatory_scope'])
def test_durable_temporal_proof_cannot_be_dropped_or_defaulted(change):
    store=_ReceiptStore();coordinator=WorkflowEventAdmissionCoordinator(store.lookup,store.reserve)
    original=asyncio.run(coordinator.admit(replace(_event(),occurred_at=CUTOFF.isoformat()),policy()))
    state=dict(execution_id=original.event_id,context={'_atom_event_admission':copy.deepcopy(original.context)},input_data=original.input_data)
    admission=state['context']['_atom_event_admission']
    if change=='null':admission['occurred_at']=None
    elif change=='missing_context':admission.pop('occurred_at')
    elif change=='missing_input':state['input_data']['event'].pop('occurred_at')
    elif change=='different_input':state['input_data']['event']['occurred_at']='2026-11-28T13:00:00+00:00'
    else:admission.pop('tenant_id')
    with pytest.raises(EventAdmissionError):_receipt_from_state(state)
