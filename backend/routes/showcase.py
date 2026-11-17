import json
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ConfigDict

from backend.db.task_store import utc_now
from backend.services.access import require_admin, current_user
from backend.services import credits
from backend.services.thumbnails import thumbnail_path
from backend.services.media_storage import available, file_response
from backend.services.registration import amount

router = APIRouter(tags=['showcase'])


@router.get('/api/public/config')
def config(request: Request):
    with request.app.state.store.transaction() as db:
        return {'registration_credits': amount(db)}


@router.get('/api/account/home')
def home(request: Request):
    user = current_user(request)
    with request.app.state.store.transaction() as db:
        row = db.execute('SELECT has_created FROM users WHERE id=?', (user['id'],)).fetchone()
        # Also catches the first successful result while a larger task is still running.
        if not row['has_created'] and db.execute("SELECT 1 FROM tasks t JOIN jobs j ON j.task_id=t.id WHERE t.owner_id=? AND j.status='done' AND j.step LIKE 'custom_%' LIMIT 1", (user['id'],)).fetchone():
            db.execute('UPDATE users SET has_created=1 WHERE id=?', (user['id'],))
            return {'has_created': True}
        return {'has_created': bool(row['has_created'])}


def audit(db, actor, action, target):
    db.execute('INSERT INTO audit_logs VALUES (?,?,?,?,?,?,?)', (uuid4().hex, actor['id'], action, target, '优秀案例', '{}', utc_now()))


def public_task(request, task_id):
    store = request.app.state.store
    task = store.get_task(task_id)
    if not task or not task['showcase_at'] or task['status'] != 'completed':
        raise HTTPException(404, '案例不存在或已下架')
    rule = json.loads(task['edit_rule'])
    jobs = [j for j in store.get_jobs(task_id) if not rule.get('outputs', {}).get(j['id'], {}).get('superseded')]
    if not any(j['status'] == 'done' and available(j['output_path']) for j in jobs):
        raise HTTPException(404, '案例结果不存在')
    return task, rule, jobs


def case_resources(request, task_id, rule, jobs):
    store = request.app.state.store
    ids = set(json.loads(store.get_task(task_id)['source_ids']))
    ids.update(j['source_id'] for j in jobs if j['source_id'])
    ids.update((rule.get('workspace') or {}).get('reference_file_ids', []))
    for meta in rule.get('outputs', {}).values():
        ids.update(meta.get('reference_file_ids', []))
    paths = rule.get('display_reference_paths', rule.get('reference_paths', []))
    with store.transaction() as db:
        for path in paths:
            ids.update(r['id'] for r in db.execute('SELECT id FROM files WHERE path=?', (path,)))
    resources = {r['id']: Path(r['path']) for r in store.get_files(list(ids)).values()}
    resources.update({j['id']: Path(j['output_path']) for j in jobs if j['status'] == 'done' and j['output_path']})
    return resources


def case_data(request, task_id):
    from backend.services.user_prompt import job_user_prompt
    task, rule, jobs = public_task(request, task_id)
    resources = case_resources(request, task_id, rule, jobs)
    def url(ident):
        return f'/api/cases/{task_id}/assets/{ident}' if ident in resources and available(resources[ident]) else None
    reference_ids = (rule.get('workspace') or {}).get('reference_file_ids', [])
    if not reference_ids:
        paths = rule.get('display_reference_paths', rule.get('reference_paths', []))
        reference_ids = [ident for ident, path in resources.items() if str(path) in paths]
    from backend.services.references import chinese_number, selected_references
    labels = {url(ident): '参考图' + chinese_number(i + 1) for i, ident in enumerate(reference_ids)}
    views = []
    for job in jobs:
        meta = rule.get('outputs', {}).get(job['id'], {})
        prompt = meta.get('user_prompt', job_user_prompt(rule, job))
        selected = meta.get('reference_file_ids')
        if selected is None:
            selected = selected_references(prompt, reference_ids) if (rule.get('workspace') or {}).get('rows') else reference_ids
        views.append({'id': job['id'], 'status': job['status'], 'source_url': url(job['source_id']),
                      'output_url': url(job['id']), 'user_prompt': prompt,
                      'reference_urls': [u for ident in selected if (u := url(ident))],
                      'aspect_ratio': meta.get('aspect_ratio'), 'media_type': rule.get('generation_kind', 'image')})
    return {'id': task_id, 'status': task['status'], 'created_at': task['created_at'],
            'showcase_at': task['showcase_at'], 'title': task['showcase_title'] or '优秀创作案例', 'mode': rule.get('mode'), 'read_only': True,
            'prompt': rule.get('user_prompt', ''), 'reference_labels': labels, 'jobs': views}


@router.get('/api/cases')
def cases(request: Request, offset: int = 0, limit: int = 5, featured: bool = False):
    if offset < 0 or not 1 <= limit <= 20:
        raise HTTPException(422, '分页参数无效')
    with request.app.state.store.transaction() as db:
        ids = [r['id'] for r in db.execute("SELECT id FROM tasks WHERE showcase_at IS NOT NULL AND status='completed' ORDER BY showcase_at DESC,id")]
    items = []
    for ident in ids:
        try:
            data = case_data(request, ident)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            continue
        _, rule, jobs = public_task(request, ident)
        rows = (rule.get('workspace') or {}).get('rows') or []
        outputs = rule.get('outputs', {})
        first_row = rows[0]['id'] if rows else outputs.get(jobs[0]['id'], {}).get('row_id')
        if first_row:
            group = [view for job, view in zip(jobs, data['jobs']) if outputs.get(job['id'], {}).get('row_id') == first_row]
        else:
            first = jobs[0]
            group = [view for job, view in zip(jobs, data['jobs']) if job['source_id'] == first['source_id']
                     and (rule.get('mode') != 'prompt_group' or job['step'] == first['step'])]
        if not group:
            continue
        output = group[0]
        result_urls = [view['output_url'] for view in group if view['status'] == 'done' and view['output_url']][:3]
        items.append({'id': ident, 'title': data['title'], 'description': output['user_prompt'] or data['prompt'],
                      'reference_urls': output['reference_urls'][:3], 'result_urls': result_urls,
                      'source_url': output['source_url'],
                      'image_url': next(iter(result_urls), None), 'preview_url': next(iter(result_urls), None), 'media_type': output['media_type']})
    return {'items': items[offset:offset+limit], 'total': len(items)}


@router.get('/api/cases/{task_id}')
def case_detail(task_id: str, request: Request):
    data = case_data(request, task_id)
    task, rule, jobs = public_task(request, task_id)
    from backend.services.attempts import task_durations
    durations = task_durations(request.app.state.store, task_id)
    resources = case_resources(request, task_id, rule, jobs)
    def asset(ident):
        return f'/api/cases/{task_id}/assets/{ident}'
    files = request.app.state.store.get_files(list(resources))
    public_jobs = []
    for job, display in zip(jobs, data['jobs']):
        meta = rule.get('outputs', {}).get(job['id'], {})
        public_jobs.append({**display, 'task_id': task_id, 'source_id': job['source_id'],
                           'source_filename': files[job['source_id']]['original_name'] if job['source_id'] in files else None,
                           'row_id': meta.get('row_id'), 'creation_index': meta.get('creation_index'),
                           'step': job['step'], 'target_id': job['target_id'], 'retry_count': job['retry_count'],
                           'cancel_requested': False, 'error': None, 'duration_seconds': durations.get(job['id'])})
    snapshot = rule.get('workspace')
    if snapshot:
        snapshot = {key: snapshot[key] for key in ('rows', 'source_ids', 'reference_file_ids', 'prompt', 'aspect_ratios', 'output_count', 'generation_mode') if key in snapshot}
    return {**data, 'generation_mode': rule.get('generation_mode', 'standard'), 'jobs': public_jobs, 'workspace': snapshot, 'user_prompt': data['prompt'],
            'file_urls': {ident: asset(ident) for ident in files},
            'total_jobs': len(jobs), 'completed_jobs': sum(j['status'] == 'done' for j in jobs),
            'failed_jobs': sum(j['status'] == 'failed' for j in jobs), 'cancelled_jobs': sum(j['status'] == 'cancelled' for j in jobs),
            'progress': 1, 'auto_retry_count': task['auto_retry_count']}


@router.get('/api/cases/{task_id}/assets/{asset_id}')
def case_asset(task_id: str, asset_id: str, request: Request, preview: bool = False):
    _, rule, jobs = public_task(request, task_id)
    path = case_resources(request, task_id, rule, jobs).get(asset_id)
    if path is None or not available(path):
        raise HTTPException(404, '案例资源不存在')
    if preview and path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
        path = thumbnail_path(path, request.app.state.settings.data_dir / 'case-previews', edge=1600)
    return file_response(path, headers={'Cache-Control': 'private, no-store'})


class ShowcaseInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool
    title: str | None = Field(default=None, max_length=100)


@router.put('/api/admin/tasks/{task_id}/showcase')
def set_showcase(task_id: str, payload: ShowcaseInput, request: Request):
    actor = require_admin(request)
    store = request.app.state.store
    with store.transaction() as db:
        credits.begin(db)
        task = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, '任务不存在')
        if payload.enabled:
            rule = json.loads(task['edit_rule'])
            jobs = db.execute("SELECT * FROM jobs WHERE task_id=? AND status='done'", (task_id,)).fetchall()
            if task['status'] != 'completed' or not any(j['output_path'] and available(j['output_path']) and not rule.get('outputs', {}).get(j['id'], {}).get('superseded') for j in jobs):
                raise HTTPException(409, '只能将已完成且有有效生成结果的任务设为优秀案例')
        value = (task['showcase_at'] or utc_now()) if payload.enabled else None
        title = task['showcase_title'] if payload.title is None else payload.title.strip()
        db.execute('UPDATE tasks SET showcase_at=?,showcase_title=? WHERE id=?', (value, title, task_id))
        action = ('case_update' if task['showcase_at'] else 'case_publish') if payload.enabled else 'case_unpublish'
        audit(db, actor, action, task_id)
    return {'id': task_id, 'is_showcase': payload.enabled, 'showcase_title': title}


class RegistrationSettings(BaseModel):
    registration_credits: int = Field(strict=True, ge=0, le=10000000)


@router.get('/api/admin/registration-settings')
def registration_settings(request: Request):
    require_admin(request)
    return config(request)


@router.put('/api/admin/registration-settings')
def save_registration_settings(payload: RegistrationSettings, request: Request):
    actor = require_admin(request)
    with request.app.state.store.transaction() as db:
        credits.begin(db)
        before = amount(db)
        db.execute("UPDATE system_settings SET value=? WHERE key='registration_credits'", (str(payload.registration_credits),))
        db.execute('INSERT INTO audit_logs VALUES (?,?,?,?,?,?,?)', (uuid4().hex, actor['id'], 'registration_settings', 'registration_credits', '注册赠送积分', json.dumps({'before': before, 'after': payload.registration_credits}), utc_now()))
    return payload.model_dump()
