import asyncio
import base64
import io
import json
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image
from fastapi import HTTPException

from backend.db.task_store import TaskStore, utc_now
from backend.services import credits
from backend.services.channels import ChannelInput, ChannelStore, FixedModel
from backend.services.economy_image import EconomyImageEditor, ProviderFailure


def setup_store(tmp_path):
    store = TaskStore(tmp_path / 'economy.db')
    with store.transaction() as db:
        db.execute('INSERT INTO users (id,username,password_hash,role,created_at) VALUES (?,?,?,?,?)', ('user', 'user', 'unused', 'user', utc_now()))
        db.execute("UPDATE membership_plans SET cost=20,economy_cost=7 WHERE id='ordinary'")
        credits.grant(db, 'user', 100, 'paid', 'initial')
    channels = ChannelStore(store)
    common = dict(model='gpt-image-2', base_url='https://provider.test/v1', api_key='secret')
    standard = channels.save(ChannelInput(name='standard', **common))
    economy = channels.save(ChannelInput(name='economy', provider='economy', concurrency=1, **common))
    channel = next(row for row in channels.list() if row['id'] == economy['id'])
    job = dict(id='job', source_id='', step='custom_free', prompt='test', input_path='', mask_path='')
    store.create_batch('task', [], {'generation_mode': 'economy', 'outputs': {'job': {'variant': True}}}, [job], owner_id='user', billable=True)
    return store, channels, channel, standard


def test_custom_price_grouping_retry_and_settlement(tmp_path):
    store, channels, channel, standard = setup_store(tmp_path)
    assert [row['id'] for row in channels.available('task')] == [channel['id']]
    assert [row['id'] for row in channels.available()] == [standard['id']]
    assert credits.balance(store, 'user')['frozen'] == 7
    with store.transaction() as db:
        db.execute("UPDATE membership_plans SET cost=16,economy_cost=3.5 WHERE id='ordinary'")
    store.update_job('job', status='failed')
    store.finalize_task('task')
    assert credits.balance(store, 'user')['available'] == 100
    assert credits.retry(store, 'user', 'task', None, 'retry-key')
    assert credits.balance(store, 'user')['frozen'] == 3.5
    store.update_job('job', status='done', output_path='unused')
    store.finalize_task('task')
    assert credits.balance(store, 'user')['available'] == 96.5
    assert not credits.audit_balances(store)
    with store.transaction() as db:
        from backend.services.subscriptions import pricing
        db.execute("UPDATE membership_plans SET cost=15 WHERE id='ordinary'")
        assert pricing(db, 'user', 1, 'economy')[0] == 3.5
        assert pricing(db, 'user', 1)[0] == 15


def image_bytes():
    data = io.BytesIO()
    Image.new('RGB', (20, 10), 'red').save(data, format='PNG')
    return data.getvalue()


def test_timeout_recovers_same_key_and_download_reuses_result(tmp_path, monkeypatch):
    store, _, channel, _ = setup_store(tmp_path)
    original_client = httpx.AsyncClient
    posts, downloads = [], []
    fail_download = [True]
    def handler(request):
        if request.method == 'POST':
            posts.append((request.headers['Idempotency-Key'], request.content))
            if len(posts) == 1:
                raise httpx.ReadTimeout('timeout', request=request)
            return httpx.Response(200, json={'request_id': 'upstream', 'status': 'completed', 'data': [{'url': 'https://media.test/result'}]})
        downloads.append(request)
        assert 'authorization' not in request.headers
        return httpx.Response(503) if fail_download[0] else httpx.Response(200, content=image_bytes())
    monkeypatch.setattr('backend.services.economy_image.httpx.AsyncClient', lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs))
    async def no_sleep(_):
        pass
    monkeypatch.setattr('backend.services.economy_image.asyncio.sleep', no_sleep)
    editor = EconomyImageEditor(SimpleNamespace(), FixedModel('gpt-image-2'), tmp_path, tmp_path / 'output', store, channel)
    options = dict(job_id='job', input_path=None, mask_path=None, prompt='test', size='1024x1024', quality='high', output_format='png', request_timeout=1)
    with pytest.raises(ProviderFailure):
        asyncio.run(editor.edit(**options))
    assert len(posts) == 2 and posts[0] == posts[1]
    fail_download[0] = False
    output, _ = asyncio.run(editor.edit(**options))
    assert output.read_bytes() == image_bytes() and len(posts) == 2


def test_poll_after_restart_no_new_generation(tmp_path, monkeypatch):
    store, _, channel, _ = setup_store(tmp_path)
    original_client = httpx.AsyncClient
    requests = []
    async def handler(request):
        requests.append(request)
        if request.method == 'POST':
            return httpx.Response(202, json={'request_id': 'known', 'status': 'queued'})
        return httpx.Response(200, json={'status': 'completed', 'data': [{'b64_json': base64.b64encode(image_bytes()).decode()}]})
    monkeypatch.setattr('backend.services.economy_image.httpx.AsyncClient', lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs))
    async def interrupt(_):
        raise asyncio.CancelledError()
    monkeypatch.setattr('backend.services.economy_image.asyncio.sleep', interrupt)
    editor = EconomyImageEditor(SimpleNamespace(), FixedModel('gpt-image-2'), tmp_path, tmp_path / 'output', store, channel)
    options = dict(job_id='job', input_path=None, mask_path=None, prompt='test', size='1024x1024', quality='high', output_format='png', request_timeout=1)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(editor.edit(**options))
    store.update_job('job', status='processing')
    store.recover_processing()
    assert store.get_job('job')['status'] == 'pending'
    output, _ = asyncio.run(editor.edit(**options))
    assert output.is_file()
    assert [request.method for request in requests] == ['POST', 'GET']
    assert str(requests[-1].url).endswith('/images/tasks/known')
    assert requests[-1].headers['Authorization'] == 'Bearer secret'


def test_rejected_submission_trace_id_is_not_polled(tmp_path, monkeypatch):
    store, _, channel, _ = setup_store(tmp_path)
    original_client = httpx.AsyncClient
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(400, headers={'X-Request-Id': 'gateway-trace'},
                              json={'error': {'message': 'unsupported model'}})
    monkeypatch.setattr('backend.services.economy_image.httpx.AsyncClient', lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs))
    editor = EconomyImageEditor(SimpleNamespace(), FixedModel('gpt-image-2'), tmp_path, tmp_path / 'output', store, channel)
    with pytest.raises(ProviderFailure) as failure:
        asyncio.run(editor.edit(job_id='job', input_path=None, mask_path=None, prompt='test',
                                size='1024x1024', quality='high', output_format='png', request_timeout=1))
    assert failure.value.status_code == 400
    assert [request.method for request in requests] == ['POST']
    with store.transaction() as db:
        saved = dict(db.execute('SELECT * FROM image_provider_requests WHERE job_id=?', ('job',)).fetchone())
    assert saved['status'] == 'failed' and not saved['request_id']


@pytest.mark.parametrize('unit_cost,economy_cost', [(1, 0.5), (25, 7.5), (20, 30)])
def test_api_preview_and_bill_use_configured_price(tmp_path, monkeypatch, unit_cost, economy_cost):
    from backend.main import app
    from backend.db.operations import bootstrap_admin
    from fastapi.testclient import TestClient
    store, channels, _, _ = setup_store(tmp_path)
    store.update_job('job', status='failed')
    store.finalize_task('task')
    bootstrap_admin(store, 'admin', 'password-123', 'admin@example.com')
    with store.transaction() as db:
        db.execute("UPDATE membership_plans SET cost=?,economy_cost=? WHERE id='ordinary'", (unit_cost, economy_cost))
    monkeypatch.setattr(app.state, 'store', store, raising=False)
    monkeypatch.setattr(app.state, 'channels', channels, raising=False)
    monkeypatch.setattr(app.state, 'settings', SimpleNamespace(data_dir=tmp_path), raising=False)
    class Manager:
        async def create_batch(self, task_id, chains, rule):
            for chain in chains.values():
                for job in chain:
                    store.update_job(job['id'], status='done', output_path='unused')
            store.finalize_task(task_id)
    monkeypatch.setattr(app.state, 'manager', Manager(), raising=False)
    client = TestClient(app)
    registration = dict(username='tester', email='tester@example.com', password='password-123', confirm='password-123')
    assert client.post('/api/auth/register', json=registration).status_code == 201
    assert client.post('/api/auth/login', json={'account': registration['email'], 'password': registration['password']}).status_code == 200
    client.headers['X-CSRF-Token'] = client.cookies['csrf']
    payload = dict(mode='free', prompt='test', generation_mode='economy', output_count=1)
    expected = economy_cost
    assert client.post('/api/generate/preview', json=payload).json()['required_credits'] == expected
    result = client.post('/api/generate/multi-image', json=payload, headers={'Idempotency-Key': 'economy-create'})
    assert result.status_code == 200, result.text
    assert client.get('/api/account/credits').json()['available'] == 500 - expected
    detail = client.get('/api/task/' + result.json()['task_id']).json()
    assert detail['generation_mode'] == 'economy'
    assert detail['credit_summary']['settled'] == expected
    for channel in channels.list():
        if channel['provider'] == 'economy':
            channels.delete(channel['id'])
    rejected = client.post('/api/generate/multi-image', json={**payload, 'prompt': 'new'}, headers={'Idempotency-Key': 'no-channel'})
    assert rejected.status_code == 422
    assert client.get('/api/account/credits').json()['available'] == 500 - expected


def test_multiple_inputs_keep_order_and_channel_concurrency_is_configured(tmp_path, monkeypatch):
    store, channels, channel, _ = setup_store(tmp_path)
    original_client = httpx.AsyncClient
    captured = []
    def handler(request):
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={'data': [{'b64_json': base64.b64encode(image_bytes()).decode()}]})
    monkeypatch.setattr('backend.services.economy_image.httpx.AsyncClient', lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs))
    paths = []
    for index, color in enumerate(('red', 'green', 'blue')):
        path = tmp_path / f'{index}.png'
        Image.new('RGB', (20, 10), color).save(path)
        paths.append(path)
    editor = EconomyImageEditor(SimpleNamespace(), FixedModel('gpt-image-2'), tmp_path, tmp_path / 'output', store, channel)
    asyncio.run(editor.edit(job_id='job', input_path=paths[0], reference_paths=paths[1:], mask_path=paths[0],
                            prompt='reference', size='1024x1024', quality='high', output_format='png', request_timeout=1))
    assert all(value['image_url'].startswith('data:image/png;base64,') for value in captured[0]['images'])
    assert [base64.b64decode(value['image_url'].split(',', 1)[1]) for value in captured[0]['images']] == [path.read_bytes() for path in paths]
    assert captured[0]['response_format'] == 'b64_json'
    assert channel['concurrency'] == 1
    channels.save(ChannelInput(**{key: channel[key] for key in ChannelInput.model_fields} | {'concurrency': 4}), channel['id'])
    assert channels.available('task')[0]['concurrency'] == 4


def test_membership_snapshots_keep_custom_price(tmp_path):
    from backend.services import subscriptions
    store, *_ = setup_store(tmp_path)
    with store.transaction() as db:
        db.execute("UPDATE membership_plans SET economy_cost=2.5 WHERE id='weekly'")
        subscriptions.assign(db, 'user', 'weekly')
        db.execute("UPDATE membership_plans SET economy_cost=9 WHERE id='weekly'")
        assert subscriptions.pricing(db, 'user', 1, 'economy')[0] == 2.5
        assert subscriptions.account_plan(db, 'user')['economy_cost_per_image'] == 2.5
        subscriptions.assign(db, 'user', 'weekly')
        assert subscriptions.pricing(db, 'user', 1, 'economy')[0] == 9
