import json
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from tests.test_v7 import setup
from backend.main import app
from backend.services import opcpay


def test_server_recovery_without_browser_and_no_duplicate_delivery(setup, provider):
    from backend.services.opcpay_recovery import recover_next
    store, _, user, ident = setup
    before = user.get('/api/account/credits').json()['available']
    pid = user.post('/api/opcpay/purchases', json={'action_id': 'background-recovery', 'sku_id': 'test-sku'}).json()['id']
    # No browser refresh endpoint: a fresh worker restores persisted orders.
    assert recover_next(store)
    assert not recover_next(store)
    with store.transaction() as db:
        assert db.execute('SELECT delivered_at FROM opcpay_deliveries WHERE purchase_id=?', (pid,)).fetchone()['delivered_at']
    assert user.get('/api/account/credits').json()['available'] == before + 1
    assert len([call for call in provider if call[0] == '/consume']) == 1


def test_server_recovery_retries_failed_delivery_after_restart(setup, provider, monkeypatch):
    from backend.services.opcpay_recovery import recover_next
    from backend.db.task_store import TaskStore
    store, _, user, _ = setup
    original = opcpay.call
    receipt = None
    def unreliable(path, payload=None):
        nonlocal receipt
        if path == '/consumption' and receipt:
            return receipt
        if path == '/consume':
            receipt = original(path, payload)
            raise HTTPException(502, 'response lost')
        return original(path, payload)
    monkeypatch.setattr(opcpay, 'call', unreliable)
    before = user.get('/api/account/credits').json()['available']
    pid = user.post('/api/opcpay/purchases', json={'action_id': 'background-restart', 'sku_id': 'test-sku'}).json()['id']
    assert recover_next(store)
    assert user.get('/api/account/credits').json()['available'] == before
    with store.transaction() as db:
        db.execute('UPDATE opcpay_purchases SET checked_at=NULL WHERE id=?', (pid,))
    restarted = TaskStore(store.database_url)
    assert recover_next(restarted)
    assert user.get('/api/account/credits').json()['available'] == before + 1
    assert len([call for call in provider if call[0] == '/consume']) == 1


def test_server_recovery_expired_order_checks_late_payment_hourly(setup, provider, monkeypatch):
    from backend.services.opcpay_recovery import recover_next
    store, _, user, _ = setup
    original = opcpay.call
    paid = False
    def delayed(path, payload=None):
        result = original(path, payload)
        return result | {'status': 'PENDING'} if path == '/transactions/query' and not paid else result
    monkeypatch.setattr(opcpay, 'call', delayed)
    pid = user.post('/api/opcpay/purchases', json={'action_id': 'background-expired', 'sku_id': 'test-sku'}).json()['id']
    with store.transaction() as db:
        row = db.execute('SELECT response FROM opcpay_purchases WHERE id=?', (pid,)).fetchone()
        entry = json.loads(row['response']) | {'expire_time': '2000-01-01 00:00:00'}
        db.execute('UPDATE opcpay_purchases SET response=? WHERE id=?', (json.dumps(entry), pid))
    assert recover_next(store)
    assert not recover_next(store)
    paid = True
    with store.transaction() as db:
        db.execute('UPDATE opcpay_purchases SET checked_at=? WHERE id=?', ('2000-01-01T00:00:00+00:00', pid))
    assert recover_next(store)
    assert not recover_next(store)
    with store.transaction() as db:
        assert db.execute('SELECT delivered_at FROM opcpay_deliveries WHERE purchase_id=?', (pid,)).fetchone()['delivered_at']


def test_expired_entry_cannot_resume_but_late_payment_can_deliver(setup, provider):
    store, admin, user, ident = setup
    payload = {'action_id': 'expired-entry-1', 'sku_id': 'test-sku'}
    purchase = user.post('/api/opcpay/purchases', json=payload).json()
    purchase_id = purchase['id']
    entry = purchase['entry'] | {'expire_time': '2000-01-01 00:00:00'}
    with store.transaction() as db:
        db.execute('UPDATE opcpay_purchases SET response=? WHERE id=?', (json.dumps(entry), purchase_id))
    assert user.get('/api/opcpay/purchases').json()['items'][0]['status'] == 'EXPIRED'
    assert user.post(f'/api/opcpay/purchases/{purchase_id}/resume').status_code == 409
    before = user.get('/api/account/credits').json()['available']
    result = user.post(f'/api/opcpay/purchases/{purchase_id}/refresh').json()
    assert result['status'] == 'PAID'
    assert result['delivery']['status'] == 'DELIVERED'
    assert user.get('/api/account/credits').json()['available'] == before + 1


@pytest.mark.parametrize('expires,expected', [
    ('2000-01-01 00:00:00', 'EXPIRED'),
    ('2000-01-01T00:00:00+08:00', 'EXPIRED'),
    ('2999-01-01 00:00:00', 'PENDING'),
    ('invalid', 'PENDING'),
])
def test_purchase_expiry_status(expires, expected):
    from backend.routes.opcpay import view
    row = dict(id='id', project='general', action_id='action', sku_id='sku', snapshot='{}',
               response=json.dumps({'expire_time': expires}),
               transaction_response=json.dumps({'status': 'PENDING'}), created_at='')
    assert view(row)['status'] == expected
    row['transaction_response'] = json.dumps({'status': 'PAID'})
    assert view(row)['status'] == 'PAID'


@pytest.fixture
def provider(monkeypatch):
    calls = []
    option = {'sku_id': 'test-sku', 'display_name': '测试卡', 'price': '0.01', 'quota_amount': 1, 'quota_unit': 'POINT', 'currency': 'CNY', 'billing_mode': 'QUANTITY'}

    def call(path, payload=None):
        calls.append((path, payload))
        if path == '/capabilities':
            return {'provider_configured': True, 'capabilities': {'purchase_entry': True, 'transaction_query': True}}
        if path == '/product':
            return {'capability_status': 'ENABLED', 'charging_options': [option]}
        if path == '/purchase':
            return {'status': 'READY', 'idempotency_key': payload['idempotency_key'], 'purchase_url': 'https://example.com/pay'}
        if path == '/transactions/query':
            return payload | {'status': 'PAID', 'checked_at': '2026-11-17T00:00:00+00:00', 'status_source': 'ALIPAY_PURCHASE_QUERY_V3', 'trade_no': 'trade-' + payload['idempotency_key']}
        if path == '/access':
            return {'access_granted': True, 'remaining': 1, 'quota_unit': 'POINT'}
        if path == '/consumption':
            return {'status': 'UNKNOWN'}
        if path == '/consume':
            return {'status': 'SUCCEEDED', 'confirmed': True, 'idempotency_key': payload['idempotency_key'], 'quota_unit': 'POINT', 'consumed': payload['amount']}
        raise AssertionError(path)

    monkeypatch.setenv('opcpay_api_key', 'test-secret')
    monkeypatch.setattr(opcpay, 'call', call)
    return calls


def test_purchase_identity_idempotency_and_no_local_grant(setup, provider):
    store, admin, user, ident = setup
    before = user.get('/api/account/credits').json()
    payload = {'action_id': 'purchase-test-1', 'sku_id': 'test-sku'}
    for field in ('user_id', 'price', 'callback_url'):
        assert user.post('/api/opcpay/purchases', json=payload | {field: 'fake'}).status_code == 422
    assert user.post('/api/opcpay/purchases', json=payload | {'sku_id': 'fake'}).status_code == 422
    result = user.post('/api/opcpay/purchases', json=payload)
    assert result.status_code == 200, result.text
    purchase_id = result.json()['id']
    assert user.post('/api/opcpay/purchases', json=payload).json()['id'] == purchase_id
    assert len([p for p in provider if p[0] == '/purchase']) == 1
    sent = next(p[1] for p in provider if p[0] == '/purchase')
    assert sent == {'user_id': ident, 'idempotency_key': purchase_id, 'sku_id': 'test-sku'}
    assert admin.post(f'/api/opcpay/purchases/{purchase_id}/resume').status_code == 404
    assert admin.get('/api/opcpay/purchases').json()['items'] == []
    assert TestClient(app).get('/api/opcpay/purchases').status_code == 401
    assert user.post(f'/api/opcpay/purchases/{purchase_id}/refresh').json()['transaction']['status'] == 'PAID'
    user.post(f'/api/opcpay/purchases/{purchase_id}/refresh')
    assert len([p for p in provider if p[0] == '/transactions/query']) == 1
    assert user.get('/api/account/credits').json()['available'] == before['available'] + 1
    assert len([p for p in provider if p[0] == '/consume']) == 1
    assert user.post(f'/api/opcpay/purchases/{purchase_id}/resume').status_code == 409
    second = user.post('/api/opcpay/purchases', json=payload | {'action_id': 'purchase-test-2'})
    assert second.status_code == 200
    assert second.json()['id'] != purchase_id
    assert user.post('/api/opcpay/purchases', json=payload).json()['id'] == purchase_id


@pytest.mark.parametrize('invalid', [
    {'status': 'READY'}, {'status': 'PAID', 'status_source': None},
    {'status': 'PAID', 'checked_at': None}, {'user_id': 'someone-else'},
])
def test_unverified_transaction_not_saved(setup, provider, monkeypatch, invalid):
    store, admin, user, ident = setup
    original = opcpay.call
    def call(path, payload=None):
        result = original(path, payload)
        return result | invalid if path == '/transactions/query' else result
    monkeypatch.setattr(opcpay, 'call', call)
    purchase_id = user.post('/api/opcpay/purchases', json={'action_id': 'invalid-proof', 'sku_id': 'test-sku'}).json()['id']
    assert user.post(f'/api/opcpay/purchases/{purchase_id}/refresh').status_code == 502
    assert user.get('/api/opcpay/purchases').json()['items'][0]['transaction'] is None


def test_lost_purchase_response_restores_persisted_parameters(setup, provider, monkeypatch):
    store, admin, user, ident = setup
    original = opcpay.call
    requests = []

    def unreliable(path, payload=None):
        if path == '/purchase':
            # The intent must already be committed when the upstream write begins.
            with store.transaction() as db:
                assert db.execute('SELECT id FROM opcpay_purchases WHERE id=?', (payload['idempotency_key'],)).fetchone()
            requests.append(payload)
            if len(requests) == 1:
                raise HTTPException(502, 'lost response')
        return original(path, payload)

    monkeypatch.setattr(opcpay, 'call', unreliable)
    payload = {'action_id': 'lost-response-1', 'sku_id': 'test-sku'}
    assert user.post('/api/opcpay/purchases', json=payload).status_code == 502
    record = user.get('/api/opcpay/purchases').json()['items'][0]
    assert record['entry'] is None
    assert user.post(f"/api/opcpay/purchases/{record['id']}/resume").json()['entry']['status'] == 'READY'
    assert requests[0] == requests[1]
    assert user.post('/api/opcpay/purchases', json=payload | {'sku_id': 'different'}).status_code == 409


def test_catalog_fixed_tiers_and_quota_validation(setup, provider, monkeypatch):
    _, _, user, _ = setup
    catalog = user.get('/api/opcpay/catalog').json()
    assert [p['price_cents'] for p in catalog['packs']] == [1, 600, 2000, 5000, 10000]
    assert catalog['packs'][0]['option']['sku_id'] == 'test-sku'
    assert all(p['option'] is None for p in catalog['packs'][1:])
    original = opcpay.call
    def call(path, payload=None):
        result = original(path, payload)
        if path == '/product':
            result['charging_options'][0]['quota_amount'] = 100
        return result
    monkeypatch.setattr(opcpay, 'call', call)
    assert user.post('/api/opcpay/purchases', json={'action_id': 'bad-quota-1', 'sku_id': 'test-sku'}).status_code == 422


def test_conversion_response_lost_and_restart_recovery(setup, provider, monkeypatch):
    store, _, user, _ = setup
    original = opcpay.call
    receipt = None
    writes = []
    def call(path, payload=None):
        nonlocal receipt
        if path == '/consumption' and receipt:
            return receipt
        if path == '/consume':
            writes.append(payload)
            receipt = {'status': 'SUCCEEDED', 'confirmed': True, 'idempotency_key': payload['idempotency_key'], 'quota_unit': 'POINT', 'consumed': 1}
            raise HTTPException(502, 'response lost')
        return original(path, payload)
    monkeypatch.setattr(opcpay, 'call', call)
    before = user.get('/api/account/credits').json()['available']
    pid = user.post('/api/opcpay/purchases', json={'action_id': 'conversion-recovery', 'sku_id': 'test-sku'}).json()['id']
    assert user.post(f'/api/opcpay/purchases/{pid}/refresh').status_code == 502
    assert user.get('/api/account/credits').json()['available'] == before
    with store.transaction() as db:
        db.execute('UPDATE opcpay_purchases SET checked_at=NULL WHERE id=?', (pid,))
    assert user.post(f'/api/opcpay/purchases/{pid}/refresh').json()['delivery']['status'] == 'DELIVERED'
    assert len(writes) == 1
    assert user.get('/api/account/credits').json()['available'] == before + 1


@pytest.mark.parametrize('override', [{'confirmed': False}, {'quota_unit': 'COUNT'}, {'consumed': 2}, {'idempotency_key': 'wrong'}, {'status': 'PROCESSING'}])
def test_conversion_incomplete_receipt_never_grants(setup, provider, monkeypatch, override):
    _, _, user, _ = setup
    original = opcpay.call
    def call(path, payload=None):
        result = original(path, payload)
        return result | override if path == '/consume' else result
    monkeypatch.setattr(opcpay, 'call', call)
    before = user.get('/api/account/credits').json()['available']
    pid = user.post('/api/opcpay/purchases', json={'action_id': 'bad-consumption', 'sku_id': 'test-sku'}).json()['id']
    assert user.post(f'/api/opcpay/purchases/{pid}/refresh').json()['delivery']['status'] != 'DELIVERED'
    assert user.get('/api/account/credits').json()['available'] == before


@pytest.mark.parametrize('new_user', [False, True])
def test_membership_project_delivery_and_once_only(setup, provider, monkeypatch, new_user):
    store, admin, user, ident = setup
    from backend.services import subscriptions
    project = 'general' if new_user else 'membership'
    with store.transaction() as db:
        if new_user:
            db.execute("UPDATE membership_plans SET newcomer_only=1,duration_days=5 WHERE id='weekly'")
        plan = dict(db.execute("SELECT * FROM membership_plans WHERE id='weekly'").fetchone())
    original = opcpay.call
    projects = []
    def call(path, payload=None, project='general'):
        projects.append((path, project))
        if path == '/product':
            return {'capability_status': 'ENABLED', 'charging_options': [{
                'sku_id': 'weekly-sku', 'display_name': 'Weekly', 'price': str(plan['price_cents'] / 100),
                'currency': 'CNY', 'billing_mode': 'QUANTITY', 'quota_unit': 'POINT', 'quota_amount': plan['credits']}]}
        return original(path, payload)
    monkeypatch.setattr(opcpay, 'call', call)
    payload = {'action_id': 'member-purchase', 'sku_id': 'weekly-sku', 'project': project, 'plan_id': 'weekly'}
    wrong = user.post('/api/opcpay/purchases', json=payload | {'project': 'membership' if new_user else 'general'})
    assert wrong.status_code == 422
    if new_user:
        assert admin.post('/api/opcpay/purchases', json=payload).status_code == 409
    result = user.post('/api/opcpay/purchases', json=payload)
    assert result.status_code == 200, result.text
    pid = result.json()['id']
    assert ('/purchase', project) in projects
    # Paid order benefits remain fixed when an administrator edits the plan.
    with store.transaction() as db:
        db.execute("UPDATE membership_plans SET credits=credits+100,cost=cost+1 WHERE id='weekly'")
    result = user.post(f'/api/opcpay/purchases/{pid}/refresh')
    assert result.status_code == 200, result.text
    assert result.json()['delivery']['status'] == 'DELIVERED'
    user.post(f'/api/opcpay/purchases/{pid}/refresh')
    with store.transaction() as db:
        sub = subscriptions.current(db, ident)
        import json
        assert json.loads(sub['snapshot'])['credits'] == plan['credits']
        assert db.execute('SELECT COUNT(*) FROM subscriptions WHERE user_id=?', (ident,)).fetchone()[0] == 1
        lot = db.execute("SELECT * FROM credit_lots WHERE user_id=? AND source='membership'", (ident,)).fetchone()
        assert lot['original'] == plan['credits'] and lot['expires_at']
        assert not db.execute("SELECT 1 FROM credit_lots WHERE user_id=? AND source='paid'", (ident,)).fetchone()
    if new_user:
        with store.transaction() as db:
            db.execute("UPDATE membership_plans SET credits=?,cost=? WHERE id='weekly'", (plan['credits'], plan['cost']))
        assert user.post('/api/opcpay/purchases', json=payload | {'action_id': 'new-user-twice'}).status_code == 409
