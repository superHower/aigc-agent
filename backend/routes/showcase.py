import json
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ConfigDict
from starlette.concurrency import run_in_threadpool

from backend.db.task_store import utc_now
from backend.services.access import require_admin, current_user
from backend.services import credits
from backend.services.file_storage import validate_image_bytes, MAX_SOURCE_BYTES
from backend.services.thumbnails import thumbnail_path
from backend.services.registration import amount

router = APIRouter(tags=['showcase'])


class CaseInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(default='', max_length=5000)
    published: bool = False
    featured: bool = False
    sort_order: int = Field(default=0, ge=0, le=100000, strict=True)


def view(row):
    return {key: row[key] for key in ('id', 'title', 'description', 'published', 'featured', 'sort_order', 'created_at', 'updated_at')} | {
        'image_url': f"/api/cases/{row['id']}/image?v={row['updated_at']}",
        'preview_url': f"/api/cases/{row['id']}/image?preview=true&v={row['updated_at']}",
    }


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


@router.get('/api/cases')
def cases(request: Request, offset: int = 0, limit: int = 5, featured: bool = False):
    if offset < 0 or not 1 <= limit <= 20:
        raise HTTPException(422, '分页参数无效')
    where = 'WHERE published=1' + (' AND featured=1' if featured else '')
    with request.app.state.store.transaction() as db:
        rows = db.execute(f'SELECT * FROM showcase_cases {where} ORDER BY sort_order,created_at DESC,id LIMIT ? OFFSET ?', (limit, offset)).fetchall()
        total = db.execute(f'SELECT COUNT(*) FROM showcase_cases {where}').fetchone()[0]
    return {'items': [view(row) for row in rows], 'total': total}


@router.get('/api/admin/cases')
def admin_cases(request: Request):
    require_admin(request)
    with request.app.state.store.transaction() as db:
        return {'items': [view(row) for row in db.execute('SELECT * FROM showcase_cases ORDER BY sort_order,created_at DESC,id').fetchall()]}


@router.get('/api/cases/{case_id}/image')
def case_image(case_id: str, request: Request, preview: bool = False):
    with request.app.state.store.transaction() as db:
        row = db.execute('SELECT * FROM showcase_cases WHERE id=?', (case_id,)).fetchone()
    if not row:
        raise HTTPException(404, '案例不存在')
    if not row['published']:
        require_admin(request)
    path = Path(row['image_path'])
    if not path.is_file():
        raise HTTPException(404, '图片不存在')
    if preview:
        # Screenshots need more resolution than ordinary image thumbnails.
        path = thumbnail_path(path, request.app.state.settings.data_dir / 'case-previews', edge=1600)
    return FileResponse(path, headers={'Cache-Control': 'private, no-cache'})


def audit(db, actor, action, target):
    db.execute('INSERT INTO audit_logs VALUES (?,?,?,?,?,?,?)', (uuid4().hex, actor['id'], action, target, '优秀案例管理', '{}', utc_now()))


@router.post('/api/admin/cases', status_code=201)
async def create_case(request: Request, file: UploadFile = File(...)):
    actor = require_admin(request)
    data = await file.read(MAX_SOURCE_BYTES + 1)
    try:
        image, _ = await run_in_threadpool(validate_image_bytes, data, file.filename or 'case.png')
    except (ValueError, OSError) as exc:
        raise HTTPException(422, str(exc)) from exc
    ident = uuid4().hex
    root = request.app.state.settings.data_dir / 'cases'
    root.mkdir(parents=True, exist_ok=True)
    path = root / (ident + '.png')
    try:
        await run_in_threadpool(image.save, path, format='PNG')
        with request.app.state.store.transaction() as db:
            now = utc_now()
            db.execute('INSERT INTO showcase_cases VALUES (?,?,?,?,0,0,0,?,?)', (ident, '未命名案例', '', str(path), now, now))
            audit(db, actor, 'case_create', ident)
            row = db.execute('SELECT * FROM showcase_cases WHERE id=?', (ident,)).fetchone()
    except Exception:
        path.unlink(missing_ok=True)
        raise
    finally:
        image.close()
    return view(row)


@router.put('/api/admin/cases/{case_id}')
def update_case(case_id: str, payload: CaseInput, request: Request):
    actor = require_admin(request)
    with request.app.state.store.transaction() as db:
        if not db.execute('SELECT 1 FROM showcase_cases WHERE id=?', (case_id,)).fetchone():
            raise HTTPException(404, '案例不存在')
        db.execute('UPDATE showcase_cases SET title=?,description=?,published=?,featured=?,sort_order=?,updated_at=? WHERE id=?',
                   (payload.title, payload.description, int(payload.published), int(payload.featured), payload.sort_order, utc_now(), case_id))
        audit(db, actor, 'case_update', case_id)
        return view(db.execute('SELECT * FROM showcase_cases WHERE id=?', (case_id,)).fetchone())


@router.delete('/api/admin/cases/{case_id}')
def delete_case(case_id: str, request: Request):
    actor = require_admin(request)
    with request.app.state.store.transaction() as db:
        if not db.execute('SELECT 1 FROM showcase_cases WHERE id=?', (case_id,)).fetchone():
            raise HTTPException(404, '案例不存在')
        db.execute('DELETE FROM showcase_cases WHERE id=?', (case_id,))
        audit(db, actor, 'case_delete', case_id)
    return {'ok': True}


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
