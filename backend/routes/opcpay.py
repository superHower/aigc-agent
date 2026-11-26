import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.db.task_store import utc_now
from backend.services import credits, opcpay, opcpay_delivery, newcomer
from backend.services.access import current_user

router = APIRouter(prefix='/api/opcpay', tags=['opcpay'])


class PurchaseInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{8,80}$')
    sku_id: str = Field(min_length=1, max_length=128)
    project: Literal['general', 'membership'] = 'general'
    plan_id: str | None = None


def owned(request, purchase_id):
    user = current_user(request)
    with request.app.state.store.transaction() as db:
        row = db.execute('SELECT * FROM opcpay_purchases WHERE id=? AND user_id=?',
                         (purchase_id, user['id'])).fetchone()
    if not row:
        raise HTTPException(404, '购买记录不存在')
    return dict(row)


def view(row):
    entry = json.loads(row['response']) if row['response'] else None
    transaction = json.loads(row['transaction_response']) if row['transaction_response'] else None
    status = (transaction or {}).get('status', 'UNKNOWN')
    if status not in ('PAID', 'REFUNDED') and entry:
        try:
            expires = datetime.fromisoformat(entry.get('expire_time') or '')
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone(timedelta(hours=8)))
            if expires <= datetime.now(timezone.utc):
                status = 'EXPIRED'
        except (TypeError, ValueError):
            pass
    return {'id': row['id'], 'project': row['project'], 'action_id': row['action_id'], 'sku_id': row['sku_id'], 'option': json.loads(row['snapshot']),
            'entry': entry, 'transaction': transaction, 'status': status,
            'created_at': row['created_at']}


@router.get('/catalog')
def catalog(request: Request, project: Literal['general', 'membership'] = 'general'):
    user = current_user(request)
    if not opcpay.configured(project):
        return {'configured': False, 'enabled': False, 'product': {'charging_options': []}}
    result = opcpay.catalog(project)
    with request.app.state.store.transaction() as db:
        plans = [dict(p) for p in db.execute("SELECT * FROM membership_plans WHERE id!='ordinary'")]
        offers = []
        for plan in plans:
            if ('general' if plan['newcomer_only'] else 'membership') != project:
                continue
            if plan['newcomer_only'] and not newcomer.offer(db, user['id'], plan['id'])['eligible']:
                continue
            matches = [o for o in result['product'].get('charging_options', []) if matches_plan(o, plan)]
            offers.append({'plan_id': plan['id'], 'option': matches[0] if len(matches) == 1 else None})
    return result | {'memberships': offers}


def matches_plan(option, plan):
    from decimal import Decimal, InvalidOperation
    try:
        return (option.get('currency') == 'CNY' and option.get('billing_mode') == 'QUANTITY'
                and option.get('quota_unit') == 'POINT' and type(option.get('quota_amount')) is int
                and option['quota_amount'] == plan['credits'] and plan['credits'] > 0
                and Decimal(str(option.get('price'))) * 100 == plan['price_cents'])
    except (InvalidOperation, TypeError):
        return False


@router.get('/access')
def access(request: Request):
    user = current_user(request)
    return opcpay.call('/access', {'user_id': user['id'], 'amount': 1})


@router.get('/purchases')
def purchases(request: Request):
    user = current_user(request)
    with request.app.state.store.transaction() as db:
        rows = db.execute('SELECT * FROM opcpay_purchases WHERE user_id=? ORDER BY created_at DESC LIMIT 30',
                          (user['id'],)).fetchall()
        items = [view(row) | {'delivery': opcpay_delivery.status(db, row['id'])} for row in rows]
    return {'items': items}


def create_entry(request, row):
    payload = {'user_id': row['user_id'], 'idempotency_key': row['id'], 'sku_id': row['sku_id']}
    result = opcpay.project_call(row['project'], '/purchase', payload)
    if result.get('idempotency_key') != row['id']:
        raise HTTPException(502, '购买入口编号不匹配，请恢复原记录')
    with request.app.state.store.transaction() as db:
        db.execute('UPDATE opcpay_purchases SET response=? WHERE id=?', (json.dumps(result), row['id']))
    row['response'] = json.dumps(result)
    return view(row)


@router.post('/purchases')
def purchase(payload: PurchaseInput, request: Request):
    user = current_user(request)
    store = request.app.state.store
    with store.transaction() as db:
        existing = db.execute('SELECT * FROM opcpay_purchases WHERE user_id=? AND action_id=?',
                              (user['id'], payload.action_id)).fetchone()
    if existing:
        row = dict(existing)
        if row['sku_id'] != payload.sku_id or row['project'] != payload.project or json.loads(row['snapshot']).get('_plan', {}).get('id') != payload.plan_id:
            raise HTTPException(409, '相同购买操作不能更换套餐')
        return view(row) if row['response'] else create_entry(request, row)
    catalog = opcpay.catalog(payload.project)
    if not catalog['enabled']:
        raise HTTPException(409, '当前商品不可购买')
    option = next((p for p in catalog['product'].get('charging_options', []) if p['sku_id'] == payload.sku_id), None)
    if not option:
        raise HTTPException(422, '套餐已变更，请刷新后选择')
    if payload.plan_id:
        with store.transaction() as db:
            plan = db.execute('SELECT * FROM membership_plans WHERE id=?', (payload.plan_id,)).fetchone()
        if not plan or payload.plan_id == 'ordinary' or not matches_plan(option, plan):
            raise HTTPException(422, '支付档位与会员套餐不一致')
        if payload.project != ('general' if plan['newcomer_only'] else 'membership'):
            raise HTTPException(422, '会员收款项目不匹配')
        option = dict(option) | {'_plan': dict(plan)}
    elif payload.project != 'general' or not any(pack['option'] and pack['option']['sku_id'] == payload.sku_id for pack in catalog['packs']):
        raise HTTPException(422, '该档通用积分包尚未正确配置，请刷新或联系客服')
    with store.transaction() as db:
        credits.begin(db)
        if payload.plan_id and option['_plan']['newcomer_only']:
            for pending in db.execute('SELECT * FROM opcpay_purchases WHERE user_id=?', (user['id'],)):
                if (json.loads(pending['snapshot']).get('_plan', {}).get('newcomer_only')
                        and pending['action_id'] != payload.action_id and view(pending)['status'] != 'EXPIRED'):
                    raise HTTPException(409, '新人卡已有购买记录，请恢复原订单；每个账户限购一次')
            reservation = newcomer.reserve(db, user['id'], payload.plan_id)
            option['_plan'] = reservation['plan']
            if not matches_plan(option, option['_plan']):
                raise HTTPException(409, '锁定的新人权益与支付档位不一致，请联系客服')
        db.execute('''INSERT INTO opcpay_purchases (id,user_id,action_id,sku_id,snapshot,created_at,project)
                      VALUES (?,?,?,?,?,?,?) ON CONFLICT(user_id,action_id) DO NOTHING''',
                   ('op_' + uuid4().hex, user['id'], payload.action_id, payload.sku_id, json.dumps(option), utc_now(), payload.project))
        row = dict(db.execute('SELECT * FROM opcpay_purchases WHERE user_id=? AND action_id=?',
                              (user['id'], payload.action_id)).fetchone())
    if row['sku_id'] != payload.sku_id or row['project'] != payload.project or json.loads(row['snapshot']).get('_plan', {}).get('id') != payload.plan_id:
        raise HTTPException(409, '相同购买操作不能更换套餐')
    return view(row) if row['response'] else create_entry(request, row)


@router.post('/purchases/{purchase_id}/resume')
def resume(purchase_id: str, request: Request):
    row = owned(request, purchase_id)
    if view(row)['status'] == 'EXPIRED':
        raise HTTPException(409, '支付入口已过期，请重新购买；若已付款，可查询原订单核验')
    transaction = json.loads(row['transaction_response']) if row['transaction_response'] else {}
    if transaction.get('status') in ('PAID', 'REFUNDED'):
        raise HTTPException(409, '此笔购买已有支付结果，请查询记录；再次购买请发起新一笔')
    return create_entry(request, row)


@router.post('/purchases/{purchase_id}/refresh')
def refresh(purchase_id: str, request: Request):
    row = owned(request, purchase_id)
    from backend.services.opcpay_recovery import refresh_purchase
    return refresh_purchase(request.app.state.store, row)
