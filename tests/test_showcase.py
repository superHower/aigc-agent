from types import SimpleNamespace

from fastapi.testclient import TestClient
from PIL import Image

from backend.main import app
from backend.db.task_store import TaskStore, utc_now
from backend.db.operations import bootstrap_admin


def setup(tmp_path, monkeypatch):
    store = TaskStore(tmp_path / 'cases.db')
    owner = bootstrap_admin(store, 'admin', 'password-123', 'admin@example.com')
    monkeypatch.setattr(app.state, 'store', store, raising=False)
    monkeypatch.setattr(app.state, 'settings', SimpleNamespace(data_dir=tmp_path), raising=False)
    admin, guest, member = TestClient(app), TestClient(app), TestClient(app)
    assert admin.post('/api/auth/login', json={'account': 'admin@example.com', 'password': 'password-123'}).status_code == 200
    admin.headers['X-CSRF-Token'] = admin.cookies['csrf']
    data = {'username': 'new_user', 'email': 'new@example.com', 'password': 'password-123', 'confirm': 'password-123'}
    assert member.post('/api/auth/register', json=data).status_code == 201
    assert member.post('/api/auth/login', json={'account': data['email'], 'password': data['password']}).status_code == 200
    member.headers['X-CSRF-Token'] = member.cookies['csrf']
    return store, owner, admin, guest, member


def test_task_showcase_public_read_only_and_unpublish(tmp_path, monkeypatch):
    store, owner, admin, guest, member = setup(tmp_path, monkeypatch)
    image = tmp_path / 'result.png'
    Image.new('RGB', (30, 20), 'green').save(image)
    for ident in ('source', 'reference', 'unrelated'):
        store.register_file(dict(id=ident, owner_id=owner, original_name=ident + '.png', path=str(image),
                                 mime_type='image/png', width=30, height=20, size=image.stat().st_size, created_at=utc_now()))
    rule = {'user_prompt': '案例提示词', 'workspace': {'reference_file_ids': ['reference']},
            'outputs': {'result': {'variant': True, 'aspect_ratio': 'original', 'user_prompt': '单图提示词'}}}
    store.create_batch('example', ['source'], rule, [dict(id='result', source_id='source', step='custom_free',
                       prompt='private internal prompt', input_path=str(image), mask_path='', output_path=str(image), status='done')], owner_id=owner)
    store.finalize_task('example')
    endpoint = '/api/admin/tasks/example/showcase'
    assert guest.get('/api/cases').json() == {'items': [], 'total': 0}
    assert guest.get('/api/cases/example').status_code == 404
    assert guest.put(endpoint, json={'enabled': True}).status_code == 401
    assert member.put(endpoint, json={'enabled': True}).status_code == 403
    assert admin.put(endpoint, json={'enabled': True}).status_code == 200
    assert guest.get('/api/cases?featured=true').json()['total'] == 1
    detail = guest.get('/api/cases/example')
    assert detail.status_code == 200, detail.text
    data = detail.json()
    assert data['read_only'] and data['jobs'][0]['user_prompt'] == '单图提示词'
    assert data['workspace']['reference_file_ids'] == ['reference']
    assert data['jobs'][0]['source_id'] == 'source'
    assert data['completed_jobs'] == data['total_jobs'] == 1
    assert guest.get(data['file_urls']['source']).status_code == 200
    for secret in ('private internal prompt', 'owner_id', 'channel_name', 'credit_summary', str(tmp_path)):
        assert secret not in detail.text
    job = data['jobs'][0]
    for url in (job['source_url'], job['output_url'], job['reference_urls'][0]):
        assert guest.get(url).status_code == 200
    assert guest.get(job['output_url'] + '?preview=true').status_code == 200
    assert guest.get('/api/cases/example/assets/unrelated').status_code == 404
    assert guest.get('/api/task/example').status_code == 401
    assert member.get('/api/task/example').status_code == 404
    for suffix in ('cancel', 'retry', 'rows/rerun', 'jobs/result/rerun'):
        assert guest.post('/api/task/example/' + suffix, json={}).status_code == 401
        assert member.post('/api/task/example/' + suffix, json={}).status_code in (404, 422)
    assert guest.post('/api/cases/example', json={}).status_code == 401
    assert admin.get('/api/tasks?summary=true&showcase=yes&creator=admin&status=completed').json()['total'] == 1
    assert admin.get('/api/tasks?summary=true&showcase=no').json()['total'] == 0
    assert admin.get('/api/tasks?summary=true&created_from=2099-01-01').json()['total'] == 0
    assert admin.get('/api/tasks?created_from=bad').status_code == 422
    assert member.get('/api/tasks?creator=admin').status_code == 403
    assert member.get('/api/tasks?summary=true').json()['total'] == 0
    assert admin.put(endpoint, json={'enabled': False}).status_code == 200
    assert guest.get('/api/cases').json()['total'] == 0
    assert guest.get('/api/cases/example').status_code == 404
    assert guest.get(job['output_url']).status_code == 404
    assert store.get_task('example') and image.exists()
    assert admin.put(endpoint, json={'enabled': True}).status_code == 200
    image.unlink()
    assert guest.get('/api/cases').json()['total'] == 0
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM audit_logs WHERE action IN ('case_publish','case_unpublish')").fetchone()[0] == 3


def test_case_first_row_images_and_editable_title(tmp_path, monkeypatch):
    store, owner, admin, guest, member = setup(tmp_path, monkeypatch)
    image = tmp_path / 'image.png'
    Image.new('RGB', (30, 20), 'green').save(image)
    for ident in ('source', 'ref1', 'ref2', 'ref3', 'ref4'):
        store.register_file(dict(id=ident, owner_id=owner, original_name=ident + '.png', path=str(image),
                                 mime_type='image/png', width=30, height=20, size=image.stat().st_size, created_at=utc_now()))
    # The second row shares the source; its result must never appear in the first row's card.
    specs = [('old', 'first', True), ('other', 'second', False)] + [(f'out{i}', 'first', False) for i in range(4)]
    rule = {'workspace': {'rows': [{'id': 'first'}, {'id': 'second'}],
                          'reference_file_ids': ['ref1', 'ref2', 'ref3', 'ref4']}, 'outputs': {}}
    jobs = []
    for ident, row, superseded in specs:
        rule['outputs'][ident] = {'variant': True, 'row_id': row, 'superseded': superseded,
                                 'user_prompt': '参考图三、参考图一' if row == 'first' else '参考图二',
                                 'reference_file_ids': ['ref3', 'ref1'] if row == 'first' else ['ref2']}
        jobs.append(dict(id=ident, source_id='source', step='custom_free', prompt='private',
                         input_path=str(image), mask_path='', output_path=str(image), status='done'))
    store.create_batch('grouped', ['source'], rule, jobs, owner_id=owner)
    store.finalize_task('grouped')
    endpoint = '/api/admin/tasks/grouped/showcase'
    assert admin.put(endpoint, json={'enabled': True, 'title': '  灯具改造  '}).status_code == 200
    item = guest.get('/api/cases').json()['items'][0]
    prefix = '/api/cases/grouped/assets/'
    assert item['title'] == '灯具改造'
    assert item['source_url'] == prefix + 'source'
    assert item['reference_urls'] == [prefix + 'ref3', prefix + 'ref1']
    assert item['result_urls'] == [prefix + f'out{i}' for i in range(3)]
    assert admin.get('/api/tasks?summary=true').json()['items'][0]['showcase_title'] == '灯具改造'
    assert admin.get('/api/tasks?summary=true').json()['items'][0]['output_url'] == '/api/files/out0'
    with store.transaction() as db:
        db.execute("UPDATE jobs SET status='failed' WHERE id='out0'")
    assert admin.get('/api/tasks?summary=true').json()['items'][0]['output_url'] is None
    with store.transaction() as db:
        db.execute("UPDATE jobs SET status='done' WHERE id='out0'")
    assert member.put(endpoint, json={'enabled': True, 'title': 'forbidden'}).status_code == 403
    assert admin.put(endpoint, json={'enabled': True, 'title': 'a' * 101}).status_code == 422
    assert admin.put(endpoint, json={'enabled': True, 'title': '新标题'}).status_code == 200
    assert guest.get('/api/cases').json()['items'][0]['title'] == '新标题'
    assert admin.put(endpoint, json={'enabled': False}).status_code == 200
    assert admin.put(endpoint, json={'enabled': True}).json()['showcase_title'] == '新标题'
    assert admin.put(endpoint, json={'enabled': True, 'title': ' '}).status_code == 200
    assert guest.get('/api/cases').json()['items'][0]['title'] == '优秀创作案例'


def test_registration_settings_and_showcase_eligibility(tmp_path, monkeypatch):
    store, owner, admin, guest, member = setup(tmp_path, monkeypatch)
    assert guest.get('/api/public/config').json()['registration_credits'] == 500
    assert member.get('/api/account/credits').json()['available'] == 500
    assert member.get('/api/account/home').json() == {'has_created': False}
    assert admin.put('/api/admin/registration-settings', json={'registration_credits': -1}).status_code == 422
    assert admin.put('/api/admin/registration-settings', json={'registration_credits': 37}).status_code == 200
    assert guest.get('/api/public/config').json()['registration_credits'] == 37
    assert member.get('/api/account/credits').json()['available'] == 500
    store.create_batch('pending', [], {}, [], owner_id=owner)
    assert admin.put('/api/admin/tasks/pending/showcase', json={'enabled': True}).status_code == 409
    assert admin.put('/api/admin/tasks/missing/showcase', json={'enabled': True}).status_code == 404
    assert admin.post('/api/admin/cases', json={}).status_code == 404
