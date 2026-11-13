"""Admin-only read models. Ledger events and task cohorts have distinct clocks."""
import json
import math
from datetime import datetime, time, timedelta, timezone

from fastapi import HTTPException

IMAGE = "j.step NOT LIKE 'text_%' AND j.step NOT LIKE 'logo_%' AND j.step NOT LIKE 'video_%' AND NOT EXISTS (SELECT 1 FROM video_jobs v WHERE v.job_id=j.id)"


def image_clause(db, current=False):
    kind = "CAST(t.edit_rule AS jsonb)->>'generation_kind'" if db.postgres else "json_extract(t.edit_rule,'$.generation_kind')"
    clause = IMAGE + f" AND COALESCE({kind},'image')='image'"
    if current:
        superseded = "CAST(t.edit_rule AS jsonb)->'outputs'->j.id->>'superseded'" if db.postgres else "CAST(json_extract(t.edit_rule,'$.outputs.' || j.id || '.superseded') AS TEXT)"
        clause += f" AND COALESCE({superseded},'false') NOT IN ('true','1')"
    return clause


def bounds(first, last, offset):
    if last < first or (last - first).days > 365:
        raise HTTPException(422, '日期范围须为 1～366 天')
    zone = timezone(timedelta(minutes=-offset))
    return datetime.combine(first, time(), zone), datetime.combine(last + timedelta(days=1), time(), zone)


def percentile(values, fraction):
    if not values:
        return None
    values = sorted(values)
    index = (len(values) - 1) * fraction
    low, high = math.floor(index), math.ceil(index)
    return round(values[low] + (values[high] - values[low]) * (index - low), 1)


def instant(value):
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def mode(rule):
    try:
        return json.loads(rule).get('generation_mode', 'standard')
    except (ValueError, TypeError):
        return 'unknown'


def user_cte(db):
    name = "CAST(s.snapshot AS jsonb)->>'name'" if db.postgres else "json_extract(s.snapshot,'$.name')"
    cost = "CAST(CAST(s.snapshot AS jsonb)->>'cost' AS DOUBLE PRECISION)" if db.postgres else "json_extract(s.snapshot,'$.cost')"
    return f'''WITH subs AS (
        SELECT s.*,ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY created_at DESC,id DESC) AS rn
        FROM subscriptions s WHERE starts_at<=? AND expires_at>? AND cancelled_at IS NULL
    ), balances AS (
        SELECT user_id,
          SUM(CASE WHEN expires_at IS NULL OR expires_at>? THEN available ELSE 0 END) AS available,
          SUM(frozen) AS frozen,
          SUM(CASE WHEN (expires_at IS NULL OR expires_at>?) AND source='membership' THEN available ELSE 0 END) AS gifted_available,
          SUM(CASE WHEN (expires_at IS NULL OR expires_at>?) AND source<>'membership' THEN available ELSE 0 END) AS general_available
        FROM credit_lots GROUP BY user_id
    ), usage AS (
        SELECT user_id,SUM(-frozen_delta) AS consumed FROM credit_entries
        WHERE event='settle' AND julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?) GROUP BY user_id
    ), activity AS (
        SELECT owner_id,MAX(created_at) AS last_creation,
          MAX(CASE WHEN julianday(created_at)>=julianday(?) THEN 1 ELSE 0 END) AS recent,
          MAX(CASE WHEN julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?) THEN 1 ELSE 0 END) AS active
        FROM tasks GROUP BY owner_id
    ), images AS (
        SELECT t.owner_id,SUM(CASE WHEN j.status='done' THEN 1 ELSE 0 END) AS successful
        FROM tasks t JOIN jobs j ON j.task_id=t.id WHERE {image_clause(db, True)}
          AND julianday(t.created_at)>=julianday(?) AND julianday(t.created_at)<julianday(?) GROUP BY t.owner_id
    ), abnormal AS (
        SELECT r.user_id,SUM(a.amount) AS amount FROM credit_reservations r
        JOIN credit_allocations a ON a.reservation_id=r.id JOIN jobs j ON j.id=r.job_id
        WHERE r.state='frozen' AND j.status NOT IN ('pending','processing','cancelling') GROUP BY r.user_id
    ), people AS (
        SELECT u.id,u.username,u.email,u.role,u.disabled,u.created_at,
          s.expires_at AS membership_expires_at,COALESCE(s.plan_id,'ordinary') AS plan_id,
          COALESCE({name},p.name) AS plan_name,COALESCE({cost},p.cost) AS cost_per_image,
          COALESCE(b.available,0) AS available,COALESCE(b.frozen,0) AS frozen,
          COALESCE(b.gifted_available,0) AS gifted_available,COALESCE(b.general_available,0) AS general_available,
          COALESCE(g.consumed,0) AS consumed,COALESCE(i.successful,0) AS successful,
          COALESCE(f.amount,0) AS abnormal_frozen,
          a.last_creation,COALESCE(a.recent,0) AS recent,COALESCE(a.active,0) AS active
        FROM users u LEFT JOIN subs s ON s.user_id=u.id AND s.rn=1
        LEFT JOIN balances b ON b.user_id=u.id LEFT JOIN usage g ON g.user_id=u.id
        LEFT JOIN activity a ON a.owner_id=u.id LEFT JOIN images i ON i.owner_id=u.id
        LEFT JOIN abnormal f ON f.user_id=u.id
        CROSS JOIN membership_plans p WHERE p.id='ordinary'
    ) '''


def user_params(start, end):
    now = datetime.now(timezone.utc)
    return (now.isoformat(),) * 5 + (start.isoformat(), end.isoformat(), (now-timedelta(days=7)).isoformat(), start.isoformat(), end.isoformat(), start.isoformat(), end.isoformat())


def list_people(store, start, end, limit=30, offset=0, query='', exact_email='', category='', plan_id='', sort='created', person=None):
    now = datetime.now(timezone.utc)
    conditions, values = [], []
    if exact_email:
        conditions.append('lower(email)=?'); values.append(exact_email.strip().lower())
    if query:
        conditions.append('(lower(username) LIKE ? ESCAPE \'!\' OR lower(email) LIKE ? ESCAPE \'!\')')
        escaped = query.lower().replace('!', '!!').replace('%', '!%').replace('_', '!_')
        values.extend(['%'+escaped+'%']*2)
    filters = {
        'member': "plan_id<>'ordinary' AND disabled=0", 'ordinary': "plan_id='ordinary'",
        'active': 'recent=1', 'inactive': 'recent=0', 'never': 'last_creation IS NULL',
        'expiring': "disabled=0 AND membership_expires_at>? AND membership_expires_at<=?",
        'low': 'available<cost_per_image', 'disabled': 'disabled=1',
        'frozen': 'abnormal_frozen>0',
    }
    if category:
        if category not in filters:
            raise HTTPException(422, '筛选条件无效')
        conditions.append(filters[category])
        if category == 'expiring':
            values.extend([now.isoformat(), (now+timedelta(days=7)).isoformat()])
    if plan_id:
        conditions.append('plan_id=?'); values.append(plan_id)
    if person:
        conditions.append('id=?'); values.append(person)
    ordering = {'created': 'created_at DESC', 'consumed': 'consumed DESC', 'successful': 'successful DESC', 'recent': 'CASE WHEN last_creation IS NULL THEN 1 ELSE 0 END,last_creation DESC'}
    if sort not in ordering:
        raise HTTPException(422, '排序条件无效')
    where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    with store.transaction() as db:
        params = user_params(start, end) + tuple(values)
        cte = user_cte(db)
        total = db.execute(cte+'SELECT COUNT(*) FROM people'+where, params).fetchone()[0]
        items = [dict(row) for row in db.execute(cte+'SELECT * FROM people'+where+' ORDER BY '+ordering[sort]+',id LIMIT ? OFFSET ?', (*params, limit, offset))]
    for item in items:
        item['total_credits'] = item['available'] + item['frozen']
    return {'items': items, 'total': total}


def income_events(db, start, end):
    """One point is one cent; membership fees use immutable purchase snapshots."""
    params = (start.isoformat(), end.isoformat())
    events = [dict(user_id=r['user_id'], created_at=r['created_at'], amount=r['amount'], kind='topup', product='credit_topup', name='通用积分充值')
              for r in db.execute('''SELECT c.user_id,c.amount,c.created_at FROM credit_adjustments c JOIN users u ON u.id=c.user_id
                  WHERE c.amount>0 AND u.role<>'admin' AND julianday(c.created_at)>=julianday(?) AND julianday(c.created_at)<julianday(?)''', params)]
    for row in db.execute('''SELECT s.user_id,s.snapshot,s.created_at FROM subscriptions s JOIN users u ON u.id=s.user_id
            WHERE u.role<>'admin' AND julianday(s.created_at)>=julianday(?) AND julianday(s.created_at)<julianday(?)''', params):
        snapshot = json.loads(row['snapshot'])
        amount = snapshot.get('price_cents', 0)
        if amount > 0:
            events.append(dict(user_id=row['user_id'], created_at=row['created_at'], amount=amount, kind='membership', product=snapshot['id'], name=snapshot['name']))
    return events


def image_cost_events(db, start, end):
    # A recovered/polled result is still the same image. Superseded refinement
    # versions and admin images also cost money; never filter them out here.
    return db.execute(f'''WITH successes AS (
        SELECT job_id,MIN(ended_at) AS completed_at FROM generation_attempts
        WHERE status='done' AND ended_at IS NOT NULL GROUP BY job_id
    ) SELECT j.id,t.edit_rule,COALESCE(s.completed_at,j.updated_at) AS completed_at
        FROM jobs j JOIN tasks t ON t.id=j.task_id LEFT JOIN successes s ON s.job_id=j.id
        WHERE {image_clause(db)}
          AND (s.job_id IS NOT NULL OR j.status='done')
          AND julianday(COALESCE(s.completed_at,j.updated_at))>=julianday(?)
          AND julianday(COALESCE(s.completed_at,j.updated_at))<julianday(?)''', (start.isoformat(), end.isoformat()))


def audience(store, start, end):
    now = datetime.now(timezone.utc)
    days = (end.date()-start.date()).days
    trend = [dict(label=(start+timedelta(days=i)).strftime('%m-%d'), registered=0, active=0) for i in range(days)]
    def day(value):
        return (instant(value).astimezone(start.tzinfo).date()-start.date()).days
    with store.transaction() as db:
        cte, params = user_cte(db), user_params(start, end)
        summary = dict(db.execute(cte+'''SELECT COUNT(*) AS total,
            SUM(CASE WHEN julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?) THEN 1 ELSE 0 END) AS registered,
            SUM(active) AS active,SUM(CASE WHEN plan_id<>'ordinary' AND disabled=0 THEN 1 ELSE 0 END) AS members,
            SUM(CASE WHEN disabled=0 AND membership_expires_at>? AND membership_expires_at<=? THEN 1 ELSE 0 END) AS expiring
            FROM people WHERE role<>'admin' ''', (*params, start.isoformat(), end.isoformat(), now.isoformat(), (now+timedelta(days=7)).isoformat())).fetchone())
        ranking = [dict(r) for r in db.execute(cte+"SELECT id,username,email,consumed FROM people WHERE role<>'admin' AND consumed>0 ORDER BY consumed DESC,id LIMIT 10", params)]
        distribution = [dict(r) for r in db.execute(cte+"SELECT plan_id,plan_name,COUNT(*) AS count FROM people WHERE role<>'admin' AND disabled=0 GROUP BY plan_id,plan_name ORDER BY count DESC", params)]
        for row in db.execute("SELECT u.created_at FROM users u WHERE role<>'admin' AND julianday(created_at)>=julianday(?) AND julianday(created_at)<julianday(?)", (start.isoformat(), end.isoformat())):
            trend[day(row['created_at'])]['registered'] += 1
        # Deduplicate by local calendar day, retaining user/day pairs only.
        active = [set() for _ in trend]
        for row in db.execute("SELECT t.owner_id,t.created_at FROM tasks t JOIN users u ON u.id=t.owner_id WHERE u.role<>'admin' AND julianday(t.created_at)>=julianday(?) AND julianday(t.created_at)<julianday(?)", (start.isoformat(), end.isoformat())):
            active[day(row['created_at'])].add(row['owner_id'])
        for point, users in zip(trend, active):
            point['active'] = len(users)
        summary['paying'] = len({event['user_id'] for event in income_events(db, start, end)})
    return {'summary': {key: value or 0 for key, value in summary.items()}, 'trend': trend, 'ranking': ranking, 'distribution': distribution}


def overview(store, start, end):
    users = audience(store, start, end)
    days = (end.date()-start.date()).days
    trend = [dict(label=(start+timedelta(days=i)).strftime('%m-%d'), revenue=0, cost=0, profit=0, consumed=0, granted=0, done=0, failed=0) for i in range(days)]
    def day(value):
        return (instant(value).astimezone(start.tzinfo).date()-start.date()).days
    summary = dict(revenue=0, topup_revenue=0, membership_revenue=0, cost=0, profit=0, standard_cost_images=0, economy_cost_images=0, consumed=0, granted=0, released=0, expired=0, adjusted=0, paid=0, membership=0, trial=0, adjustment=0, done=0, failed=0, attempts=0, retries=0, estimated=0, priced=0, dispatched=0)
    modes = {key: dict(mode=key, images=0, done=0, failed=0, consumed=0, users=set(), durations=[]) for key in ('standard', 'economy', 'unknown')}
    with store.transaction() as db:
        for row in db.execute('''SELECT t.edit_rule,t.owner_id,t.created_at,j.id,j.status,j.updated_at FROM jobs j JOIN tasks t ON t.id=j.task_id
            JOIN users u ON u.id=t.owner_id WHERE u.role<>'admin' AND '''+image_clause(db, True)+''' AND julianday(t.created_at)>=julianday(?) AND julianday(t.created_at)<julianday(?)''', (start.isoformat(), end.isoformat())):
            key = mode(row['edit_rule']); m = modes.get(key, modes['unknown'])
            m['images'] += 1; m['users'].add(row['owner_id'])
            if row['status'] in ('done', 'failed'):
                m[row['status']] += 1; summary[row['status']] += 1; trend[day(row['created_at'])][row['status']] += 1
            if row['status'] == 'done':
                m['durations'].append(max(0, (instant(row['updated_at'])-instant(row['created_at'])).total_seconds()))
        for row in db.execute('''SELECT e.event,e.available_delta,e.frozen_delta,e.created_at,l.source,t.edit_rule
            FROM credit_entries e JOIN users u ON u.id=e.user_id LEFT JOIN credit_lots l ON l.id=e.lot_id
            LEFT JOIN credit_reservations r ON e.business_key=('settled:' || r.id || ':' || e.lot_id)
            LEFT JOIN jobs j ON j.id=r.job_id LEFT JOIN tasks t ON t.id=j.task_id
            WHERE u.role<>'admin' AND julianday(e.created_at)>=julianday(?) AND julianday(e.created_at)<julianday(?)''', (start.isoformat(), end.isoformat())):
            point = trend[day(row['created_at'])]
            if row['event'] == 'settle':
                value = -row['frozen_delta']; summary['consumed'] += value; point['consumed'] += value
                key = mode(row['edit_rule']) if row['edit_rule'] else 'unknown'
                modes.get(key, modes['unknown'])['consumed'] += value
            elif row['event'] == 'grant':
                summary['granted'] += row['available_delta']; point['granted'] += row['available_delta']
                if row['source'] in ('paid', 'membership', 'trial', 'adjustment'):
                    summary[row['source']] += row['available_delta']
            elif row['event'] in ('release', 'expire'):
                summary['released' if row['event'] == 'release' else 'expired'] += -row['frozen_delta'] if row['event'] == 'release' else -row['available_delta']
            elif row['event'] == 'adjust':
                summary['adjusted'] += row['available_delta']
        sales = {}
        for event in income_events(db, start, end):
            summary['revenue'] += event['amount']; summary[event['kind']+'_revenue'] += event['amount']
            trend[day(event['created_at'])]['revenue'] += event['amount']
            key = (event['product'], event['name'])
            item = sales.setdefault(key, dict(id='|'.join(key), name=event['name'], orders=0, revenue=0, users=set()))
            item['orders'] += 1; item['revenue'] += event['amount']; item['users'].add(event['user_id'])
        for row in image_cost_events(db, start, end):
            generation_mode = 'economy' if mode(row['edit_rule']) == 'economy' else 'standard'
            cents = 15 if generation_mode == 'economy' else 5
            summary[generation_mode+'_cost_images'] += 1
            summary['cost'] += cents; trend[day(row['completed_at'])]['cost'] += cents
        summary['profit'] = summary['revenue'] - summary['cost']
        for point in trend:
            point['profit'] = point['revenue'] - point['cost']
        channels = {}
        for row in db.execute('''SELECT a.channel_id,a.channel_name,a.status,a.started_at,a.ended_at,a.retry_round,a.dispatched,a.estimated_cost_cents,t.edit_rule
            FROM generation_attempts a JOIN jobs j ON j.id=a.job_id JOIN tasks t ON t.id=j.task_id JOIN users u ON u.id=t.owner_id
            WHERE u.role<>'admin' AND '''+image_clause(db)+''' AND julianday(a.started_at)>=julianday(?) AND julianday(a.started_at)<julianday(?)''', (start.isoformat(), end.isoformat())):
            summary['attempts'] += 1; summary['retries'] += int(row['retry_round'] > 0)
            summary['dispatched'] += int(row['dispatched'] == 1)
            if row['dispatched'] == 1 and row['estimated_cost_cents'] is not None:
                summary['priced'] += 1; summary['estimated'] += row['estimated_cost_cents']
            key = (row['channel_id'], row['channel_name'], mode(row['edit_rule']))
            item = channels.setdefault(key, dict(id='|'.join(str(v or '') for v in key), channel_id=row['channel_id'], name=row['channel_name'] or '未分配 / 历史未知', mode=key[2], attempts=0, done=0, failed=0, retries=0, durations=[]))
            item['attempts'] += 1; item['done'] += int(row['status'] == 'done'); item['failed'] += int(row['status'] == 'failed'); item['retries'] += int(row['retry_round'] > 0)
            if row['ended_at']:
                item['durations'].append(max(0, (instant(row['ended_at'])-instant(row['started_at'])).total_seconds()))
        now = datetime.now(timezone.utc)
        alerts = dict(db.execute('''SELECT
            SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,
            SUM(CASE WHEN status IN ('queued','running','cancelling') THEN 1 ELSE 0 END) AS active,
            SUM(CASE WHEN status IN ('queued','running','cancelling') AND julianday(created_at)<julianday(?) THEN 1 ELSE 0 END) AS slow FROM tasks''', ((now-timedelta(minutes=30)).isoformat(),)).fetchone())
        alerts['frozen'] = db.execute('''SELECT COALESCE(SUM(a.amount),0) FROM credit_reservations r JOIN credit_allocations a ON a.reservation_id=r.id
            JOIN jobs j ON j.id=r.job_id WHERE r.state='frozen' AND j.status NOT IN ('pending','processing','cancelling')''').fetchone()[0]
    for items in (modes.values(), channels.values()):
        for item in items:
            durations = item.pop('durations')
            item['median'] = percentile(durations, .5)
            item['p90'] = percentile(durations, .9)
            completed = item['done'] + item['failed']
            item['success_rate'] = round(item['done'] / completed * 100, 1) if completed else None
            if 'users' in item:
                item['users'] = len(item['users'])
    for item in sales.values():
        item['users'] = len(item['users'])
    summary.update(registered=users['summary']['registered'], active=users['summary']['active'], paying=users['summary']['paying'])
    return dict(summary=summary, trend=trend, modes=list(modes.values()), channels=list(channels.values()), sales=sorted(sales.values(), key=lambda x: -x['revenue']), alerts={k: v or 0 for k, v in alerts.items()})
