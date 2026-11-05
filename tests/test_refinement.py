import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from PIL import Image

from backend.services import credits
from backend.services.refinement import prepare
from backend.services.task_manager import TaskManager
from tests.test_v4_credits import ledger
from tests.test_v4_migrations import postgres_store


def test_whole_row_retry_charges_each_image_and_rejects_insufficient_balance(ledger, tmp_path):
    from backend.models.schemas import CreationRow
    from backend.services.refinement import prepare_row
    original = dict(id='original', source_id='', step='custom_free_1_original', prompt='old',
                    mask_path='', input_path='', status='failed')
    rule = {'multi_image': True, 'text_to_image': True, 'outputs': {'original': {'row_id': 'row'}}}
    ledger.create_batch('row_task', [], rule, [original], owner_id='user')
    with ledger.transaction() as db:
        db.execute("UPDATE tasks SET status='failed',billable=1 WHERE id='row_task'")
    row = CreationRow(id='row', prompt='new', aspect_ratios=['1:1', '9:16'], output_count=1)
    assert prepare_row(ledger, 'row_task', row, 'row-paid', tmp_path)
    assert not prepare_row(ledger, 'row_task', row, 'row-paid', tmp_path)
    balance = credits.balance(ledger, 'user')
    assert balance['available'] == 1 and balance['frozen'] == 2
    new_jobs = ledger.get_jobs('row_task')[1:]
    for job in new_jobs:
        ledger.update_job(job['id'], status='done')
    assert ledger.finalize_task('row_task') == 'completed'
    saved_rule = json.loads(ledger.get_task('row_task')['edit_rule'])
    assert saved_rule['outputs']['original']['superseded'] is True
    assert all(not saved_rule['outputs'][job['id']].get('superseded') for job in new_jobs)
    # Historical failures cannot be retried and charged by the bulk retry action.
    with pytest.raises(HTTPException) as error:
        credits.retry(ledger, 'user', 'row_task', None, 'retry-hidden')
    assert error.value.status_code == 409
    assert credits.balance(ledger, 'user')['frozen'] == 0
    assert credits.balance(ledger, 'user')['available'] == 1
    with pytest.raises(HTTPException) as error:
        prepare_row(ledger, 'row_task', row, 'row-unaffordable', tmp_path)
    assert error.value.status_code == 402
    assert len(ledger.get_jobs('row_task')) == 3
    assert json.loads(ledger.get_task('row_task')['edit_rule']) == saved_rule


def test_retry_keeps_task_and_other_results_and_uses_original_image(ledger, tmp_path):
    source = tmp_path / 'source.png'
    Image.new('RGB', (20, 10), 'red').save(source)
    from backend.db.task_store import utc_now
    ledger.register_file(dict(id='source', original_name='source.png', path=str(source), mime_type='image/png', width=20, height=10, size=source.stat().st_size, created_at=utc_now()))
    result = tmp_path / 'result.png'
    Image.new('RGB', (16, 12), 'blue').save(result)
    jobs = [dict(id='good', source_id='source', step='custom_original', prompt='old', mask_path='', input_path='missing', status='done', output_path=str(result)),
            dict(id='failed', source_id='source', step='custom_original', prompt='old', mask_path='', input_path='missing', status='failed')]
    rule = {'multi_image': True, 'size': 'auto', 'quality': 'high', 'output_format': 'png', 'reference_paths': [str(source)], 'outputs': {'good': {'variant': True, 'width': 16, 'height': 12}}}
    ledger.create_batch('task', ['source'], rule, jobs, owner_id='user')
    with ledger.transaction() as db:
        db.execute("UPDATE tasks SET status='partial_failed',billable=1 WHERE id='task'")
    assert prepare(ledger, 'task', 'good', 'fix edge', 'refine-key', tmp_path)
    assert not prepare(ledger, 'task', 'good', 'fix edge', 'refine-key', tmp_path)
    assert credits.balance(ledger, 'user')['frozen'] == 1
    with pytest.raises(HTTPException):
        prepare(ledger, 'task', 'good', 'another', 'another-key', tmp_path)
    assert ledger.count_tasks('user') == 1
    calls = []
    class Editor:
        async def edit(self, **kwargs):
            calls.append(kwargs)
            return result, None
    async def run():
        manager = TaskManager(ledger, Editor(), tmp_path, 3, 3, 0)
        chains = {'source': [dict(job) for job in ledger.get_jobs('task')]}
        await manager.create_batch('task', chains, json.loads(ledger.get_task('task')['edit_rule']))
        await manager.running_tasks['task']
    asyncio.run(run())
    assert len(calls) == 1
    assert calls[0]['input_path'] == source
    assert calls[0]['prompt'] == 'fix edge'
    assert calls[0]['reference_paths'] == [source]
    assert ledger.get_job('good')['output_path'] == str(result)
    assert ledger.get_job('failed')['status'] == 'failed'
    assert ledger.get_job('failed')['retry_count'] == 0
    assert credits.balance(ledger, 'user')['available'] == 2
    assert credits.balance(ledger, 'user')['frozen'] == 0
    # Retrying the newly generated step still uses the original source.
    repeated = next(j for j in ledger.get_jobs('task') if j['step'] == 'custom_retry')
    assert prepare(ledger, 'task', repeated['id'], repeated['prompt'], 'retry-again-key', tmp_path)
    asyncio.run(run())
    assert len(calls) == 2
    assert calls[1]['input_path'] == source
    assert calls[1]['prompt'] == 'fix edge'
    assert calls[1]['reference_paths'] == [source]
