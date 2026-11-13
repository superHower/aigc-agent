import asyncio
import io
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.db.task_store import TaskStore, utc_now
from backend.main import app
from backend.models.schemas import AnalyzeFileResult, MultiImageRequest, TextBlockView
from backend.services.multi_image import fit_output, plan_multi_image
from backend.services.task_manager import TaskManager


def make_sources(root: Path, count: int):
    root.mkdir(parents=True, exist_ok=True)
    sources = {}
    for index in range(1, count + 1):
        path = root / f"图{index}.png"
        Image.new("RGB", (40, 20), "red").save(path)
        sources[f"src_{index}"] = dict(id=f"src_{index}", original_name=path.name, path=str(path), mime_type="image/png", width=40, height=20, size=path.stat().st_size, created_at=utc_now())
    return sources


def test_fifty_images_four_ratios_sorted_and_unique(tmp_path):
    sources = make_sources(tmp_path, 50)
    payload = MultiImageRequest(source_ids=list(reversed(sources)), prompt="统一背景", aspect_ratios=["original", "1:1", "3:4", "16:9"])
    source_ids, jobs, chains, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert source_ids == list(sources)
    assert len(jobs) == 200
    assert all(len(chain) == 4 for chain in chains.values())
    assert len({options["filename"] for options in rule["outputs"].values()}) == 200
    assert rule["outputs"][jobs[0]["id"]]["filename"] == "图1-原比例.png"
    assert rule["outputs"][jobs[4]["id"]]["filename"] == "图2-原比例.png"
    assert all(("禁止拉伸" in job["prompt"]) == (job["target_id"] != "original") for job in jobs)


@pytest.mark.parametrize("mode", ["shared", "reference"])
@pytest.mark.parametrize("enabled", [False, True])
def test_natural_proportions_instruction_follows_ratio(tmp_path, mode, enabled):
    sources = make_sources(tmp_path, 2)
    instructions = "按要求重新设计产品布局"
    payload = MultiImageRequest(
        source_ids=["src_2"], mode=mode, reference_file_id="src_1" if mode == "reference" else None,
        prompt=instructions, aspect_ratios=["original", "1:1", "3:4", "16:9"],
        preserve_natural_proportions=enabled,
    )
    _, jobs, _, _ = plan_multi_image(payload, sources, {}, tmp_path)
    suffix = "必须保持主体、文字和其他内容的自然比例，禁止拉伸、挤压或变形。可调整布局、间距或扩展背景来适配画布，保留完整主体。"
    for job in jobs:
        assert instructions in job["prompt"]
        assert "输出画布比例为" in job["prompt"]
        assert (suffix in job["prompt"]) == (job["target_id"] != "original")
        assert job["prompt"].count(suffix) == int(job["target_id"] != "original")


def test_reference_mode_and_validation(tmp_path):
    sources = make_sources(tmp_path, 4)
    payload = MultiImageRequest(source_ids=["src_4", "src_2", "src_3"], mode="reference", reference_file_id="src_1", reference_component="背景")
    source_ids, jobs, _, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert source_ids == ["src_2", "src_3", "src_4"]
    assert len(jobs) == 3
    assert rule["reference_paths"] == [sources["src_1"]["path"]]
    assert all("其他内容不变" in job["prompt"] for job in jobs)
    with pytest.raises(ValueError, match="参考图片不能"):
        plan_multi_image(payload.model_copy(update={"source_ids": ["src_1"]}), sources, {}, tmp_path)
    with pytest.raises(ValueError, match="OCR"):
        plan_multi_image(payload.model_copy(update={"ocr_enabled": True}), sources, {}, tmp_path)
    with pytest.raises(ValueError, match="OCR"):
        plan_multi_image(MultiImageRequest(source_ids=["src_1"], prompt="背景", ocr_enabled=True), sources, {}, tmp_path)


def test_reference_full_instructions_preserved_for_each_target_and_ratio(tmp_path):
    sources = make_sources(tmp_path, 3)
    instructions = "将背景换成参考图中的场景。\n调整产品位置和阴影，保留文字，不要增加其他物品。" + "保留细节。" * 250
    payload = MultiImageRequest(
        source_ids=["src_3", "src_2"], mode="reference", reference_file_id="src_1",
        prompt=instructions, reference_component="背景", aspect_ratios=["original", "1:1"],
    )
    _, jobs, _, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert len(jobs) == 4
    assert rule["reference_paths"] == [sources["src_1"]["path"]]
    for job in jobs:
        assert "第一张输入图是当前待处理图片，第二张输入图是参考图" in job["prompt"]
        assert f"请根据以下用户要求编辑第一张图片：\n{instructions}\n输出画布比例" in job["prompt"]
        assert "用户未提及的部分默认尽量保留" in job["prompt"]
        assert "其他内容不变" not in job["prompt"]
        assert "【" not in job["prompt"]
        assert job["input_path"] == sources[job["source_id"]]["path"]


def test_reference_requires_instructions(tmp_path):
    sources = make_sources(tmp_path, 2)
    payload = MultiImageRequest(
        source_ids=["src_2"], mode="reference", reference_file_id="src_1", prompt="  \n",
    )
    with pytest.raises(ValueError, match="请填写编辑要求"):
        plan_multi_image(payload, sources, {}, tmp_path)


@pytest.mark.parametrize('count', [1, 2, 3, 4, 5])
def test_multiple_references_order_and_user_prompt(tmp_path, count):
    sources = make_sources(tmp_path, 6)
    references = [f'src_{index}' for index in range(count, 0, -1)]
    payload = MultiImageRequest(source_ids=['src_6'], mode='reference',
        reference_file_ids=references, prompt='  换背景\n保留文字  ', aspect_ratios=['original', '1:1'])
    _, jobs, _, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert rule['reference_paths'] == [sources[ref]['path'] for ref in references]
    assert rule['user_prompt'] == payload.prompt

    numbers = '一二三四五六'
    for job in jobs:
        if count == 1:
            assert '第二张输入图是参考图。' in job['prompt']
        else:
            for index in range(count):
                assert f'第{numbers[index + 1]}张输入图是参考图{numbers[index]}' in job['prompt']


@pytest.mark.parametrize('references', [['a'] * 2, ['source']])
def test_invalid_multiple_references(references):
    with pytest.raises(ValueError):
        MultiImageRequest(source_ids=['source'], mode='reference', reference_file_ids=references, prompt='编辑')


def test_free_creation_with_five_references(tmp_path):
    sources = make_sources(tmp_path, 5)
    payload = MultiImageRequest(mode='free', reference_file_ids=list(sources), prompt='组合创作', output_count=2)
    ids, jobs, _, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert ids == ['src_1']
    assert len(jobs) == 2
    assert all(job['input_path'] == sources['src_1']['path'] for job in jobs)
    assert rule['reference_paths'] == [sources[ref]['path'] for ref in list(sources)[1:]]
    assert rule['display_reference_paths'] == [source['path'] for source in sources.values()]
    assert rule['user_prompt'] == payload.prompt
    assert all('第一张输入图是参考图一' in job['prompt'] for job in jobs)
    assert all('第五张输入图是参考图五' in job['prompt'] for job in jobs)


def test_workspace_rows_snapshot_and_independent_settings(tmp_path):
    sources = make_sources(tmp_path, 3)
    rows = [dict(id='a', source_id='src_1', prompt='第一张独立要求', aspect_ratios=['original', '9:16'], output_count=2),
            dict(id='b', source_id='src_2', prompt='第二张独立要求', aspect_ratios=['1:1'], output_count=3)]
    payload = MultiImageRequest(mode='reference', source_ids=['src_1', 'src_2'], reference_file_ids=['src_3'], rows=rows)
    ids, jobs, chains, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert ids == ['src_1', 'src_2']
    assert len(jobs) == 7 and [len(chain) for chain in chains.values()] == [4, 3]
    assert rule['workspace']['rows'][0]['prompt'] == rows[0]['prompt']
    assert rule['reference_paths'] == []
    assert rule['display_reference_paths'] == [sources['src_3']['path']]
    assert len({options['filename'] for options in rule['outputs'].values()}) == 7
    for job in jobs:
        options = rule['outputs'][job['id']]
        expected = rows[0] if options['row_id'] == 'a' else rows[1]
        assert options['user_prompt'] == expected['prompt']
        assert expected['prompt'] in job['prompt']
        assert options['aspect_ratio'] in expected['aspect_ratios']
        assert 1 <= options['creation_index'] <= expected['output_count']


def test_workspace_copied_rows_can_share_source(tmp_path):
    sources = make_sources(tmp_path, 1)
    rows = [dict(id='a', source_id='src_1', prompt='第一种处理', aspect_ratios=['original'], output_count=1),
            dict(id='b', source_id='src_1', prompt='第二种处理', aspect_ratios=['1:1'], output_count=1)]
    payload = MultiImageRequest(mode='shared', source_ids=['src_1'], rows=rows)
    _, jobs, chains, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert len(jobs) == 2 and len(chains['src_1']) == 2
    assert [rule['outputs'][job['id']]['row_id'] for job in jobs] == ['a', 'b']
    assert len({options['filename'] for options in rule['outputs'].values()}) == 2


def test_workspace_copied_free_rows(tmp_path):
    rows = [dict(id=ident, source_id='', prompt=ident, aspect_ratios=['original'], output_count=1) for ident in ['a', 'b']]
    payload = MultiImageRequest(mode='free', rows=rows)
    _, jobs, chains, rule = plan_multi_image(payload, {}, {}, tmp_path)
    assert len(jobs) == 2 and len(chains['']) == 2
    assert rule['text_to_image']
    assert len({options['filename'] for options in rule['outputs'].values()}) == 2


@pytest.mark.parametrize('update', [
    {'prompt': ' '}, {'aspect_ratios': []}, {'aspect_ratios': ['1:1', '1:1']},
    {'output_count': 0}, {'output_count': 1.5}, {'source_id': 'other'},
    {'prompt': '使用（已移除的参考图）'},
])
def test_workspace_invalid_rows(update):
    row = dict(id='a', source_id='src_1', prompt='编辑', aspect_ratios=['original'], output_count=1)
    with pytest.raises(ValueError):
        MultiImageRequest(source_ids=['src_1'], rows=[{**row, **update}])


def test_fit_output_does_not_stretch(tmp_path):
    path = tmp_path / "result.png"
    Image.new("RGB", (100, 50), "red").save(path)
    fit_output(path, 100, 100)
    with Image.open(path) as image:
        assert image.size == (100, 100)
        assert image.getpixel((50, 0)) == (255, 255, 255)
        assert image.getpixel((50, 25)) == (255, 0, 0)
        assert image.getpixel((50, 74)) == (255, 0, 0)
        assert image.getpixel((50, 75)) == (255, 255, 255)


def test_prompt_group_independent_outputs_and_snapshot(tmp_path):
    sources = make_sources(tmp_path, 1)
    group = {'id': 'group', 'name': '套图', 'templates': [
        {'id': 'a', 'name': '白底', 'content': '换成白色背景'},
        {'id': 'b', 'name': '客厅', 'content': '放在客厅里'},
    ]}
    payload = MultiImageRequest(source_ids=['src_1'], mode='prompt_group', prompt_group_id='group')
    ids, jobs, chains, rule = plan_multi_image(payload, sources, {}, tmp_path, group)
    assert len(jobs) == 2
    assert [job['target_id'] for job in jobs] == ['a', 'b']
    assert '换成白色背景' in jobs[0]['prompt'] and '放在客厅里' not in jobs[0]['prompt']
    assert '放在客厅里' in jobs[1]['prompt'] and '换成白色背景' not in jobs[1]['prompt']
    assert all(options['variant'] for options in rule['outputs'].values())
    assert len({options['filename'] for options in rule['outputs'].values()}) == 2
    store = TaskStore(tmp_path / 'group.db')
    store.create_batch('group_task', ids, rule, jobs)
    editor = ConcurrentEditor(tmp_path)
    manager = TaskManager(store, editor, tmp_path, 2, 10, 0, max_concurrency=2)

    async def run():
        await manager.create_batch('group_task', chains, rule)
        await manager.running_tasks['group_task']

    asyncio.run(run())
    assert len(editor.calls) == 2
    assert all(call['input_path'] == Path(sources['src_1']['path']) for call in editor.calls)
    assert store.get_task('group_task')['status'] == 'completed'
    import json
    group['templates'][0]['content'] = '已修改'
    assert json.loads(store.get_task('group_task')['edit_rule'])['prompt_group']['templates'][0]['content'] == '换成白色背景'
    for update in [{'source_ids': ['src_1', 'src_2']}, {'ocr_enabled': True}, {'prompt_group_id': None}]:
        with pytest.raises(ValueError):
            plan_multi_image(payload.model_copy(update=update), sources, {}, tmp_path, group)


class ConcurrentEditor:
    def __init__(self, root):
        self.root = root
        self.active = 0
        self.peak = 0
        self.calls = []
        self.fail_job = None

    async def edit(self, **kwargs):
        self.calls.append(kwargs)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0.015)
            if kwargs["job_id"] == self.fail_job:
                raise RuntimeError("simulated failure")
            path = self.root / f"{kwargs['job_id']}.png"
            with Image.open(kwargs["input_path"]) as image:
                image.save(path)
            return path, {}
        finally:
            self.active -= 1


@pytest.mark.parametrize('count', [1, 50, 75])
def test_free_creation_independent_outputs(tmp_path, count):
    sources = make_sources(tmp_path, 1)
    payload = MultiImageRequest(source_ids=['src_1'], mode='free', prompt='自由设计', output_count=count)
    ids, jobs, chains, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert len(jobs) == count
    assert len({job['id'] for job in jobs}) == count
    assert len({item['filename'] for item in rule['outputs'].values()}) == count
    assert rule['mode'] == 'free' and rule['output_count'] == count
    assert all(item['variant'] for item in rule['outputs'].values())
    assert all(job['input_path'] == sources['src_1']['path'] for job in jobs)
    assert len({job['prompt'] for job in jobs}) == 1
    store = TaskStore(tmp_path / 'free.db')
    store.create_batch('free_task', ids, rule, jobs)
    editor = ConcurrentEditor(tmp_path)
    manager = TaskManager(store, editor, tmp_path, 2, 10, 0, max_concurrency=3)

    async def run():
        await manager.create_batch('free_task', chains, rule)
        await manager.running_tasks['free_task']

    asyncio.run(run())
    assert store.get_task('free_task')['status'] == 'completed'
    assert len(editor.calls) == count
    assert all(call['input_path'] == Path(sources['src_1']['path']) for call in editor.calls)


@pytest.mark.parametrize('update', [
    {'output_count': 0}, {'output_count': 1.5},
    {'output_count': True}, {'output_count': '2'}, {'output_count': None},
    {'source_ids': ['src_1', 'src_2']}, {'prompt': '  '},
    {'ocr_enabled': True},
    {'reference_file_id': 'src_2'}, {'prompt_group_id': 'group'},
    {'per_source_overrides': {'src_1': {}}}, {'generation_kind': 'video'},
    {'mode': 'shared', 'output_count': 2},
])
def test_free_creation_rejects_invalid_requests(update):
    with pytest.raises(ValueError):
        MultiImageRequest(**{'source_ids': ['src_1'], 'mode': 'free', 'prompt': '自由设计', **update})


@pytest.mark.parametrize('mode', ['free', 'prompt_group'])
def test_creation_settings_apply_to_every_output(tmp_path, mode):
    sources = make_sources(tmp_path, 1)
    group = {'templates': [{'id': 'a', 'name': '白底', 'content': '白色背景'}, {'id': 'b', 'name': '室内', 'content': '室内背景'}]}
    payload = MultiImageRequest(source_ids=['src_1'], mode=mode, prompt='保留主体完整',
        prompt_group_id='group' if mode == 'prompt_group' else None,
        output_count=2 if mode == 'free' else 1,
        aspect_ratios=['original', '9:16', '4:3'], preserve_natural_proportions=True)
    _, jobs, _, rule = plan_multi_image(payload, sources, {}, tmp_path, group)
    assert len(jobs) == 6
    assert len({item['filename'] for item in rule['outputs'].values()}) == 6
    assert {(item['width'], item['height']) for item in rule['outputs'].values()} == {(40, 20), (900, 1600), (1200, 900)}
    assert all(job['prompt'].count('保留主体完整') == 1 for job in jobs)
    assert all(('禁止拉伸' in job['prompt']) == (rule['outputs'][job['id']]['height'] != 20) for job in jobs)
    assert all(job['input_path'] == sources['src_1']['path'] for job in jobs)
    if mode == 'prompt_group':
        assert all('白色背景' in job['prompt'] for job in jobs[:3])
        assert all('室内背景' in job['prompt'] for job in jobs[3:])


@pytest.mark.parametrize('with_image', [False, True])
def test_free_creation_total_is_count_times_ratios_without_total_cap(tmp_path, with_image):
    sources = make_sources(tmp_path, 1) if with_image else {}
    ratios = ['original', '1:1', '3:4', '16:9', '9:16', '4:3']
    payload = MultiImageRequest(source_ids=list(sources), mode='free', prompt='自由设计', output_count=50, aspect_ratios=ratios)
    _, jobs, _, rule = plan_multi_image(payload, sources, {}, tmp_path)
    assert len(jobs) == 300
    assert len(rule['outputs']) == 300
    assert len({item['filename'] for item in rule['outputs'].values()}) == 300


def test_multiple_tasks_global_limit_failure_isolation_and_retry(tmp_path):
    sources = make_sources(tmp_path, 4)
    store = TaskStore(tmp_path / "tasks.db")
    editor = ConcurrentEditor(tmp_path)
    manager = TaskManager(store, editor, tmp_path, 2, 10, 0, max_concurrency=2)
    plans = []
    for index in range(2):
        source_ids, jobs, chains, rule = plan_multi_image(MultiImageRequest(source_ids=[f"src_{index + 1}"], prompt="背景", aspect_ratios=["original", "1:1"]), sources, {}, tmp_path)
        store.create_batch(f"task_{index}", source_ids, rule, jobs)
        plans.append((jobs, chains, rule))
    editor.fail_job = plans[0][0][0]["id"]

    async def run():
        for index, (_, chains, rule) in enumerate(plans):
            await manager.create_batch(f"task_{index}", chains, rule)
        await asyncio.gather(*list(manager.running_tasks.values()))
        assert store.get_task("task_0")["status"] == "partial_failed"
        assert store.get_task("task_1")["status"] == "completed"
        assert editor.peak == 2
        assert len(editor.calls) == 4
        editor.fail_job = None
        await manager.retry("task_0")
        await manager.running_tasks["task_0"]
        assert len(editor.calls) == 5
        assert store.get_task("task_0")["status"] == "completed"

    asyncio.run(run())
    for call in editor.calls:
        source_id = store.get_job(call["job_id"])["source_id"]
        assert call["input_path"] == Path(sources[source_id]["path"])


def test_cancel_queued_jobs_before_model_call(tmp_path):
    sources = make_sources(tmp_path, 1)
    store = TaskStore(tmp_path / "tasks.db")
    editor = ConcurrentEditor(tmp_path)
    manager = TaskManager(store, editor, tmp_path, 2, 10, 0, max_concurrency=1)
    source_ids, jobs, chains, rule = plan_multi_image(MultiImageRequest(source_ids=["src_1"], prompt="背景", aspect_ratios=["original", "1:1", "3:4"]), sources, {}, tmp_path)
    store.create_batch("task_cancel", source_ids, rule, jobs)

    async def run():
        await manager.api_semaphore.acquire()
        await manager.create_batch("task_cancel", chains, rule)
        await asyncio.sleep(0.01)
        manager.cancel("task_cancel")
        manager.api_semaphore.release()
        await manager.running_tasks["task_cancel"]
    asyncio.run(run())
    assert editor.calls == []
    assert all(job["status"] == "cancelled" for job in store.get_jobs("task_cancel"))


def test_resume_active_tasks_after_restart(tmp_path):
    sources = make_sources(tmp_path, 1)
    store = TaskStore(tmp_path / "tasks.db")
    source_ids, jobs, chains, rule = plan_multi_image(MultiImageRequest(source_ids=["src_1"], prompt="背景", aspect_ratios=["original", "1:1"]), sources, {}, tmp_path)
    store.create_batch("task_resume", source_ids, rule, jobs)
    store.update_job(jobs[0]["id"], status="done", output_path=jobs[0]["input_path"])
    store.update_job(jobs[1]["id"], status="processing")
    store.set_task_status("task_resume", "running")
    store.recover_processing()
    editor = ConcurrentEditor(tmp_path)
    manager = TaskManager(store, editor, tmp_path, 2, 10, 0, max_concurrency=2)

    async def run():
        await manager.resume_active_tasks()
        await manager.running_tasks["task_resume"]

    asyncio.run(run())
    assert store.get_task("task_resume")["status"] == "completed"
    assert store.get_job(jobs[0]["id"])["status"] == "done"
    assert store.get_job(jobs[1]["id"])["status"] == "done"
    assert len(editor.calls) == 1


def test_ocr_then_independent_variants_and_retry_preserves_input(tmp_path):
    sources = make_sources(tmp_path, 1)
    analysis = AnalyzeFileResult(file_id="src_1", width=40, height=20, text_blocks=[TextBlockView(id="T1", bbox=(0, 0, 20, 10), position="top-left", original="旧文案", mask_url="/api/files/mask_1")])
    payload = MultiImageRequest(source_ids=["src_1"], prompt="背景", ocr_enabled=True, aspect_ratios=["original", "1:1"], per_source_overrides={"src_1": {"text_blocks": [{"id": "T1", "replace": "新文案"}]}})
    source_ids, jobs, chains, rule = plan_multi_image(payload, sources, {"src_1": analysis}, tmp_path)
    assert len(jobs) == 3
    store = TaskStore(tmp_path / "tasks.db")
    store.create_batch("task_ocr", source_ids, rule, jobs)
    editor = ConcurrentEditor(tmp_path)
    editor.fail_job = jobs[1]["id"]
    manager = TaskManager(store, editor, tmp_path, 2, 10, 0, max_concurrency=2)

    async def run():
        await manager.create_batch("task_ocr", chains, rule)
        await manager.running_tasks["task_ocr"]
        assert store.get_task("task_ocr")["status"] == "partial_failed"
        text_output = Path(store.get_job(jobs[0]["id"])["output_path"])
        assert all(call["input_path"] == text_output for call in editor.calls[1:])
        editor.fail_job = None
        await manager.retry("task_ocr", jobs[1]["id"])
        await manager.running_tasks["task_ocr"]
        assert len(editor.calls) == 4
        assert editor.calls[-1]["input_path"] == text_output
        assert store.get_task("task_ocr")["status"] == "completed"

    asyncio.run(run())


def test_api_without_ocr_and_zip_order(tmp_path, monkeypatch):
    store = TaskStore(tmp_path / "tasks.db")
    from backend.services.channels import ChannelStore, ChannelInput
    channels = ChannelStore(store)
    channels.save(ChannelInput(name='test', model='image', base_url='https://example.com/v1', api_key='test', concurrency=10))
    monkeypatch.setattr(app.state, 'channels', channels, raising=False)
    sources = make_sources(tmp_path, 3)
    for source in sources.values():
        store.register_file(source)

    class FakeManager:
        async def create_batch(self, task_id, chains, rule):
            for chain in chains.values():
                for job in chain:
                    store.update_job(job["id"], status="done", output_path=job["input_path"] or sources['src_1']['path'])
            store.finalize_task(task_id)

    monkeypatch.setattr(app.state, "store", store, raising=False)
    monkeypatch.setattr(app.state, "manager", FakeManager(), raising=False)
    monkeypatch.setattr(app.state, "settings", SimpleNamespace(data_dir=tmp_path, max_concurrency=10), raising=False)
    client = TestClient(app)
    from backend.db.operations import bootstrap_admin
    bootstrap_admin(store, 'admin', 'test-password-123', 'admin@example.com')
    assert client.post('/api/auth/login', json={'account': 'admin@example.com', 'password': 'test-password-123'}).status_code == 200
    client.headers['X-CSRF-Token'] = client.cookies['csrf']
    response = client.post("/api/generate/multi-image", json={"source_ids": ["src_3", "src_1", "src_2"], "prompt": "统一背景"})
    assert response.status_code == 200
    assert response.json()["estimated_cost"] == 0.15
    task_id = response.json()["task_id"]
    detail = client.get(f"/api/task/{task_id}").json()
    assert detail["max_concurrency"] == 10
    assert detail["mode"] == "shared"
    assert detail['user_prompt'] == '统一背景'
    assert all(job['user_prompt'] == '统一背景' for job in detail['jobs'])
    assert detail["jobs"][0]["output_filename"] == "图1-原比例.png"
    assert detail["jobs"][0]["source_filename"] == "图1.png"
    assert all(job["reference_urls"] == [] for job in detail["jobs"])
    # History summaries bypass expensive per-task detail construction.
    with monkeypatch.context() as summary_patch:
        summary_patch.setattr('backend.main.task_view', lambda *_: pytest.fail('summary must not build task details'))
        summary = client.get('/api/tasks?summary=true').json()['items'][0]
    assert summary['id'] == task_id
    assert summary['total_jobs'] == summary['completed_jobs'] == 3
    assert 'jobs' not in summary and 'workspace' not in summary
    assert summary['source_url'] == '/api/files/src_1'
    preview = client.get(summary['output_url'] + '/thumbnail')
    assert preview.status_code == 200
    assert preview.headers['content-type'] == 'image/webp'
    assert preview.headers['cache-control'].startswith('private')
    with Image.open(io.BytesIO(preview.content)) as image:
        assert max(image.size) <= 480
    assert client.get(summary['output_url'] + '/thumbnail').content == preview.content
    assert TestClient(app).get(summary['output_url'] + '/thumbnail').status_code == 401
    response = client.get(f"/api/task/{task_id}/download")
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == ["图1-原比例.png", "图2-原比例.png", "图3-原比例.png"]
    assert client.post("/api/generate/multi-image", json={"source_ids": ["src_1"], "prompt": "背景", "ocr_enabled": True}).status_code == 422
    assert client.get("/api/task/unknown/download").status_code == 404
    response = client.post("/api/generate/multi-image", json={
        "source_ids": ["src_2", "src_3"], "mode": "reference",
        "reference_file_id": "src_1", "prompt": "参考背景，保留产品文字",
    })
    assert response.status_code == 200
    reference_detail = client.get(f"/api/task/{response.json()['task_id']}").json()
    assert reference_detail["mode"] == "reference"
    assert all(job["reference_urls"] == ["/api/files/src_1"] for job in reference_detail["jobs"])
    assert client.get(reference_detail["jobs"][0]["reference_urls"][0]).status_code == 200
    assert {job["source_id"] for job in reference_detail["jobs"]} == {"src_2", "src_3"}
    for job in reference_detail["jobs"]:
        assert job["source_filename"] == sources[job["source_id"]]["original_name"]
        assert job["prompt"] == store.get_job(job["id"])["prompt"]
        assert "参考背景，保留产品文字" in job["prompt"]
        assert "第一张输入图是当前待处理图片" in job["prompt"]
        assert "输出画布比例为 40:20" in job["prompt"]

    # Older multi-image tasks have no explicit mode; infer it from saved references.
    import json
    for recorded_task, expected in [(detail, "shared"), (reference_detail, "reference")]:
        saved_rule = json.loads(store.get_task(recorded_task["id"])["edit_rule"])
        assert saved_rule.pop("mode") == expected
        with store.transaction() as db:
            db.execute("UPDATE tasks SET edit_rule=? WHERE id=?", (json.dumps(saved_rule), recorded_task["id"]))
        assert client.get(f"/api/task/{recorded_task['id']}").json()["mode"] == expected
    listed = {task["id"]: task["mode"] for task in client.get("/api/tasks").json()["items"]}
    assert listed[detail["id"]] == "shared"
    assert listed[reference_detail["id"]] == "reference"

    multi_payload = {'source_ids': ['src_3'], 'mode': 'reference',
        'reference_file_ids': ['src_2', 'src_1'], 'prompt': '组合背景', 'aspect_ratios': ['original', '1:1']}
    assert client.post('/api/generate/preview', json=multi_payload).json()['images'] == 2
    response = client.post('/api/generate/multi-image', json=multi_payload)
    assert response.status_code == 200, response.text
    multi_detail = client.get(f"/api/task/{response.json()['task_id']}").json()
    assert multi_detail['user_prompt'] == '组合背景'
    assert all(job['user_prompt'] == '组合背景' for job in multi_detail['jobs'])
    assert all(job['reference_urls'] == ['/api/files/src_2', '/api/files/src_1'] for job in multi_detail['jobs'])
    history = client.get('/api/tasks').json()['items']
    assert next(task for task in history if task['id'] == multi_detail['id'])['user_prompt'] == '组合背景'

    row_payload = {'mode': 'reference', 'source_ids': ['src_1', 'src_2'], 'reference_file_ids': ['src_3'],
        'prompt': '全局默认', 'output_count': 2, 'rows': [
            {'id': 'row-a', 'source_id': 'src_1', 'prompt': '独立要求 A', 'aspect_ratios': ['1:1', '9:16'], 'output_count': 2, 'overridden_fields': ['prompt']},
            {'id': 'row-b', 'source_id': 'src_2', 'prompt': '独立要求 B', 'aspect_ratios': ['original'], 'output_count': 1}]}
    assert client.post('/api/generate/preview', json=row_payload).json()['images'] == 5
    response = client.post('/api/generate/multi-image', json=row_payload)
    assert response.status_code == 200, response.text
    row_detail = client.get(f"/api/task/{response.json()['task_id']}").json()
    assert row_detail['workspace']['rows'] == [{**row, 'overridden_fields': row.get('overridden_fields', [])} for row in row_payload['rows']]
    assert row_detail['workspace']['output_count'] == 2
    assert len(row_detail['jobs']) == 5
    assert [job['user_prompt'] for job in row_detail['jobs']] == ['独立要求 A'] * 4 + ['独立要求 B']
    assert [job['row_id'] for job in row_detail['jobs']] == ['row-a'] * 4 + ['row-b']
    rerun_row = {**row_payload['rows'][0], 'prompt': '整行重新生成'}
    rerun_url = f"/api/task/{row_detail['id']}/rows/rerun"
    for _ in range(2):
        response = client.post(rerun_url, json=rerun_row, headers={'Idempotency-Key': 'whole-row-retry'})
        assert response.status_code == 200, response.text
    after = client.get(f"/api/task/{row_detail['id']}").json()
    assert len(after['jobs']) == after['total_jobs'] == after['completed_jobs'] == 5
    assert after['status'] == 'completed'
    old_ids = {job['id'] for job in row_detail['jobs'] if job['row_id'] == 'row-a'}
    assert not old_ids.intersection(job['id'] for job in after['jobs'])
    assert len([job for job in after['jobs'] if job['row_id'] == 'row-b']) == 1
    assert all(job['user_prompt'] == '整行重新生成' for job in after['jobs'][-4:])
    assert [job['aspect_ratio'] for job in after['jobs'][-4:]] == ['1:1', '9:16', '1:1', '9:16']
    assert all(job['status'] == 'done' for job in after['jobs'][:5])
    # A second paid round replaces every previous generation, preserving the other row.
    response = client.post(rerun_url, json=rerun_row, headers={'Idempotency-Key': 'whole-row-retry-again'})
    assert response.status_code == 200, response.text
    latest = client.get(f"/api/task/{row_detail['id']}").json()
    assert latest['total_jobs'] == latest['completed_jobs'] == 5
    assert [job for job in latest['jobs'] if job['row_id'] == 'row-b'] == [job for job in after['jobs'] if job['row_id'] == 'row-b']
    previous_ids = {job['id'] for job in after['jobs'] if job['row_id'] == 'row-a'}
    assert not previous_ids.intersection(job['id'] for job in latest['jobs'])
    with ZipFile(io.BytesIO(client.get(f"/api/task/{row_detail['id']}/download").content)) as archive:
        assert archive.namelist() == [job['output_filename'] for job in latest['jobs']]

    free_payload = {'source_ids': ['src_1'], 'mode': 'free', 'prompt': '自由设计', 'output_count': 50}
    preview = client.post('/api/generate/preview', json=free_payload)
    assert preview.status_code == 200
    assert preview.json()['images'] == 50
    response = client.post('/api/generate/multi-image', json=free_payload)
    assert response.status_code == 200
    assert response.json()['total_jobs'] == 50
    free_id = response.json()['task_id']
    free_detail = client.get(f'/api/task/{free_id}').json()
    assert free_detail['mode'] == 'free'
    assert len(free_detail['jobs']) == 50
    with ZipFile(io.BytesIO(client.get(f'/api/task/{free_id}/download').content)) as archive:
        assert archive.namelist() == [f'图1-自由创作-{index:02d}.png' for index in range(1, 51)]
    for update in [{'source_ids': ['src_1', 'src_2']}, {'prompt': ' '}]:
        for endpoint in ['/api/generate/preview', '/api/generate/multi-image']:
            assert client.post(endpoint, json={**free_payload, **update}).status_code == 422
    multi_ratio_payload = {**free_payload, 'output_count': 2, 'aspect_ratios': ['9:16', '4:3']}
    assert client.post('/api/generate/preview', json=multi_ratio_payload).json()['images'] == 4
    response = client.post('/api/generate/multi-image', json=multi_ratio_payload)
    assert response.status_code == 200
    assert response.json()['total_jobs'] == 4
    rerun_task_id = response.json()['task_id']
    original_job = client.get(f'/api/task/{rerun_task_id}').json()['jobs'][0]
    rerun_url = f"/api/task/{rerun_task_id}/jobs/{original_job['id']}/rerun"
    rerun_headers = {'Idempotency-Key': 'edited-step-retry'}
    rerun = client.post(rerun_url, json={'prompt': '重新设计背景'}, headers=rerun_headers)
    assert rerun.status_code == 200
    assert client.post(rerun_url, json={'prompt': '重新设计背景'}, headers=rerun_headers).status_code == 200
    retried_jobs = client.get(f'/api/task/{rerun_task_id}').json()['jobs']
    assert len(retried_jobs) == 5
    assert retried_jobs[-1]['prompt'] == '重新设计背景'
    assert store.get_job(retried_jobs[-1]['id'])['input_path'] == sources['src_1']['path']
    assert retried_jobs[-1]['output_filename'] != original_job['output_filename']
    text_payload = {'mode': 'free', 'prompt': '山水画', 'output_count': 2, 'aspect_ratios': ['1:1', '9:16']}
    assert client.post('/api/generate/preview', json=text_payload).json()['images'] == 4
    response = client.post('/api/generate/multi-image', json=text_payload)
    assert response.status_code == 200, response.text
    text_task = response.json()['task_id']
    text_jobs = client.get(f'/api/task/{text_task}').json()['jobs']
    assert len(text_jobs) == 4
    assert all(job['source_id'] == '' for job in text_jobs)
    response = client.post(f"/api/task/{text_task}/jobs/{text_jobs[0]['id']}/rerun", json={'prompt': '新的山水画'}, headers={'Idempotency-Key': 'text-rerun'})
    assert response.status_code == 200, response.text
    newest = store.get_jobs(text_task)[-1]
    assert newest['input_path'] == ''
    assert newest['prompt'] == '新的山水画'
    assert client.get(f'/api/task/{text_task}/download').status_code == 200


def test_text_to_image_execution_uses_generation_api(tmp_path):
    import base64
    from backend.services.image_editor import ImageEditor
    buffer = io.BytesIO()
    Image.new('RGB', (16, 16), 'green').save(buffer, 'PNG')
    calls = []

    async def generate(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(buffer.getvalue()).decode())])

    editor = ImageEditor(SimpleNamespace(images=SimpleNamespace(generate=generate)),
        SimpleNamespace(resolved_model=lambda _: 'image-model'), tmp_path / 'snapshots', tmp_path / 'output')
    payload = MultiImageRequest(mode='free', prompt='山水画', output_count=2, aspect_ratios=['original', '9:16'])
    ids, jobs, chains, rule = plan_multi_image(payload, {}, {}, tmp_path)
    assert ids == [] and len(jobs) == 4
    store = TaskStore(tmp_path / 'text.db')
    store.create_batch('text', ids, rule, jobs)
    manager = TaskManager(store, editor, tmp_path, 2, 10, 0)

    async def run():
        await manager.create_batch('text', chains, rule)
        await manager.running_tasks['text']

    asyncio.run(run())
    assert store.get_task('text')['status'] == 'completed'
    assert len(calls) == 4
    assert all('image' not in call and 'mask' not in call for call in calls)
    assert {call['size'] for call in calls} == {'1024x1024', '1024x1536'}
    for job in store.get_jobs('text'):
        assert job['input_path'] == ''
        assert Path(job['output_path']).is_file()


@pytest.mark.parametrize('mode', ['shared', 'reference', 'prompt_group'])
def test_other_modes_still_require_source_image(mode):
    with pytest.raises(ValueError):
        MultiImageRequest(mode=mode, prompt='test')
