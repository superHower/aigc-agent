import asyncio
import base64
import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from backend.models.schemas import MultiImageRequest
from backend.services.references import chinese_number, selected_references
from backend.services.multi_image import plan_multi_image
from backend.services.image_editor import ImageEditor
from test_multi_image import make_sources, ConcurrentEditor
from backend.db.task_store import TaskStore
from backend.services.task_manager import TaskManager


def workspace(sources):
    return MultiImageRequest(mode='reference', source_ids=['src_9', 'src_10'],
        reference_file_ids=list(sources)[:8], rows=[
            dict(id='a', source_id='src_9', prompt='换成参考图一的文案', aspect_ratios=['original']),
            dict(id='b', source_id='src_10', prompt='换成参考图二的文案，换成参考图五的灯', aspect_ratios=['original']),
        ])


def test_step_plans_and_execution_inputs(tmp_path):
    sources = make_sources(tmp_path, 10)
    payload = workspace(sources)
    ids, jobs, chains, rule = plan_multi_image(payload, sources, {}, tmp_path)
    expected = [['src_1'], ['src_2', 'src_5']]
    for job, refs in zip(jobs, expected):
        options = rule['outputs'][job['id']]
        assert options['reference_file_ids'] == refs
        assert options['reference_paths'] == [sources[ref]['path'] for ref in refs]
        assert '?' not in job['prompt']
    assert '第二张输入图是参考图二；第三张输入图是参考图五。' in jobs[1]['prompt']
    assert jobs[1]['prompt'].endswith('换成参考图二的文案，换成参考图五的灯\n输出画布比例为 40:20。')
    store = TaskStore(tmp_path / 'tasks.db')
    store.create_batch('v13', ids, rule, jobs)
    editor = ConcurrentEditor(tmp_path)
    manager = TaskManager(store, editor, tmp_path, 2, 10, 0, max_concurrency=2)
    async def run():
        await manager.create_batch('v13', chains, rule)
        await manager.running_tasks['v13']
    asyncio.run(run())
    calls = {call['job_id']: call for call in editor.calls}
    for job in jobs:
        assert calls[job['id']]['reference_paths'] == [Path(path) for path in rule['outputs'][job['id']]['reference_paths']]
        assert str(calls[job['id']]['input_path']) == sources[job['source_id']]['path']


@pytest.mark.parametrize('value,name', [(6,'六'), (17,'十七'), (127,'一百二十七'), (1010,'一千零一十'), (10000,'一万')])
def test_chinese_names(value, name):
    assert chinese_number(value) == name


def test_selections_and_validation(tmp_path):
    ids = [str(i) for i in range(127)]
    assert selected_references('参考图十二、参考图一、参考图六、参考图十二', ids) == ['11','0','5']
    assert selected_references('参考图一百二十七', ids) == ['126']
    assert selected_references('参考图1和参考图一', ids) == ['0']
    assert selected_references('换背景', ids) == []
    with pytest.raises(ValueError, match='最多引用 3'):
        selected_references('参考图一参考图二参考图三参考图四', ids)
    with pytest.raises(ValueError, match='尚未上传'):
        selected_references('参考图一百二十八', ids)
    with pytest.raises(ValueError, match='占位符'):
        selected_references('换成参考图X的灯', ids)
    sources = make_sources(tmp_path, 10)
    payload = workspace(sources)
    payload.rows[0].prompt = '仅换背景'
    _, jobs, _, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert rule['outputs'][jobs[0]['id']]['reference_paths'] == []


def test_sdk_receives_only_selected_files(tmp_path):
    sources = make_sources(tmp_path, 10)
    _, jobs, _, rule = plan_multi_image(workspace(sources), sources, {}, tmp_path)
    image = io.BytesIO()
    Image.new('RGB', (2, 2)).save(image, 'PNG')
    captured = []
    async def edit(**kwargs):
        captured.append(([file.name for file in kwargs['image']], kwargs['prompt']))
        return SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(image.getvalue()).decode())], model_dump=lambda: {})
    editor = ImageEditor(SimpleNamespace(images=SimpleNamespace(edit=edit)), SimpleNamespace(resolved_model=lambda _: 'test'), tmp_path/'snapshots', tmp_path)
    async def run():
        for job in jobs:
            options = rule['outputs'][job['id']]
            await editor.edit(job_id=job['id'], input_path=Path(job['input_path']), mask_path=None,
                reference_paths=[Path(path) for path in options['reference_paths']], prompt=job['prompt'],
                size='auto', quality='high', output_format='png', request_timeout=10)
    asyncio.run(run())
    assert captured[0] == ([sources['src_9']['path'], sources['src_1']['path']], jobs[0]['prompt'])
    assert captured[1] == ([sources['src_10']['path'], sources['src_2']['path'], sources['src_5']['path']], jobs[1]['prompt'])


def test_task_api_returns_step_references(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.main import app
    from backend.db.operations import bootstrap_admin
    sources = make_sources(tmp_path, 10)
    store = TaskStore(tmp_path/'api.db')
    from backend.services.channels import ChannelStore, ChannelInput
    channels = ChannelStore(store)
    channels.save(ChannelInput(name='test', model='image', base_url='https://example.com/v1', api_key='test', concurrency=2))
    monkeypatch.setattr(app.state, 'channels', channels, raising=False)
    for file in sources.values():
        store.register_file(file)
    class Manager:
        async def create_batch(self, *args):
            pass
    monkeypatch.setattr(app.state, 'store', store, raising=False)
    monkeypatch.setattr(app.state, 'manager', Manager(), raising=False)
    monkeypatch.setattr(app.state, 'settings', SimpleNamespace(data_dir=tmp_path, max_concurrency=2), raising=False)
    bootstrap_admin(store, 'admin', 'test-password-123', 'admin@example.com')
    client = TestClient(app)
    assert client.post('/api/auth/login', json={'account':'admin@example.com','password':'test-password-123'}).status_code == 200
    client.headers['X-CSRF-Token'] = client.cookies['csrf']
    response = client.post('/api/generate/multi-image', json=workspace(sources).model_dump())
    assert response.status_code == 200, response.text
    detail = client.get('/api/task/'+response.json()['task_id']).json()
    assert [job['reference_urls'] for job in detail['jobs']] == [['/api/files/src_1'], ['/api/files/src_2','/api/files/src_5']]
    assert len(detail['workspace']['reference_file_ids']) == 8
    invalid = workspace(sources).model_dump()
    invalid['rows'][0]['prompt'] = '参考图一参考图二参考图三参考图四'
    assert client.post('/api/generate/preview', json=invalid).status_code == 422
    assert client.post('/api/generate/multi-image', json=invalid).status_code == 422
    # A plan may allow more than 50 uploads. Admin payloads have no fixed cap.
    large_sources = make_sources(tmp_path/'large', 129)
    for file_id, file in large_sources.items():
        if file_id not in sources:
            store.register_file(file)
    large = MultiImageRequest(mode='reference', source_ids=['src_129'],
        reference_file_ids=list(large_sources)[:128], rows=[dict(id='large', source_id='src_129',
        prompt='参考图一百二十七', aspect_ratios=['original'])])
    response = client.post('/api/generate/multi-image', json=large.model_dump())
    assert response.status_code == 200, response.text
    from backend.services import subscriptions
    monkeypatch.setattr(subscriptions, 'processing_limit', lambda db, user_id: 8)
    with store.transaction() as db:
        db.execute("UPDATE users SET role='user' WHERE email='admin@example.com'")
    assert client.post('/api/generate/preview', json=large.model_dump()).status_code == 422
    assert client.post('/api/generate/multi-image', json=large.model_dump(), headers={'Idempotency-Key':'too-large'}).status_code == 422
