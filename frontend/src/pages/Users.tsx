import { useEffect, useState } from 'react'
import { Alert, Button, Card, Form, Input, InputNumber, Modal, Select, Space, Table, Tag } from 'antd'
import { api, promptError } from '../api/client'
import { AppHeader } from '../components/AppHeader'
import { financialKey } from './Orders'
import { useAuth } from '../components/AuthProvider'
import { AnalyticsControls, defaultRange, rangeParams } from '../components/AnalyticsControls'
import { UserAnalytics, UserDetail } from './UserAnalytics'
import { useSearchParams } from 'react-router-dom'

export type User = { id: string; username: string; email: string | null; role: string; disabled: number; membership_expires_at: string | null; available: number; frozen: number; abnormal_frozen: number; plan_name: string; total_credits: number; general_available: number; gifted_available: number; created_at: string; consumed: number; successful: number; last_creation: string | null }
export type Action = 'credit' | 'membership' | 'email' | 'status' | 'password'
const titles = { credit: '充值积分', membership: '设置会员', email: '绑定邮箱', status: '更改用户状态', password: '重置密码' }
export function Users() {
  const [search] = useSearchParams()
  const [range, setRange] = useState(defaultRange)
  const [revision, setRevision] = useState(0)
  const [category, setCategory] = useState<string | undefined>(search.get('category') ?? undefined)
  const [planFilter, setPlanFilter] = useState<string>()
  const [sort, setSort] = useState('created')
  const [inspected, setInspected] = useState<string>()
  const [loading, setLoading] = useState(false)
  const [items, setItems] = useState<User[]>([])
  const [plans, setPlans] = useState<{ id: string; name: string; newcomer_only: boolean }[]>([])
  useEffect(() => { api.get('/admin/membership-plans').then(r => setPlans(r.data.items)).catch(e => setError(promptError(e))) }, [])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [query, setQuery] = useState('')
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<User>()
  const [action, setAction] = useState<Action>('credit')
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm()
  const { user } = useAuth()
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError('')
    api.get('/admin/users', { params: { ...rangeParams(range), limit: 30, offset: (page - 1) * 30, query, category, plan_id: planFilter, sort }, signal: controller.signal }).then(r => { setItems(r.data.items); setTotal(r.data.total) }).catch(e => { if (!controller.signal.aborted) setError(promptError(e)) }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [page, query, range, category, planFilter, sort, revision])
  function open(row: User, mode: Action) { setSelected(row); setAction(mode); form.resetFields(); if (mode === 'email') form.setFieldValue('email', row.email) }
  async function save() {
    try {
      const values = await form.validateFields(); setBusy(true)
      const base = `/admin/users/${selected?.id}`
      if (action === 'email') await api.put(base + '/email', values)
      else if (action === 'status') await api.post(base + '/status', { ...values, disabled: !selected?.disabled })
      else if (action === 'password') await api.post(base + '/reset-password', values)
      else {
        const scope = `${action}:${user?.id}:${selected?.id}`
        await api.post(base + (action === 'credit' ? '/credit-adjustments' : '/membership'), values, { headers: { 'Idempotency-Key': financialKey(scope, values) } }); sessionStorage.removeItem(scope)
      }
      setSelected(undefined); setError(''); setRevision(v => v + 1)
    } catch (e) { setError(promptError(e)) } finally { setBusy(false) }
  }
  return <div className="app-shell"><AppHeader /><main className="workspace-content analytics-page"><div className="analytics-stack">
    <div className="analytics-heading"><div><h1>用户管理</h1><p>了解创作人群，找到需要关注的用户。</p></div><AnalyticsControls range={range} onChange={value => { setRange(value); setPage(1) }} refresh={() => setRevision(v => v + 1)} /></div>
    <UserAnalytics range={range} revision={revision} inspect={setInspected} />
    <Card title="用户列表"><Space wrap className="analytics-filters">
      <Input.Search placeholder="用户名或邮箱" allowClear onSearch={value => { setQuery(value.trim()); setPage(1) }} style={{ width: 260 }} />
      <Select allowClear placeholder="用户状态 / 活跃" value={category} onChange={value => { setCategory(value); setPage(1) }} style={{ width: 180 }} options={[['ordinary', '普通用户'], ['member', '有效会员'], ['active', '近 7 天活跃'], ['inactive', '近 7 天未活跃'], ['never', '从未创作'], ['expiring', '近 7 天到期'], ['low', '低于gpt-image-2.6单张积分'], ['disabled', '已禁用'], ['frozen', '异常冻结']].map(([value, label]) => ({ value, label }))} />
      <Select allowClear placeholder="会员套餐" value={planFilter} onChange={value => { setPlanFilter(value); setPage(1) }} style={{ width: 150 }} options={plans.map(p => ({ value: p.id, label: p.name }))} />
      <Select value={sort} onChange={value => { setSort(value); setPage(1) }} style={{ width: 160 }} options={[['created', '最新注册优先'], ['consumed', '本期消耗最高'], ['successful', '本期成功图片最多'], ['recent', '最近创作优先']].map(([value, label]) => ({ value, label }))} />
    </Space><p className="analytics-note">本期：{range[0].format('YYYY-MM-DD')} ～ {range[1].format('YYYY-MM-DD')}。低积分按gpt-image-2.6模式判断，gpt-image-2模式可能仍可用。图表统计全部用户，列表筛选仅作用于下表。</p>
    {error && <Alert type="error" message={error} />}<Table rowKey="id" loading={loading} dataSource={items} scroll={{ x: 1500 }} pagination={{ current: page, pageSize: 30, total, onChange: setPage, showSizeChanger: false }} columns={[
      { title: '用户', render: (_, row: User) => <div><Button type="link" style={{ padding: 0 }} onClick={() => setInspected(row.id)}>{row.username}</Button><div className="analytics-note">{row.email ?? '未绑定邮箱'}</div></div> }, { title: '状态', dataIndex: 'disabled', render: (v: number) => <Tag>{v ? '已禁用' : '启用'}</Tag> },
      { title: '会员套餐', render: (_: unknown, row: User) => <Tag>{row.role === 'admin' ? '超级管理员' : row.plan_name}</Tag> },
      { title: '可用积分', render: (_, row: User) => <div>{row.available}<div className="analytics-note">通用 {row.general_available} / 赠送 {row.gifted_available}</div>{!!row.abnormal_frozen && <Tag color="error">异常冻结 {row.abnormal_frozen}</Tag>}{!!row.frozen && <Tag>冻结 {row.frozen}</Tag>}</div> },
      { title: '本期消耗', dataIndex: 'consumed' }, { title: '本期成功图片', dataIndex: 'successful' },
      { title: '最近创作', dataIndex: 'last_creation', render: (v: string | null) => v ? new Date(v).toLocaleString() : '从未创作' },
      { title: '注册日期', dataIndex: 'created_at', render: (v: string) => new Date(v).toLocaleString() },
      { title: '会员剩余', dataIndex: 'membership_expires_at', render: (v: string | null) => v && new Date(v).getTime() > Date.now() ? `${Math.ceil((new Date(v).getTime() - Date.now()) / 86400000)} 天（${new Date(v).toLocaleString()} 到期）` : '普通用户' },
      { title: '操作', render: (_, row: User) => <Button onClick={() => setInspected(row.id)}>查看 / 管理</Button> },
    ]} /></Card></div><UserDetail id={inspected} range={range} revision={revision} close={() => setInspected(undefined)} action={open} /><Modal title={`${selected?.email ?? selected?.username ?? ''} · ${titles[action]}`} open={!!selected} onCancel={() => setSelected(undefined)} onOk={() => void save()} confirmLoading={busy}><Form form={form} layout="vertical">
      {action === 'credit' && <><Alert type="info" message="充值为永久通用积分，1 元=100 积分。请确认上方邮箱。" /><Form.Item name="amount" label="充值积分" rules={[{ required: true }]}><InputNumber min={1} max={10000000} precision={0} /></Form.Item></>}
      {action === 'membership' && <><Alert type="warning" message="立即替换当前会员，旧会员未用赠送积分作废。通用积分保留。新人体验卡请先核实付款，系统将校验锁定资格、首单及终身限购规则。" /><Form.Item name="plan_id" label="套餐" rules={[{ required: true }]}><Select options={plans.map(p => ({ value: p.id, label: p.name + (p.newcomer_only ? ' (new)' : '') }))} /></Form.Item></>}
      {action === 'email' && <Form.Item name="email" label="登录邮箱（修改后该用户需重新登录）" rules={[{ required: true }, { type: 'email' }]}><Input maxLength={254} /></Form.Item>}
      {action === 'password' && <Form.Item name="password" label="新密码" rules={[{ required: true, min: 8, max: 64 }]}><Input.Password autoComplete="new-password" /></Form.Item>}
      {(action === 'status' || action === 'password') && <Form.Item name="reason" label="原因" rules={[{ required: true, whitespace: true, max: 500 }]}><Input.TextArea /></Form.Item>}
    </Form></Modal></main></div>
}
