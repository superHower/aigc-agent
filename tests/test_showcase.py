import io
from types import SimpleNamespace

from fastapi.testclient import TestClient
from PIL import Image

from backend.main import app
from backend.db.task_store import TaskStore
from backend.db.operations import bootstrap_admin


def test_public_cases_registration_and_first_success(tmp_path, monkeypatch):
    store = TaskStore(tmp_path / 'cases.db')
    bootstrap_admin(store, 'admin', 'password-123', 'admin@example.com')
    monkeypatch.setattr(app.state, 'store', store, raising=False)
    monkeypatch.setattr(app.state, 'settings', SimpleNamespace(data_dir=tmp_path), raising=False)
    guest = TestClient(app)
    admin = TestClient(app)
    assert admin.post('/api/auth/login', json={'account': 'admin@example.com', 'password': 'password-123'}).status_code == 200
    admin.headers['X-CSRF-Token'] = admin.cookies['csrf']
    assert guest.get('/api/cases').json() == {'items': [], 'total': 0}
    assert guest.get('/api/public/config').json()['registration_credits'] == 500
    assert guest.get('/api/admin/cases').status_code == 401
    assert guest.post('/api/generate/multi-image', json={}).status_code == 401
    assert guest.post('/api/upload', files={}).status_code == 401
    stream = io.BytesIO()
    Image.new('RGB', (2400, 1200), 'green').save(stream, 'PNG')
    created = admin.post('/api/admin/cases', files={'file': ('case.png', stream.getvalue(), 'image/png')})
    assert created.status_code == 201, created.text
    item = created.json()
    assert 'image_path' not in item
    assert guest.get(item['image_url']).status_code in (401, 403)
    assert admin.get(item['preview_url']).status_code == 200
    assert guest.get('/api/cases').json()['total'] == 0
    payload = {'title': '优秀作品', 'description': '案例说明', 'published': True, 'featured': True, 'sort_order': 2}
    assert admin.put('/api/admin/cases/' + item['id'], json=payload).status_code == 200
    assert guest.get('/api/cases?featured=true').json()['items'][0]['title'] == '优秀作品'
    assert guest.get(item['image_url']).status_code == 200
    preview = guest.get(item['preview_url'])
    with Image.open(io.BytesIO(preview.content)) as image:
        assert image.size == (1600, 800)
    assert admin.put('/api/admin/registration-settings', json={'registration_credits': -1}).status_code == 422
    assert admin.put('/api/admin/registration-settings', json={'registration_credits': 37}).status_code == 200
    data = {'username': 'new_user', 'email': 'new@example.com', 'password': 'password-123', 'confirm': 'password-123'}
    response = guest.post('/api/auth/register', json=data)
    assert response.status_code == 201
    user_id = response.json()['id']
    assert guest.post('/api/auth/login', json={'account': data['email'], 'password': data['password']}).status_code == 200
    assert guest.get('/api/account/credits').json()['available'] == 37
    assert guest.get('/api/account/home').json() == {'has_created': False}
    assert guest.get('/api/admin/cases').status_code == 403
    assert admin.put('/api/admin/registration-settings', json={'registration_credits': 0}).status_code == 200
    assert guest.get('/api/account/credits').json()['available'] == 37
    assert guest.post('/api/auth/register', json=data).status_code == 409
    other = TestClient(app)
    data.update(username='zero_user', email='zero@example.com')
    assert other.post('/api/auth/register', json=data).status_code == 201
    assert other.post('/api/auth/login', json={'account': data['email'], 'password': data['password']}).status_code == 200
    assert other.get('/api/account/credits').json()['available'] == 0
    store.create_batch('success', [], {}, [dict(id='result', source_id='', step='custom_free', prompt='x', input_path='', mask_path='', status='done')], owner_id=user_id)
    assert guest.get('/api/account/home').json() == {'has_created': True}
    with store.transaction() as db:
        db.execute("DELETE FROM jobs WHERE task_id='success'")
        db.execute("DELETE FROM tasks WHERE id='success'")
    assert guest.get('/api/account/home').json() == {'has_created': True}
    assert admin.put('/api/admin/cases/' + item['id'], json={**payload, 'published': False}).status_code == 200
    assert other.get(item['image_url']).status_code == 403
    assert admin.delete('/api/admin/cases/' + item['id']).status_code == 200
    assert guest.get('/api/cases').json()['total'] == 0
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM audit_logs WHERE action='registration_settings'").fetchone()[0] == 2
