import { useEffect, useState } from 'react'
import { Alert, Button, Card, Descriptions, Drawer, Empty, Space, Spin, Statistic, Table, Tag } from 'antd'
import { Link } from 'react-router-dom'
import { api, promptError } from '../api/client'
import { Chart } from '../components/Chart'
import { rangeParams, type DateRange } from '../components/AnalyticsControls'
import type { User, Action } from './Users'

type Audience = { summary: Record<string, number>; trend: { label: string; registered: number; active: number }[]; ranking: { id: string; username: string; consumed: number }[]; distribution: { plan_id: string; plan_name: string; count: number }[] }
export function UserAnalytics({ range, revision, inspect }: { range: DateRange; revision: number; inspect: (id: string) => void }) {
  const [data, setData] = useState<Audience>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError('')
    api.get('/admin/user-analytics', { params: rangeParams(range), signal: controller.signal }).then(r => setData(r.data)).catch(e => { if (!controller.signal.aborted) setError(promptError(e)) }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [range, revision])
  const axes = { tooltip: { trigger: 'axis' }, grid: { left: 50, right: 20, top: 20, bottom: 35 }, xAxis: { type: 'category', data: data?.trend.map(t => t.label) }, yAxis: { type: 'value', minInterval: 1 } }
  return <div className="analytics-stack">
    {error && <Alert type="error" message={error} />}
    <div className="analytics-metrics">{[['累计用户', 'total'], ['本期新增', 'registered'], ['创作活跃用户', 'active'], ['本期付费用户', 'paying'], ['当前有效会员', 'members'], ['近 7 天到期', 'expiring']].map(([title, key]) => <Card key={key} loading={loading}><Statistic title={title} value={data?.summary[key] ?? '—'} /><span className="analytics-comparison">{['total', 'members', 'expiring'].includes(key) ? '当前快照' : '所选周期'}</span></Card>)}</div>
    <div className="analytics-grid">
      <Card title="注册人数趋势" loading={loading}><Chart label="每日注册人数" option={{ ...axes, series: [{ type: 'bar', itemStyle: { color: '#89b6db', borderRadius: [4, 4, 0, 0] }, data: data?.trend.map(t => t.registered) }] }} /></Card>
      <Card title="创作活跃趋势" loading={loading}><Chart label="每日提交任务的去重用户数" option={{ ...axes, series: [{ type: 'line', itemStyle: { color: '#b6db89' }, areaStyle: { opacity: .08 }, data: data?.trend.map(t => t.active) }] }} /></Card>
      <Card title="消耗积分 TOP 10" extra={<Tag>点击条形查看用户</Tag>} loading={loading}>{data?.ranking.length ? <Chart label="本期实际结算积分排名" onSelect={name => { const person = data.ranking.find(p => p.username === name); if (person) inspect(person.id) }} option={{ tooltip: { trigger: 'axis' }, grid: { left: 105, right: 50, top: 10, bottom: 35 }, xAxis: { type: 'value' }, yAxis: { type: 'category', inverse: true, data: data.ranking.map(p => p.username), axisLabel: { width: 85, overflow: 'truncate' } }, series: [{ type: 'bar', data: data.ranking.map(p => p.consumed), itemStyle: { color: '#d8bf89', borderRadius: [0, 4, 4, 0] }, label: { show: true, position: 'right' } }] }} /> : <Empty description="本期暂无结算消费" />}</Card>
      <Card title="当前会员分布" loading={loading}>{data?.distribution.length ? <Chart label="当前启用用户套餐分布" option={{ tooltip: { trigger: 'item' }, legend: { bottom: 0 }, color: ['#b6db89', '#89b6db', '#d8bf89', '#db8996', '#aaa0dc'], series: [{ type: 'pie', radius: ['42%', '66%'], center: ['50%', '44%'], data: data.distribution.map(p => ({ name: p.plan_name, value: p.count })), label: { formatter: '{b}\n{c} 人' } }] }} /> : <Empty description="暂无用户" />}</Card>
    </div>
    <p className="analytics-note">统计排除超管；历史注册、创作与消费保留已禁用用户，当前会员分布仅含启用用户。活跃按提交任务去重，周期活跃不等于每日活跃相加。付费人数按本期正向人工充值、付费会员开通去重，会员赠送与注册赠送不重复计算。</p>
  </div>
}

type Detail = { user: User; tasks: { id: string; status: string; created_at: string }[]; orders: { id: string; package_name: string; price_cents: number; status: string; credited_at: string | null }[]; entries: { id: string; event: string; available_delta: number; frozen_delta: number; created_at: string }[]; trend: { label: string; consumed: number }[] }
const date = (value: string | null) => value ? new Date(value).toLocaleString() : '—'
const events: Record<string, string> = { grant: '发放', freeze: '冻结', settle: '成功扣费', release: '释放', expire: '过期', adjust: '调整' }
export function UserDetail({ id, range, revision, close, action }: { id?: string; range: DateRange; revision: number; close: () => void; action: (user: User, mode: Action) => void }) {
  const [data, setData] = useState<Detail>()
  const [error, setError] = useState('')
  useEffect(() => {
    setData(undefined); setError('')
    if (!id) return
    const controller = new AbortController()
    api.get(`/admin/users/${id}/detail`, { params: rangeParams(range), signal: controller.signal }).then(r => setData(r.data)).catch(e => { if (!controller.signal.aborted) setError(promptError(e)) })
    return () => controller.abort()
  }, [id, range, revision])
  const u = data?.user
  return <Drawer title={u ? `${u.username} · 用户详情` : '用户详情'} open={!!id} onClose={close} width={860}>
    {error ? <Alert type="error" message={error} /> : !u || !data ? <Spin /> : <div className="analytics-stack">
      <Descriptions bordered size="small" column={2} items={[
        { key: 'email', label: '邮箱', children: u.email ?? '未绑定' }, { key: 'status', label: '状态', children: u.disabled ? '已禁用' : '启用' },
        { key: 'plan', label: '套餐', children: u.role === 'admin' ? '超级管理员' : u.plan_name }, { key: 'expires', label: '会员到期', children: date(u.membership_expires_at) },
        { key: 'general', label: '通用可用', children: u.general_available }, { key: 'gift', label: '赠送可用', children: u.gifted_available },
        { key: 'frozen', label: '冻结', children: u.frozen }, { key: 'consumed', label: '本期结算消耗', children: u.consumed },
        { key: 'created', label: '注册', children: date(u.created_at) }, { key: 'last', label: '最近创作', children: date(u.last_creation) },
      ]} />
      <Space wrap><Button onClick={() => action(u, 'credit')}>充值积分</Button><Button onClick={() => action(u, 'membership')}>设置会员</Button><Button onClick={() => action(u, 'email')}>绑定邮箱</Button>{u.role !== 'admin' && <><Button onClick={() => action(u, 'status')}>{u.disabled ? '启用' : '禁用'}</Button><Button onClick={() => action(u, 'password')}>重置密码</Button></>}</Space>
      <Card title="所选周期 · 结算消耗"><Chart height={230} label="用户每日结算积分" option={{ tooltip: { trigger: 'axis' }, grid: { left: 45, right: 15, top: 15, bottom: 30 }, xAxis: { type: 'category', data: data.trend.map(t => t.label) }, yAxis: { type: 'value' }, series: [{ type: 'line', data: data.trend.map(t => t.consumed), itemStyle: { color: '#b6db89' } }] }} /></Card>
      <Card title="最近 10 个任务"><Table size="small" rowKey="id" dataSource={data.tasks} pagination={false} columns={[{ title: '任务', dataIndex: 'id', render: (v: string) => <Link to={`/tasks/${v}`}>{v.slice(0, 16)} →</Link> }, { title: '状态', dataIndex: 'status' }, { title: '创建', dataIndex: 'created_at', render: date }]} /></Card>
      <Card title="最近 10 笔历史订单"><Table size="small" rowKey="id" dataSource={data.orders} pagination={false} columns={[{ title: '套餐快照', dataIndex: 'package_name' }, { title: '金额（元）', dataIndex: 'price_cents', render: (v: number) => (v / 100).toFixed(2) }, { title: '状态', dataIndex: 'status' }, { title: '历史入账时间', dataIndex: 'credited_at', render: date }]} /><p className="analytics-note">旧订单仅供查阅；经营收入使用人工充值及会员开通记录。</p></Card>
      <Card title="最近 20 条积分流水"><Table size="small" rowKey="id" dataSource={data.entries} pagination={false} columns={[{ title: '事件', dataIndex: 'event', render: (v: string) => events[v] ?? v }, { title: '可用变动', dataIndex: 'available_delta' }, { title: '冻结变动', dataIndex: 'frozen_delta' }, { title: '时间', dataIndex: 'created_at', render: date }]} /></Card>
    </div>}
  </Drawer>
}
