"""Retry image steps from their original source."""
import json
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image

from backend.db.task_store import utc_now
from backend.services import credits
from backend.services.media_storage import scoped, local_file, available
from backend.services.mask_generator import create_mask


def prepare_row(store, task_id, row, key, data_dir):
    """Replace a creation row's visible results, retaining its billing history."""
    from backend.models.schemas import MultiImageRequest
    from backend.services.multi_image import plan_multi_image
    from backend.services.subscriptions import check_processing_limit
    digest = credits.fingerprint({'task_id': task_id, 'row': row.model_dump()})
    with store.transaction() as db:
        credits.begin(db)
        task = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if credits.previous(db, task['owner_id'], 'row_rerun', key, digest):
            return False
        if task['status'] not in ('completed', 'partial_failed', 'failed', 'cancelled'):
            raise HTTPException(409, '请等待当前任务结束后再重试步骤')
        rule = json.loads(task['edit_rule'])
        if not rule.get('multi_image') or rule.get('generation_kind') == 'video':
            raise HTTPException(422, '此任务不支持整行图片重试')
        originals = db.execute('SELECT * FROM jobs WHERE task_id=?', (task_id,)).fetchall()
        outputs = rule.get('outputs', {})
        replaced = [job for job in originals if job['source_id'] == row.source_id and (
            outputs.get(job['id'], {}).get('row_id') == row.id or
            (not outputs.get(job['id'], {}).get('row_id') and row.id == (job['source_id'] or 'free'))
        )]
        if not replaced:
            raise HTTPException(422, '只能重试此任务已有的步骤')
        paths = rule.get('display_reference_paths', rule.get('reference_paths', []))
        files = {file['id']: dict(file) for file in db.execute('SELECT * FROM files').fetchall()
                 if file['path'] in paths or file['id'] == row.source_id}
        by_path = {file['path']: file['id'] for file in files.values()}
        if any(path not in by_path for path in paths) or (row.source_id and row.source_id not in files):
            raise HTTPException(409, '原图片或参考图不存在，无法重试')
        refs = [by_path[path] for path in paths]
        payload = MultiImageRequest(mode='reference' if row.source_id and refs else 'shared' if row.source_id else 'free',
            source_ids=[row.source_id] if row.source_id else [], reference_file_ids=refs, rows=[row])
        if task['billable']:
            check_processing_limit(db, task['owner_id'], payload)
        try:
            _, jobs, _, planned = plan_multi_image(payload, files, {}, data_dir)
        except (ValueError, OSError) as exc:
            raise HTTPException(422, str(exc)) from exc
        now = utc_now()
        sequence = db.execute('SELECT COALESCE(MAX(sequence),0) FROM jobs WHERE task_id=?', (task_id,)).fetchone()[0]
        for index, job in enumerate(jobs, 1):
            output = planned['outputs'][job['id']]
            output['source_retry'] = True
            output['filename'] = f"{Path(output['filename']).stem}-重试-{job['id'][-8:]}.png"
            rule.setdefault('outputs', {})[job['id']] = output
            db.execute('''INSERT INTO jobs (id,task_id,source_id,step,target_id,status,prompt,mask_path,input_path,output_path,sequence,created_at,updated_at)
                VALUES (?,?,?,?,?,'pending',?,?,?,'',?,?,?)''',
                (job['id'], task_id, job['source_id'], job['step'], job.get('target_id'), job['prompt'],
                 job['mask_path'], job['input_path'], sequence + index, now, now))
        job_ids = [job['id'] for job in jobs]
        if task['billable']:
            credits.reserve(db, task['owner_id'], job_ids)
        for job in replaced:
            rule.setdefault('outputs', {}).setdefault(job['id'], {})['superseded'] = True
        rule['execution_job_ids'] = job_ids
        db.execute("UPDATE tasks SET status='queued',error=NULL,auto_retry_count=0,edit_rule=?,updated_at=? WHERE id=?", (json.dumps(rule), now, task_id))
        credits.record_request(db, task['owner_id'], 'row_rerun', key, digest, task_id)
    return True


@scoped
def prepare(store, task_id, job_id, prompt, key, data_dir):
    digest = credits.fingerprint({'task_id': task_id, 'job_id': job_id, 'prompt': prompt})
    with store.transaction() as db:
        credits.begin(db)
        task = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if credits.previous(db, task['owner_id'], 'refine', key, digest):
            return False
        if task['status'] not in ('completed', 'partial_failed', 'failed', 'cancelled'):
            raise HTTPException(409, '请等待当前任务结束后再重试')
        original = db.execute("SELECT * FROM jobs WHERE id=? AND task_id=? AND status='done'", (job_id, task_id)).fetchone()
        if not original:
            raise HTTPException(409, '只能重试已完成的图片步骤')
        rule = json.loads(task['edit_rule'])
        if not rule.get('multi_image'):
            raise HTTPException(409, '此历史任务暂不支持编辑提示词后重试')
        source = db.execute('SELECT path FROM files WHERE id=?', (original['source_id'],)).fetchone()
        text_to_image = rule.get('text_to_image', False)
        if not text_to_image and (not source or not available(source['path'])):
            raise HTTPException(409, '原待处理图不存在，无法重试')
        ident = 'rerun_' + uuid4().hex
        width, height = 1024, 1024
        if not text_to_image:
            with Image.open(local_file(source['path'])) as image:
                width, height = image.size
        mask = data_dir / 'masks' / (ident + '.png')
        if text_to_image:
            mask = ''
        elif original['mask_path'] and available(original['mask_path']):
            mask = Path(original['mask_path'])
        else:
            create_mask(width, height, (0, 0, width, height), mask)
        output = dict(rule.get('outputs', {}).get(job_id, {}))
        output.pop('refinement', None)
        output.update(variant=True, source_retry=True, parent_job_id=job_id, user_prompt=prompt,
                      filename=f"{Path(output.get('filename', job_id)).stem}-重试-{ident[-6:]}.png")
        output.setdefault('width', width)
        output.setdefault('height', height)
        rule.setdefault('outputs', {})[ident] = output
        rule['execution_job_ids'] = [ident]
        now = utc_now()
        sequence = db.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM jobs WHERE task_id=?', (task_id,)).fetchone()[0]
        db.execute('''INSERT INTO jobs (id,task_id,source_id,step,status,prompt,mask_path,input_path,output_path,sequence,created_at,updated_at)
            VALUES (?,?,?,'custom_retry','pending',?,?,?,'',?,?,?)''',
            (ident, task_id, original['source_id'], prompt, str(mask), '' if text_to_image else source['path'], sequence, now, now))
        if task['billable']:
            credits.reserve(db, task['owner_id'], [ident])
        db.execute("UPDATE tasks SET status='queued',error=NULL,auto_retry_count=0,edit_rule=?,updated_at=? WHERE id=?", (json.dumps(rule), now, task_id))
        credits.record_request(db, task['owner_id'], 'refine', key, digest, task_id)
    return True
