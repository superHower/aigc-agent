from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.db.task_store import utc_now
from backend.services import attempts, credits, subscriptions
from backend.services.business_analytics import audience, bounds, list_people, overview
from tests.test_v4_identity import identity_app
from tests.test_v4_migrations import postgres_store


def person(store, ident, created=None):
    with store.transaction() as db:
        db.execute("INSERT INTO users (id,username,password_hash,role,created_at) VALUES (?,?,?,'user',?)", (ident, ident, 'not-a-login', created or utc_now()))
        db.execute('INSERT INTO credit_accounts (user_id) VALUES (?)', (ident,))
        credits.grant(db, ident, 100, 'paid', 'seed-'+ident)


def task(store, ident, user, mode='standard', status='done', created=None, rule=None):
    store.create_batch(ident, ['source'], rule or {'generation_mode': mode}, [dict(id=ident+'-job', source_id='source', step='custom_1', prompt='private-prompt', input_path='private-path', mask_path=None)], owner_id=user)
    with store.transaction() as db:
        db.execute('UPDATE tasks SET created_at=?,status=? WHERE id=?', (created or utc_now(), 'completed' if status == 'done' else 'failed', ident))
        db.execute('UPDATE jobs SET status=?,updated_at=? WHERE id=?', (status, created or utc_now(), ident+'-job'))
    return ident+'-job'


def test_fractional_consumption_retries_modes_and_task_cohorts(identity_app):
    store, _, admin_id = identity_app
    now = datetime.now(timezone.utc)
    start, end = bounds(now.date(), now.date(), 0)
    person(store, 'creator')
    job = task(store, 'eco', 'creator', 'economy', created=(now-timedelta(minutes=10)).isoformat())
    task(store, 'admin-task', admin_id)
    task(store, 'cancelled', 'creator', status='cancelled')
    task(store, 'video', 'creator', rule={'generation_kind': 'video'})
    task(store, 'old-version', 'creator', rule={'outputs': {'old-version-job': {'superseded': True}}})
    with store.transaction() as db:
        db.execute("UPDATE membership_plans SET cost=1,economy_cost=0.5 WHERE id='ordinary'")
        credits.reserve(db, 'creator', [job]); credits.finish(db, job, True)
        # A paid retry reserves again but failure releases; no extra consumption.
        credits.reserve(db, 'creator', [job]); credits.finish(db, job, False)
    runtime = SimpleNamespace(config={'id': 'ch', 'name': 'snapshot', 'model': 'model', 'estimated_cost_cents': 7})
    for retry, status in ((0, 'failed'), (1, 'done')):
        ident = attempts.start(store, job, runtime, retry_round=retry)
        attempts.dispatched(store, ident); attempts.finish(store, ident, status)
    result = overview(store, start, end)
    assert result['summary']['done'] == 1
    assert result['summary']['consumed'] == .5
    assert result['summary']['attempts'] == 2
    assert result['summary']['retries'] == 1
    economy = next(m for m in result['modes'] if m['mode'] == 'economy')
    assert economy['images'] == economy['done'] == economy['users'] == 1
    assert economy['consumed'] == .5 and economy['success_rate'] == 100
    assert economy['median'] >= 0 and economy['p90'] >= 0
    assert result['channels'][0]['success_rate'] == 50
    assert result['summary']['estimated'] == 14
    assert result['summary']['cost'] == 25  # economy + admin + superseded result
    assert result['summary']['profit'] == -25
    people = list_people(store, start, end, person='creator')['items']
    assert people[0]['successful'] == 1 and people[0]['consumed'] == .5
    assert people[0]['available'] == 99.5
    admin = TestClient(app)
    assert admin.post('/api/auth/login', json={'account': 'admin@example.com', 'password': 'test-password-123'}).status_code == 200
    response = admin.get('/api/admin/attempts', params={'channel_id': 'ch'})
    assert response.status_code == 200 and response.json()['total'] == 2
    assert admin.get('/api/admin/attempts', params={'channel_id': 'missing'}).json()['total'] == 0


def test_timezone_deduplication_global_ranking_membership_and_filters(identity_app):
    store, _, _ = identity_app
    start, end = bounds(date(2026, 11, 13), date(2026, 11, 13), -480)
    person(store, 'one', '2026-11-12T16:00:00+00:00')
    person(store, 'two', '2026-11-13T16:00:00+00:00')
    for i, timestamp in enumerate(('2026-11-12T16:00:00+00:00', '2026-11-13T15:59:59+00:00', '2026-11-13T16:00:00+00:00')):
        task(store, f'boundary-{i}', 'one', created=timestamp)
    with store.transaction() as db:
        db.execute("INSERT INTO credit_entries VALUES ('half', 'one',NULL,'settle',0,-0.5,'half','2026-11-12T16:00:00+00:00')")
        db.execute("INSERT INTO credit_entries VALUES ('outside', 'two',NULL,'settle',0,-99,'outside','2026-11-13T16:00:00+00:00')")
        subscriptions.assign(db, 'one', 'weekly')
    data = audience(store, start, end)
    assert data['summary']['registered'] == data['summary']['active'] == 1
    assert data['trend'][0]['active'] == 1
    assert data['ranking'][0]['id'] == 'one' and data['ranking'][0]['consumed'] == .5
    assert list_people(store, start, end, query='on', sort='consumed', limit=1)['items'][0]['id'] == 'one'
    assert list_people(store, start, end, category='never')['total'] == 2  # admin + two
    assert list_people(store, start, end, plan_id='weekly')['items'][0]['id'] == 'one'
    assert list_people(store, start, end, query='%')['total'] == 0
    with store.transaction() as db:
        db.execute("UPDATE users SET disabled=1 WHERE id='one'")
    data = audience(store, start, end)
    assert data['summary']['active'] == 1 and data['summary']['members'] == 0
    assert all(p['plan_id'] != 'weekly' for p in data['distribution'])


def test_api_permissions_validation_detail_and_safe_fields(identity_app):
    store, _, _ = identity_app
    person(store, 'visible')
    task(store, 'secret-task', 'visible')
    admin = TestClient(app)
    assert admin.post('/api/auth/login', json={'account': 'admin@example.com', 'password': 'test-password-123'}).status_code == 200
    today = datetime.now(timezone.utc).date().isoformat()
    params = dict(start_date=today, end_date=today)
    for path in ('/api/admin/overview', '/api/admin/user-analytics', '/api/admin/users/visible/detail'):
        assert TestClient(app).get(path, params=params).status_code == 401
        response = admin.get(path, params=params)
        assert response.status_code == 200, response.text
        assert all(secret not in response.text for secret in ('password_hash', 'api_key', 'private-prompt', 'private-path'))
        assert admin.get(path, params={'start_date': '2026-11-14', 'end_date': '2026-11-13'}).status_code == 422
    assert admin.get('/api/admin/users/missing/detail', params=params).status_code == 404
    assert admin.get('/api/admin/users', params={**params, 'sort': 'SQL injection'}).status_code == 422
    # Create a real ordinary-user session without changing the user's password.
    with store.transaction() as db:
        db.execute("UPDATE users SET email='visible@example.com',password_hash=(SELECT password_hash FROM users WHERE role='admin') WHERE id='visible'")
    user = TestClient(app)
    assert user.post('/api/auth/login', json={'account': 'visible@example.com', 'password': 'test-password-123'}).status_code == 200
    for path in ('/api/admin/overview', '/api/admin/user-analytics', '/api/admin/users', '/api/admin/users/visible/detail'):
        assert user.get(path, params=params).status_code == 403


def test_income_uses_topups_and_membership_snapshots_not_grants(identity_app):
    store, _, admin_id = identity_app
    start, end = bounds(date(2026, 11, 13), date(2026, 11, 13), -480)
    person(store, 'buyer')
    with store.transaction() as db:
        # Include exactly the local start, exclude exactly the next local day.
        for ident, amount, timestamp, user in (
            ('topup', 12345, start.isoformat(), 'buyer'),
            ('negative', -100, start.isoformat(), 'buyer'),
            ('outside', 999, end.isoformat(), 'buyer'),
            ('admin-topup', 999, start.isoformat(), admin_id),
        ):
            db.execute('INSERT INTO credit_adjustments VALUES (?,?,?,?,?,?)', (ident, user, admin_id, amount, 'test', timestamp))
        db.execute("UPDATE membership_plans SET price_cents=880,credits=500 WHERE id='weekly'")
        subscriptions.assign(db, 'buyer', 'weekly')
        db.execute("UPDATE subscriptions SET created_at=? WHERE user_id='buyer'", (start.isoformat(),))
        subscriptions.assign(db, 'buyer', 'ordinary')  # Replacing a plan doesn't erase its income.
        db.execute("UPDATE membership_plans SET price_cents=9999 WHERE id='weekly'")
        credits.grant(db, 'buyer', 1000, 'trial', 'free-trial')
    result = overview(store, start, end)
    s = result['summary']
    assert s['topup_revenue'] == 12345 and s['membership_revenue'] == 880
    assert s['revenue'] == s['profit'] == 13225
    assert s['paying'] == 1 and s['cost'] == 0
    assert sum(item['orders'] for item in result['sales']) == 2
    assert sum(item['revenue'] for item in result['sales']) == 13225
    assert result['trend'][0]['revenue'] == result['trend'][0]['profit'] == 13225


def test_cost_uses_success_time_including_cancelled_results_and_excludes_nonimages(identity_app):
    store, _, admin_id = identity_app
    person(store, 'artist')
    start, end = bounds(date(2026, 11, 13), date(2026, 11, 13), -480)
    old = (start-timedelta(days=2)).isoformat()
    runtime = SimpleNamespace(config={'id': 'ch', 'name': 'test', 'model': 'model'})
    job = task(store, 'recovered', 'artist', 'economy', status='cancelled', created=old)
    for status in ('failed', 'done', 'done'):
        ident = attempts.start(store, job, runtime)
        attempts.finish(store, ident, status)
    with store.transaction() as db:
        db.execute('UPDATE generation_attempts SET started_at=?,ended_at=? WHERE job_id=?', (old, start.isoformat(), job))
    task(store, 'admin-result', admin_id, created=start.isoformat())
    task(store, 'failed-result', 'artist', status='failed', created=start.isoformat())
    task(store, 'next-day', 'artist', created=end.isoformat())
    for step in ('text_1', 'logo_1', 'video_1'):
        ident = task(store, step, 'artist', created=start.isoformat())
        with store.transaction() as db:
            db.execute('UPDATE jobs SET step=? WHERE id=?', (step, ident))
    task(store, 'video-kind', 'artist', rule={'generation_kind': 'video'}, created=start.isoformat())
    result = overview(store, start, end)
    assert result['summary']['economy_cost_images'] == 1
    assert result['summary']['standard_cost_images'] == 1
    assert result['summary']['cost'] == 20
    assert result['summary']['profit'] == -20
    assert result['trend'][0]['cost'] == 20 and result['trend'][0]['profit'] == -20
