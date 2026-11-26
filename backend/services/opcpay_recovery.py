"""Shared payment verification used by the API and durable order recovery."""
import json
import asyncio
import logging
from datetime import datetime, timezone
from fastapi import HTTPException
from backend.db.task_store import utc_now
from backend.services import credits, opcpay, opcpay_delivery

logger = logging.getLogger(__name__)


def recover_next(store):
    """Recover one due order, including expired entries with delayed payment proof.

    checked_at persists scheduling across restarts. Delivered orders are excluded;
    expired unpaid entries are checked hourly rather than continuously.
    """
    from backend.routes.opcpay import view
    now = datetime.now(timezone.utc)
    with store.transaction() as db:
        rows = db.execute('''SELECT p.* FROM opcpay_purchases p
            LEFT JOIN opcpay_deliveries d ON d.purchase_id=p.id
            WHERE d.delivered_at IS NULL
            ORDER BY COALESCE(p.checked_at, p.created_at)''').fetchall()
    for record in rows:
        row = dict(record)
        if not opcpay.configured(row['project']):
            continue
        state = view(row)['status']
        interval = 3600 if state in ('EXPIRED', 'REFUNDED') else 60
        if row['checked_at'] and (now - datetime.fromisoformat(row['checked_at'])).total_seconds() < interval:
            continue
        try:
            refresh_purchase(store, row)
        except Exception:
            # Do not log provider responses or payment URLs. The durable order
            # and original consumption key are retried on the next due pass.
            logger.warning('Payment recovery pending for order %s', row['id'])
        return True
    return False


async def run_recovery(store, stopping):
    while not stopping.is_set():
        try:
            worked = await asyncio.to_thread(recover_next, store)
        except Exception:
            logger.warning('Payment recovery scan failed; retrying')
            worked = False
        try:
            await asyncio.wait_for(stopping.wait(), timeout=1 if worked else 15)
        except asyncio.TimeoutError:
            pass


def refresh_purchase(store, row):
    from backend.routes.opcpay import view
    purchase_id = row['id']
    # Atomically throttle across tabs/processes; no DB transaction during HTTP calls.
    now = utc_now()
    with store.transaction() as db:
        credits.begin(db)
        previous = db.execute('SELECT checked_at FROM opcpay_purchases WHERE id=?', (purchase_id,)).fetchone()['checked_at']
        throttled = previous and (datetime.now(timezone.utc) - datetime.fromisoformat(previous)).total_seconds() < 15
        if not throttled:
            db.execute('UPDATE opcpay_purchases SET checked_at=? WHERE id=?', (now, purchase_id))
    if throttled:
        with store.transaction() as db:
            return view(dict(db.execute('SELECT * FROM opcpay_purchases WHERE id=?', (purchase_id,)).fetchone())) | {'delivery': opcpay_delivery.status(db, purchase_id)}
    caps = opcpay.project_call(row['project'], '/capabilities')
    if caps.get('capabilities', {}).get('transaction_query') is not True:
        raise HTTPException(409, '平台尚未开放交易查询，可单独刷新权益')
    result = opcpay.project_call(row['project'], '/transactions/query', {'user_id': row['user_id'], 'idempotency_key': purchase_id})
    if result.get('user_id') != row['user_id'] or result.get('idempotency_key') != purchase_id:
        raise HTTPException(502, '交易记录不匹配')
    if result.get('status') not in ('PAID', 'PENDING', 'REFUNDED', 'UNKNOWN'):
        raise HTTPException(502, '交易状态格式不正确，请稍后查询原记录')
    if result['status'] in ('PAID', 'REFUNDED') and (
        result.get('status_source') != 'ALIPAY_PURCHASE_QUERY_V3' or not result.get('checked_at')
    ):
        raise HTTPException(502, '支付结果尚无有效核验依据，请稍后查询原记录')
    with store.transaction() as db:
        db.execute('UPDATE opcpay_purchases SET transaction_response=? WHERE id=?', (json.dumps(result), purchase_id))
    row['transaction_response'] = json.dumps(result)
    opcpay_delivery.deliver(store, row)
    with store.transaction() as db:
        return view(row) | {'delivery': opcpay_delivery.status(db, purchase_id)}
