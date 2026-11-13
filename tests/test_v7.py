import io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from backend.db.operations import bootstrap_admin
from backend.db.task_store import TaskStore
from backend.main import app, task_credit_summary
from backend.services import credits, subscriptions
from tests.test_v4_credits import create


@pytest.fixture
def setup(tmp_path, monkeypatch):
    store = TaskStore(tmp_path / 'v7.db')
    bootstrap_admin(store, 'admin', 'test-password-123', 'admin@example.com')
    monkeypatch.setattr(app.state, 'store', store, raising=False)
    monkeypatch.setattr(app.state, 'settings', SimpleNamespace(data_dir=tmp_path), raising=False)
    admin = TestClient(app)
    assert admin.post('/api/auth/login', json={'account': 'admin@example.com', 'password': 'test-password-123'}).status_code == 200
    admin.headers['X-CSRF-Token'] = admin.cookies['csrf']
    user = TestClient(app)
    payload = {'username': 'tester', 'email': 'User@Example.com', 'password': 'password-123', 'confirm': 'password-123'}
    result = user.post('/api/auth/register', json=payload)
    assert result.status_code == 201, result.text
    ident = result.json()['id']
    # Service tests share the historical helper's user id.
    with store.transaction() as db:
        db.execute("INSERT INTO users (id,username,email,password_hash,role,created_at) SELECT 'user','ledger_user','ledger@example.com',password_hash,role,created_at FROM users WHERE id=?", (ident,))
    assert user.post('/api/auth/login', json={'account': 'user@example.com', 'password': 'password-123'}).status_code == 200
    user.headers['X-CSRF-Token'] = user.cookies['csrf']
    return store, admin, user, ident


def test_independent_economy_plan_price_configuration(setup):
    store, admin, user, ident = setup
    ordinary = next(p for p in admin.get('/api/admin/membership-plans').json()['items'] if p['id'] == 'ordinary')
    payload = {k: v for k, v in ordinary.items() if k != 'id'} | {'economy_cost': 4.5}
    url = '/api/admin/membership-plans/ordinary'
    assert user.put(url, json=payload).status_code == 403
    assert admin.put(url, json=payload).status_code == 200
    assert user.get('/api/recharge').json()['current_plan']['economy_cost'] == 4.5
    assert user.get('/api/account/membership').json()['economy_cost_per_image'] == 4.5
    from backend.services.subscriptions import pricing
    with store.transaction() as db:
        assert pricing(db, ident, 1, 'economy')[0] == 4.5
        assert pricing(db, ident, 1)[0] == ordinary['cost']
    for invalid in [0, -1, 0.25, 1.1, True, '3', 100000.5]:
        assert admin.put(url, json=payload | {'economy_cost': invalid}).status_code == 422
    assert admin.post('/api/admin/membership-plans/custom_economy', json=payload | {'name': 'Custom', 'duration_days': 7, 'economy_cost': 0.5}).status_code == 201
    assert next(p for p in admin.get('/api/admin/membership-plans').json()['items'] if p['id'] == 'custom_economy')['economy_cost'] == 0.5


def test_email_auth_and_password_revocation(setup):
    store, admin, user, ident = setup
    anon = TestClient(app)
    assert anon.post('/api/auth/login', json={'account': 'admin', 'password': 'test-password-123'}).status_code == 200
    assert anon.post('/api/auth/login', json={'account': 'tester', 'password': 'password-123'}).status_code == 401
    payload = {'username': 'another', 'email': 'USER@example.com', 'password': 'password-123', 'confirm': 'password-123'}
    assert anon.post('/api/auth/register', json=payload).status_code == 409
    assert anon.post('/api/auth/register', json=payload | {'email': 'new@example.com', 'confirm': 'different'}).status_code == 422
    assert anon.post('/api/auth/register', json=payload | {'email': 'invalid'}).status_code == 422
    reset = {'email': 'user@example.com', 'old_password': 'bad', 'password': 'new-password-123', 'confirm': 'new-password-123'}
    assert anon.post('/api/auth/reset-password', json=reset).status_code == 401
    assert anon.post('/api/auth/reset-password', json=reset | {'old_password': 'password-123'}).status_code == 200
    assert user.get('/api/auth/me').status_code == 401
    assert user.post('/api/auth/login', json={'account': 'USER@example.com', 'password': 'new-password-123'}).status_code == 200
    assert credits.balance(store, ident)['available'] == 500


def test_manual_recharge_membership_and_service_image(setup):
    store, admin, user, ident = setup
    headers = {'Idempotency-Key': 'recharge-test-key'}
    url = f'/api/admin/users/{ident}/credit-adjustments'
    assert user.post(url, json={'amount': 100}, headers=headers).status_code == 403
    assert admin.post(url, json={'amount': 100}, headers=headers).status_code == 200
    assert admin.post(url, json={'amount': 100}, headers=headers).status_code == 200
    assert admin.post(url, json={'amount': 200}, headers=headers).status_code == 409
    assert credits.balance(store, ident)['available'] == 600
    membership = f'/api/admin/users/{ident}/membership'
    assert admin.post(membership, json={'plan_id': 'weekly'}, headers={'Idempotency-Key': 'membership-test-key'}).status_code == 200
    assert admin.post(membership, json={'plan_id': 'weekly'}, headers={'Idempotency-Key': 'membership-test-key'}).status_code == 200
    assert credits.balance(store, ident)['available'] == 4600
    result = admin.get('/api/admin/users', params={'email': 'USER@example.com'}).json()
    assert result['total'] == 1 and result['items'][0]['id'] == ident
    image = io.BytesIO(); Image.new('RGB', (50, 50)).save(image, 'PNG')
    result = admin.post('/api/admin/customer-service', files={'file': ('wechat.png', image.getvalue(), 'image/png')})
    assert result.status_code == 201, result.text
    assert user.get(result.json()['url']).status_code == 200
    assert user.get('/api/recharge').json()['current_plan']['cost'] == 16
    for path in ['/api/orders', '/api/admin/orders', '/api/admin/payment-codes', '/api/auth/captcha']:
        assert admin.get(path).status_code == 410


def test_multilot_freeze_release_and_member_expiry(setup):
    store, _, _, _ = setup
    with store.transaction() as db:
        credits.begin(db)
        credits.grant(db, 'user', 10, 'paid', 'first')
        credits.grant(db, 'user', 100, 'paid', 'second')
    create(store, 'ordinary', 1)
    assert task_credit_summary(store, 'ordinary') == {'frozen': 25}
    assert credits.balance(store, 'user')['available'] == 85
    store.update_job('ordinary_0', status='failed')
    store.finalize_task('ordinary')
    assert credits.balance(store, 'user')['available'] == 110
    with store.transaction() as db:
        credits.begin(db)
        subscriptions.assign(db, 'user', 'weekly')
    create(store, 'member', 1)
    assert task_credit_summary(store, 'member') == {'frozen': 16}
    with store.transaction() as db:
        past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        db.execute('UPDATE subscriptions SET expires_at=?', (past,))
        db.execute('UPDATE membership_periods SET expires_at=?', (past,))
        db.execute("UPDATE credit_lots SET expires_at=? WHERE source='membership'", (past,))
    store.update_job('member_0', status='failed')
    store.finalize_task('member')
    assert credits.balance(store, 'user')['available'] == 110
    assert not credits.audit_balances(store)


def test_quarterly_periods_quota_and_snapshot(setup):
    store, _, _, _ = setup
    with store.transaction() as db:
        credits.begin(db)
        subscriptions.assign(db, 'user', 'quarterly')
        sub = subscriptions.current(db, 'user')
        periods = db.execute('SELECT * FROM membership_periods WHERE subscription_id=? ORDER BY starts_at', (sub['id'],)).fetchall()
        assert len(periods) == 1
        assert sum(p['lot_id'] is not None for p in periods) == 1
        db.execute("UPDATE membership_plans SET cost=99 WHERE id='quarterly'")
        assert subscriptions.pricing(db, 'user', 1)[0] == 8
        assert subscriptions.pricing(db, 'user', 2001)[0] == 8
    assert credits.balance(store, 'user')['available'] == 24000


def test_concurrent_reservations_idempotency_and_retries(setup):
    store, _, _, _ = setup
    with store.transaction() as db:
        credits.begin(db)
        credits.grant(db, 'user', 50, 'paid', 'concurrent')
    def submit(name):
        try:
            return create(store, name, 2)
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ['one', 'two']))
    assert sum(isinstance(r, tuple) for r in results) == 1
    assert 402 in results
    task_id = next(r[0] for r in results if isinstance(r, tuple))
    assert create(store, 'duplicate', 2, task_id) == (task_id, False)
    store.update_job(task_id + '_0', status='done', output_path='unused')
    store.update_job(task_id + '_1', status='failed')
    store.finalize_task(task_id)
    assert credits.balance(store, 'user')['available'] == 25
    assert credits.retry(store, 'user', task_id, None, 'retry-key')
    assert not credits.retry(store, 'user', task_id, None, 'retry-key')
    assert credits.balance(store, 'user')['frozen'] == 25
    store.request_cancel(task_id)
    store.update_job(task_id + '_1', status='cancelled')
    store.finalize_task(task_id)
    assert credits.balance(store, 'user')['available'] == 25
    assert not credits.audit_balances(store)


def test_period_rollover_and_switch_preserve_general_credits(setup, monkeypatch):
    store, _, _, _ = setup
    with store.transaction() as db:
        credits.begin(db)
        credits.grant(db, 'user', 100, 'paid', 'general')
        subscriptions.assign(db, 'user', 'quarterly')
        sub = subscriptions.current(db, 'user')
        periods = db.execute('SELECT * FROM membership_periods WHERE subscription_id=? ORDER BY starts_at', (sub['id'],)).fetchall()
    now = (datetime.fromisoformat(periods[0]['starts_at']) + timedelta(days=32)).isoformat()
    monkeypatch.setattr(subscriptions, 'utc_now', lambda: now)
    monkeypatch.setattr(credits, 'utc_now', lambda: now)
    assert credits.balance(store, 'user')['available'] == 24100
    assert credits.balance(store, 'user')['available'] == 24100
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM credit_lots WHERE source='membership'").fetchone()[0] == 1
        credits.begin(db)
        # Return to the actual clock for the immediate plan change.
        monkeypatch.undo()
        subscriptions.assign(db, 'user', 'ordinary')
    assert credits.balance(store, 'user')['available'] == 100
    assert not credits.audit_balances(store)


def test_daily_risk_and_refund_quote(setup):
    store, admin, user, ident = setup
    settings = {'risk_daily_limit': 16, 'risk_concurrency': 2, 'risk_retry_limit': 1}
    assert user.put('/api/admin/risk-settings', json=settings).status_code == 403
    assert admin.put('/api/admin/risk-settings', json=settings).status_code == 200
    with store.transaction() as db:
        credits.begin(db)
        subscriptions.assign(db, 'user', 'weekly')
        sub = subscriptions.current(db, 'user')
        assert subscriptions.refund_quote(db, sub['id']) == 5990
    create(store, 'risk', 1)
    with pytest.raises(HTTPException):
        create(store, 'exceeds-risk', 1)
    store.update_job('risk_0', status='done', output_path='unused')
    with store.transaction() as db:
        assert subscriptions.refund_quote(db, sub['id']) == 5990 * (4000 - 16) // 4000
    with pytest.raises(HTTPException):
        create(store, 'settled-risk', 1)
    assert 'image_limit' not in user.get('/api/recharge').json()['plans'][0]


def test_plan_processing_limit_configuration_and_enforcement(setup):
    store, admin, user, ident = setup
    plans = admin.get('/api/admin/membership-plans').json()['items']
    assert all(p['max_processing_count'] == 50 for p in plans)
    ordinary = next(p for p in plans if p['id'] == 'ordinary')
    payload = {k: v for k, v in ordinary.items() if k != 'id'}
    payload['cost'] = 20
    payload['max_processing_count'] = 2
    assert user.put('/api/admin/membership-plans/ordinary', json=payload).status_code == 403
    assert admin.put('/api/admin/membership-plans/ordinary', json=payload).status_code == 200
    assert user.get('/api/recharge').json()['current_plan']['max_processing_count'] == 2
    for count in [51, 500, 10000]:
        assert admin.put('/api/admin/membership-plans/ordinary', json={**payload, 'max_processing_count': count}).status_code == 200
        assert user.get('/api/recharge').json()['current_plan']['max_processing_count'] == count
    assert admin.put('/api/admin/membership-plans/ordinary', json=payload).status_code == 200
    for invalid in [0, -1, 1.5, True, '3']:
        assert admin.put('/api/admin/membership-plans/ordinary', json={**payload, 'max_processing_count': invalid}).status_code == 422
    row_request = {'mode': 'shared', 'source_ids': ['a', 'b'], 'rows': [
        {'id': 'a', 'source_id': 'a', 'prompt': 'test', 'aspect_ratios': ['original'], 'output_count': 2},
        {'id': 'b', 'source_id': 'b', 'prompt': 'test', 'aspect_ratios': ['original'], 'output_count': 1}]}
    for endpoint in ['/api/generate/preview', '/api/generate/multi-image']:
        response = user.post(endpoint, json=row_request, headers={'Idempotency-Key': 'row-limit'})
        assert response.status_code == 422
        assert '最大处理数为 2' in response.json()['detail'] or '最多上传 2 张' in response.json()['detail']
        # Counts alone fit (1 + 1), but two ratios make the total three images.
        multi_ratio_rows = {**row_request, 'rows': [
            {**row_request['rows'][0], 'output_count': 1, 'aspect_ratios': ['original', '1:1']},
            row_request['rows'][1]]}
        response = user.post(endpoint, json=multi_ratio_rows, headers={'Idempotency-Key': 'row-ratio-limit'})
        assert response.status_code == 422
        assert '本次预计生成 3 张' in response.json()['detail']
    for mode in ['shared', 'reference', 'free']:
        request = {'mode': mode, 'source_ids': ['a', 'b', 'c'] if mode != 'free' else ['a'], 'prompt': 'test'}
        if mode == 'free':
            request['output_count'] = 3
        if mode == 'reference':
            request['reference_file_id'] = 'reference'
        for endpoint in ['/api/generate/preview', '/api/generate/multi-image']:
            response = user.post(endpoint, json=request, headers={'Idempotency-Key': f'limit-{mode}'})
            assert response.status_code == 422, response.text
            assert '最大处理数为 2' in response.json()['detail'] or '最多上传 2 张' in response.json()['detail']
    with store.transaction() as db:
        credits.begin(db)
        subscriptions.assign(db, ident, 'weekly')
    weekly = next(p for p in plans if p['id'] == 'weekly')
    assert admin.put('/api/admin/membership-plans/weekly', json={k: (4 if k == 'max_processing_count' else v) for k, v in weekly.items() if k != 'id'}).status_code == 200
    assert user.get('/api/recharge').json()['current_plan']['max_processing_count'] == 4
    from backend.models.schemas import MultiImageRequest
    with store.transaction() as db:
        for mode in ['shared', 'reference', 'free']:
            valid = MultiImageRequest(source_ids=['a'] if mode == 'free' else ['a', 'b', 'c', 'd'], mode=mode, prompt='test', output_count=4 if mode == 'free' else 1)
            subscriptions.check_processing_limit(db, ident, valid)
        # Only the effective rows count, even if the global default is much larger.
        valid = MultiImageRequest(source_ids=['a'], output_count=10000, rows=[
            {'id': 'a', 'source_id': 'a', 'prompt': 'test', 'aspect_ratios': ['original', '1:1'], 'output_count': 2}])
        subscriptions.check_processing_limit(db, ident, valid)


def test_risk_settings_are_global_and_live(setup):
    store, admin, user, ident = setup
    payload = {'risk_daily_limit': 16, 'risk_concurrency': 1, 'risk_retry_limit': 1}
    assert admin.put('/api/admin/risk-settings', json=payload).status_code == 200
    assert user.get('/api/admin/risk-settings').status_code == 403
    assert user.put('/api/admin/risk-settings', json=payload).status_code == 403
    with store.transaction() as db:
        credits.begin(db)
        subscriptions.assign(db, ident, 'weekly')
        subscriptions.assign(db, 'user', 'monthly')
        assert subscriptions.risk_settings(db, ident)['risk_daily_limit'] == 16
        assert subscriptions.risk_settings(db, 'user')['risk_daily_limit'] == 16
        with pytest.raises(HTTPException):
            subscriptions.check_daily(db, ident, 17)
        with pytest.raises(HTTPException):
            subscriptions.check_daily(db, 'user', 17)
    assert user.get('/api/account/membership').json()['concurrency'] == 1
    for field in ['risk_daily_limit', 'risk_concurrency', 'risk_retry_limit']:
        assert field not in user.get('/api/recharge').json()['plans'][0]
        assert admin.put('/api/admin/risk-settings', json={**payload, field: -1}).status_code == 422
    payload.update(risk_daily_limit=0, risk_concurrency=0, risk_retry_limit=0)
    assert admin.put('/api/admin/risk-settings', json=payload).status_code == 200
    with store.transaction() as db:
        subscriptions.check_daily(db, ident, 100001)
        assert subscriptions.risk_settings(db, ident)['risk_retry_limit'] == 0
    assert user.get('/api/account/membership').json()['concurrency'] == 0
    assert admin.get('/api/admin/risk-settings').status_code == 200


def test_risk_retry_limit_only_applies_to_free_automatic_retries(setup):
    store, admin, user, ident = setup
    with store.transaction() as db:
        credits.begin(db)
        subscriptions.assign(db, 'user', 'weekly')
        db.execute("UPDATE system_settings SET value='1' WHERE key='risk_retry_limit'")
    create(store, 'limited', 1)
    store.set_task_status('limited', 'running')
    store.update_job('limited_0', status='failed')
    initial_balance = credits.balance(store, 'user')
    assert store.prepare_auto_retry('limited')
    assert credits.balance(store, 'user')['available'] == initial_balance['available']
    assert credits.balance(store, 'user')['frozen'] == initial_balance['frozen']
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM credit_reservations WHERE job_id='limited_0'").fetchone()[0] == 1
    store.update_job('limited_0', status='failed')
    assert not store.prepare_auto_retry('limited')
    store.finalize_task('limited')
    assert credits.retry(store, 'user', 'limited', None, 'manual-retry-1')
    store.set_task_status('limited', 'running')
    store.update_job('limited_0', status='failed')
    store.finalize_task('limited')
    assert credits.retry(store, 'user', 'limited', None, 'manual-retry-2')
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM credit_reservations WHERE job_id='limited_0'").fetchone()[0] == 3
    assert credits.balance(store, 'user')['frozen'] > 0
    store.set_task_status('limited', 'running')
    store.update_job('limited_0', status='failed')
    store.finalize_task('limited')
    with store.transaction() as db:
        db.execute("UPDATE system_settings SET value='0' WHERE key='risk_retry_limit'")
    assert credits.retry(store, 'user', 'limited', None, 'manual-unlimited')
    store.set_task_status('limited', 'running')
    for _ in range(5):
        store.update_job('limited_0', status='failed')
        assert store.prepare_auto_retry('limited')


def test_user_management_credit_breakdown_and_account_plan(setup):
    store, admin, user, ident = setup
    with store.transaction() as db:
        credits.begin(db)
        subscriptions.assign(db, ident, 'weekly')
        credits.grant(db, ident, 100, 'paid', 'management-paid')
        db.execute("UPDATE membership_plans SET max_processing_count=7 WHERE id='weekly'")
        db.execute("UPDATE system_settings SET value='8000' WHERE key='risk_daily_limit'")
        db.execute("UPDATE system_settings SET value='2' WHERE key='risk_concurrency'")
    row = admin.get('/api/admin/users', params={'email': 'user@example.com'}).json()['items'][0]
    assert row['plan_name'] == '周卡'
    assert row['general_available'] == 600  # Registration bonus is permanent general credit.
    assert row['gifted_available'] == 4000
    assert row['total_credits'] == row['available'] + row['frozen'] == 4600
    assert row['created_at']
    account = user.get('/api/account/membership').json()
    assert account['plan_name'] == '周卡'
    assert account['max_processing_count'] == 7
    assert account['cost_per_image'] == 16
    assert account['daily_limit'] == 8000
    assert account['concurrency'] == 2
    with store.transaction() as db:
        db.execute('UPDATE subscriptions SET expires_at=? WHERE user_id=?', ((datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat(), ident))
    assert user.get('/api/account/membership').json()['plan_id'] == 'ordinary'
    row = admin.get('/api/admin/users', params={'email': 'user@example.com'}).json()['items'][0]
    assert row['plan_id'] == 'ordinary'

