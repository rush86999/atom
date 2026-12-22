import docx

from tests.test_assignment_routes import route_env, _teaching_agent
from api.agent_onboarding_routes import router as teach
from api.agent_maturity_routes import router as edit


def _read_docx(path):
    document = docx.Document(str(path))
    chunks = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                chunks.append(cell.text)
    return "\n".join(chunks)


def test_teach_quote(route_env, tmp_path):
    e = route_env
    c = e['client']
    c.app.include_router(teach)
    c.app.include_router(edit)
    agent = _teaching_agent(e, 'Synthetic', 'Arial', 'pricing')
    policy = dict(id='qa', revision=1, method='credit_card', currency='CAD',
                  allowed_categories=['parts'], fee_from='1000',
                  max_total='3000', fee_rate='0.024')
    spec = {'payment_policies': {'credit_card': policy}}
    r = c.post('/api/agents/' + agent + '/teach', json=dict(
        lesson='Offer card payment on eligible parts',
        applies_to=['document'], format_spec=spec,
        context={'audience': 'pricing'}))
    assert r.status_code == 200, r.text[:600]
    lesson = r.json()['data']
    assert lesson.get('format_spec') == spec
    src = tmp_path / 'parts.docx'
    d = docx.Document()
    d.add_paragraph('Synthetic approved price CAD 1000 for item S')
    d.save(src)

    def prepare():
        e['db'].expire_all()
        resp = c.post('/api/assignments', json=dict(
            agent_id=agent,
            objective='Prepare a parts quote',
            sources=[dict(kind='document', path=str(src))],
            deliverables=[dict(kind='document', description='Quote')],
            task_context=dict(audience='pricing'),
            calculation=dict(
                line_items=[dict(
                    item_id='S', category='parts', unit='each',
                    pack_size='1', unit_price='1000', quantity='1',
                    price_basis='list', currency='CAD')],
                currency='CAD', tax=dict(basis='none'), freight='0')))
        assert resp.status_code == 200, resp.text[:550]
        payload = resp.json()
        assignment = payload['assignment']['assignment']
        assert assignment['status'] == 'completed', (
            str(assignment.get('steps'))[-650:])
        return payload['run_id'], payload, assignment

    def option(run):
        assignment = e['lifecycle'].get_assignment(run)
        return next(
            step for step in assignment['steps']
            if step['step_id'] == 'calculate'
        )['result']['calculation_receipt']['payment_option']

    def document_path(run):
        return next(
            d['artifact_path']
            for d in e['lifecycle'].get_assignment(run)['deliverables']
            if d['kind'] == 'document')

    first_run, _, _ = prepare()
    first_option = option(first_run)
    assert first_option['final_total'] == '1024.00'
    assert str(first_option['revision']) == '1'
    first_text = _read_docx(document_path(first_run))
    assert 'Credit card' in first_text
    assert '1024.00' in first_text

    policy.update(revision=2, fee_rate='0.01')
    url = ('/api/maturity/agents/' + agent + '/teaching-points/'
           + lesson['teaching_point_id'])
    change = dict(format_spec=spec, expected_revision=1,
                  reason='Synthetic test revision')
    res = c.patch(url, json=change)
    assert res.status_code == 200, res.text[:320]
    assert c.patch(url, json=change).status_code == 409

    second_run, _, _ = prepare()
    second_option = option(second_run)
    assert second_option['final_total'] == '1010.00'
    assert str(second_option['revision']) == '2'
    assert option(first_run)['final_total'] == '1024.00'
    assert str(option(first_run)['revision']) == '1'

    second_text = _read_docx(document_path(second_run))
    assert 'Credit card' in second_text
    assert '1010.00' in second_text
    assert _read_docx(document_path(first_run)) == first_text
    assert not e['calls']['send']
