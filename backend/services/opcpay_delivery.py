"""Convert verified purchased POINT quota into the existing paid-credit ledger."""
import json
from fastapi import HTTPException

from backend.db.task_store import utc_now
from backend.services import credits, opcpay, subscriptions


def deliver(store, purchase):
    payment = json.loads(purchase['transaction_response'] or '{}')
    if payment.get('status') != 'PAID':
        return
    if (payment.get('status_source') != 'ALIPAY_PURCHASE_QUERY_V3' or not payment.get('checked_at')
            or payment.get('user_id') != purchase['user_id']
            or payment.get('idempotency_key') != purchase['id'] or not payment.get('trade_no')):
        raise HTTPException(502, '支付凭证尚不完整，请稍后查询')
    snapshot = json.loads(purchase['snapshot'])
    plan = snapshot.get('_plan')
    amount = snapshot.get('quota_amount') if plan else opcpay.pack_amount(snapshot)
    # Existing paid test-card receipts remain recoverable after tier changes.
    if amount is None:
        raise HTTPException(409, '该购买记录不符合通用积分包规则，请联系客服核对')
    with store.transaction() as db:
        credits.begin(db)
        other = db.execute('SELECT purchase_id FROM opcpay_deliveries WHERE trade_no=?', (payment['trade_no'],)).fetchone()
        if other and other['purchase_id'] != purchase['id']:
            raise HTTPException(409, '该支付交易已绑定另一笔充值，请联系客服')
        db.execute('''INSERT INTO opcpay_deliveries
            (purchase_id,trade_no,user_id,amount,consume_key,created_at) VALUES (?,?,?,?,?,?)
            ON CONFLICT(purchase_id) DO NOTHING''',
            (purchase['id'], payment['trade_no'], purchase['user_id'], amount, 'convert_' + purchase['id'], utc_now()))
        intent = dict(db.execute('SELECT * FROM opcpay_deliveries WHERE purchase_id=?', (purchase['id'],)).fetchone())
        if intent['delivered_at']:
            return
    payload = {'user_id': intent['user_id'], 'idempotency_key': intent['consume_key']}
    # Read the original operation first on every recovery. The same write key and
    # parameters remain safe even when an upstream response is lost.
    try:
        result = opcpay.project_call(purchase.get('project', 'general'), '/consumption', payload)
    except HTTPException:
        result = None
    if not result or result.get('status') not in ('SUCCEEDED', 'FAILED', 'PROCESSING'):
        result = opcpay.project_call(purchase.get('project', 'general'), '/consume', payload | {'amount': intent['amount'], 'reason': '会员套餐开通' if plan else '通用积分充值'})
    with store.transaction() as db:
        credits.begin(db)
        current = db.execute('SELECT delivered_at FROM opcpay_deliveries WHERE purchase_id=?', (purchase['id'],)).fetchone()
        if current['delivered_at']:
            return
        db.execute('UPDATE opcpay_deliveries SET response=? WHERE purchase_id=?', (json.dumps(result), purchase['id']))
        confirmed = (result.get('status') == 'SUCCEEDED' and result.get('confirmed') is True
                     and result.get('idempotency_key') == intent['consume_key']
                     and result.get('quota_unit') == 'POINT'
                     and type(result.get('consumed')) is int and result['consumed'] == intent['amount'])
        if not confirmed:
            return
        # Grant and receipt commit together; grant's unique business key handles
        # concurrent refreshes and retries after a confirmed upstream deduction.
        if plan:
            subscriptions.assign(db, intent['user_id'], plan['id'], snapshot=plan)
        else:
            credits.grant(db, intent['user_id'], intent['amount'], 'paid', 'opcpay:' + purchase['id'])
        db.execute('UPDATE opcpay_deliveries SET delivered_at=? WHERE purchase_id=?', (utc_now(), purchase['id']))


def status(db, purchase_id):
    row = db.execute('SELECT * FROM opcpay_deliveries WHERE purchase_id=?', (purchase_id,)).fetchone()
    if not row:
        return {'status': 'PENDING', 'credits': None}
    result = json.loads(row['response'] or '{}')
    return {'status': 'DELIVERED' if row['delivered_at'] else 'FAILED' if result.get('status') == 'FAILED' else 'CONFIRMING',
            'credits': row['amount'], 'delivered_at': row['delivered_at']}
