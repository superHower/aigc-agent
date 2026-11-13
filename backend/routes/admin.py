import json
from datetime import date, timedelta
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from backend.db.task_store import utc_now
from backend.services.access import require_admin
from backend.services.identity import auth_transaction

router = APIRouter(prefix='/api/admin', tags=['admin'])


@router.get('/users')
def users(request: Request, limit: int = 50, offset: int = 0, email: str = '', query: str = Query('', max_length=254), category: str = '', plan_id: str = '', sort: str = 'created', start_date: date | None = None, end_date: date | None = None, timezone_offset: int = Query(0, ge=-840, le=840)):
    require_admin(request)
    if not 1 <= limit <= 100 or offset < 0:
        raise HTTPException(422, '分页参数不正确')
    from backend.services.business_analytics import bounds, list_people
    last = end_date or date.today()
    start, end = bounds(start_date or last-timedelta(days=6), last, timezone_offset)
    return list_people(request.app.state.store, start, end, limit, offset, query, email, category, plan_id, sort)


@router.get('/user-analytics')
def user_analytics(request: Request, start_date: date, end_date: date, timezone_offset: int = Query(0, ge=-840, le=840)):
    require_admin(request)
    from backend.services.business_analytics import audience, bounds
    return audience(request.app.state.store, *bounds(start_date, end_date, timezone_offset))


@router.get('/users/{user_id}/detail')
def user_detail(user_id: str, request: Request, start_date: date, end_date: date, timezone_offset: int = Query(0, ge=-840, le=840)):
    require_admin(request)
    from backend.services.business_analytics import bounds, list_people, instant
    start, end = bounds(start_date, end_date, timezone_offset)
    store = request.app.state.store
    people = list_people(store, start, end, person=user_id)
    if not people['items']:
        raise HTTPException(404, '用户不存在')
    trend = { (start+timedelta(days=i)).date(): 0 for i in range((end-start).days) }
    with store.transaction() as db:
        tasks = [dict(r) for r in db.execute('SELECT id,status,created_at FROM tasks WHERE owner_id=? ORDER BY created_at DESC,id LIMIT 10', (user_id,))]
        orders = [dict(r) for r in db.execute('SELECT id,package_name,price_cents,status,credited_at,created_at FROM orders WHERE user_id=? ORDER BY created_at DESC,id LIMIT 10', (user_id,))]
        entries = [dict(r) for r in db.execute('SELECT id,event,available_delta,frozen_delta,created_at FROM credit_entries WHERE user_id=? ORDER BY created_at DESC,id LIMIT 20', (user_id,))]
        for row in db.execute("SELECT created_at,frozen_delta FROM credit_entries WHERE user_id=? AND event='settle' AND julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?)", (user_id, start.isoformat(), end.isoformat())):
            trend[instant(row['created_at']).astimezone(start.tzinfo).date()] += -row['frozen_delta']
    return dict(user=people['items'][0], tasks=tasks, orders=orders, entries=entries, trend=[dict(label=d.strftime('%m-%d'), consumed=v) for d,v in trend.items()])


class EmailBinding(BaseModel):
    email: str


@router.put('/users/{user_id}/email')
def bind_email(user_id: str, payload: EmailBinding, request: Request):
    actor = require_admin(request)
    from backend.services.identity import email
    try:
        address = email(payload.email)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    with request.app.state.store.transaction() as db:
        auth_transaction(db)
        if not db.execute('SELECT id FROM users WHERE id=?', (user_id,)).fetchone():
            raise HTTPException(404, '用户不存在')
        if db.execute('SELECT id FROM users WHERE email=? AND id<>?', (address, user_id)).fetchone():
            raise HTTPException(409, '邮箱已被使用')
        db.execute('UPDATE users SET email=? WHERE id=?', (address, user_id))
        db.execute('UPDATE sessions SET revoked_at=? WHERE user_id=?', (utc_now(), user_id))
        db.execute('INSERT INTO audit_logs VALUES (?,?,?,?,?,?,?)', (uuid4().hex, actor['id'], 'bind_email', user_id, '绑定登录邮箱', json.dumps({'email': address}), utc_now()))
    return {'ok': True}


class MembershipAssignment(BaseModel):
    plan_id: str


@router.post('/users/{user_id}/membership')
def assign_membership(user_id: str, payload: MembershipAssignment, request: Request):
    actor = require_admin(request)
    from backend.services import credits, orders, subscriptions
    key = credits.require_key(request)
    params = {'user_id': user_id, 'plan_id': payload.plan_id}
    with request.app.state.store.transaction() as db:
        credits.begin(db)
        if not db.execute('SELECT id FROM users WHERE id=?', (user_id,)).fetchone():
            raise HTTPException(404, '用户不存在')
        if not orders.previous(db, actor['id'], 'membership', key, params):
            expires = subscriptions.assign(db, user_id, payload.plan_id)
            orders.record(db, actor['id'], 'membership', key, params, user_id)
            db.execute('INSERT INTO audit_logs VALUES (?,?,?,?,?,?,?)', (uuid4().hex, actor['id'], 'membership_assign', user_id, '设置会员', json.dumps(params), utc_now()))
        else:
            expires = db.execute('SELECT membership_expires_at FROM users WHERE id=?', (user_id,)).fetchone()['membership_expires_at']
    return {'expires_at': expires}


class UserStatus(BaseModel):
    disabled: bool
    reason: str = Field(min_length=1, max_length=500)


@router.post('/users/{user_id}/status')
def status(user_id: str, payload: UserStatus, request: Request):
    actor = require_admin(request)
    if not payload.reason.strip():
        raise HTTPException(422, '请填写操作原因')
    with request.app.state.store.transaction() as db:
        auth_transaction(db)
        user = db.execute('SELECT id,role,disabled FROM users WHERE id=?', (user_id,)).fetchone()
        if not user:
            raise HTTPException(404, '用户不存在')
        if user['role'] == 'admin':
            raise HTTPException(403, '此入口不允许禁用管理员')
        db.execute('UPDATE users SET disabled=? WHERE id=?', (int(payload.disabled), user_id))
        if payload.disabled:
            db.execute('UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL', (utc_now(), user_id))
        db.execute('INSERT INTO audit_logs VALUES (?,?,?,?,?,?,?)', (uuid4().hex, actor['id'], 'user_status', user_id, payload.reason.strip(), json.dumps({'before': user['disabled'], 'after': payload.disabled}), utc_now()))
    return {'ok': True}


class PasswordReset(BaseModel):
    password: str = Field(min_length=8, max_length=64)
    reason: str = Field(min_length=1, max_length=500)


@router.post('/users/{user_id}/reset-password')
def reset_user_password(user_id: str, payload: PasswordReset, request: Request):
    actor = require_admin(request)
    if not payload.reason.strip():
        raise HTTPException(422, '请填写核实身份和重置原因')
    from backend.services.passwords import hash_password
    password_hash = hash_password(payload.password)
    with request.app.state.store.transaction() as db:
        auth_transaction(db)
        user = db.execute('SELECT role FROM users WHERE id=?', (user_id,)).fetchone()
        if not user:
            raise HTTPException(404, '用户不存在')
        if user['role'] == 'admin':
            raise HTTPException(403, '此入口不允许重置管理员密码')
        db.execute('UPDATE users SET password_hash=? WHERE id=?', (password_hash, user_id))
        db.execute('UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL', (utc_now(), user_id))
        db.execute('INSERT INTO audit_logs VALUES (?,?,?,?,?,?,?)', (uuid4().hex, actor['id'], 'user_password_reset', user_id, payload.reason.strip(), '{}', utc_now()))
    return {'ok': True}
