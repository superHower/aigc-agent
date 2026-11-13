import { useEffect, useState } from 'react'
import { Alert, Button, Card, Checkbox, Form, Input, InputNumber, Modal, Popconfirm, Space, Table, Typography, Upload } from 'antd'
import { api, promptError } from '../api/client'
import { AppHeader } from '../components/AppHeader'
import type { Plan } from './Credits'

export function Packages() {
  const [items, setItems] = useState<Plan[]>([])
  const [editing, setEditing] = useState<Plan>()
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [serviceUrl, setServiceUrl] = useState<string>()
  const [form] = Form.useForm()
  const [riskForm] = Form.useForm()
  const [riskBusy, setRiskBusy] = useState(false)
  const [riskSaved, setRiskSaved] = useState(false)
  const [registrationCredits, setRegistrationCredits] = useState<number | null>(null)
  const [registrationBusy, setRegistrationBusy] = useState(false)
  useEffect(() => { api.get('/admin/registration-settings').then(r => setRegistrationCredits(r.data.registration_credits)).catch(e => setError(promptError(e))) }, [])
  const load = () => api.get('/admin/membership-plans').then(r => setItems(r.data.items))
  const closeEditor = () => { setCreating(false); setEditing(undefined); form.resetFields() }
  const remove = async (plan: Plan) => { try { setBusy(true); await api.delete(`/admin/membership-plans/${plan.id}`); setError(''); await load() } catch (e) { setError(promptError(e)) } finally { setBusy(false) } }
  useEffect(() => { Promise.all([load(), api.get('/admin/risk-settings').then(r => riskForm.setFieldsValue(r.data)), api.get('/recharge').then(r => setServiceUrl(r.data.customer_service_url))]).catch(e => setError(promptError(e))) }, [])
  return <div className="app-shell"><AppHeader /><main className="workspace-content"><Space direction="vertical" size="large" className="page-stack">
    {error && <Alert type="error" message={error} />}
    <Card title="新用户注册赠送积分"><Typography.Paragraph type="secondary">只影响保存后新注册的账号，不调整老用户积分。0 表示不赠送；赠送为永久有效的通用积分。</Typography.Paragraph><Space wrap><InputNumber aria-label="新用户注册赠送积分" min={0} max={10000000} precision={0} value={registrationCredits} onChange={setRegistrationCredits} /><Button type="primary" loading={registrationBusy} disabled={registrationCredits === null} onClick={async () => { try { setRegistrationBusy(true); await api.put('/admin/registration-settings', { registration_credits: registrationCredits }); setError(''); Modal.success({ title: '注册赠送积分已保存' }) } catch (e) { setError(promptError(e)) } finally { setRegistrationBusy(false) } }}>保存注册赠送</Button></Space></Card>
    <Card title="全局防滥用风控">
      <Typography.Paragraph type="secondary">统一作用于所有账号，保存后立即生效。0 表示关闭对应风控。日消耗按 UTC 自然日统计，包含任务预留积分；并发仍受系统及渠道容量约束。</Typography.Paragraph>
      {riskSaved && <Alert type="success" message="全局风控设置已保存" showIcon />}
      <Form form={riskForm} layout="vertical" onValuesChange={() => setRiskSaved(false)} onFinish={async values => { try { setRiskBusy(true); await api.put('/admin/risk-settings', values); setError(''); setRiskSaved(true) } catch (e) { setError(promptError(e)) } finally { setRiskBusy(false) } }}>
        {([['risk_daily_limit', '单账号日消耗积分上限', 100000000], ['risk_concurrency', '单账号并发上限', 100], ['risk_retry_limit', '失败自动重试上限', 100]] as const).map(([name, label, maximum]) => <Form.Item key={name} name={name} label={label} rules={[{ required: true }, { type: 'integer', min: 0, max: maximum }]}><InputNumber min={0} max={maximum} precision={0} /></Form.Item>)}
        <Button type="primary" htmlType="submit" loading={riskBusy}>保存全局风控</Button>
      </Form>
    </Card>
    <Card title="套餐配置" extra={<Button type="primary" onClick={() => { setCreating(true); setEditing(undefined); form.resetFields() }}>新增套餐</Button>}><Typography.Paragraph>周卡自开通起 7 天，月卡自开通起一个月，季卡自开通起 3 个月。赠送积分立即全额到账，会员期内有效，到期自动作废；额外充值 1 元=100 通用积分，永久有效。每日消耗、并发和失败重试限制属于后台风控设置，不作为用户权益限额展示。</Typography.Paragraph><Table rowKey="id" dataSource={items} pagination={false} scroll={{ x: 1400 }} columns={[
      { title: '套餐', dataIndex: 'name' }, { title: '最大处理数', dataIndex: 'max_processing_count' }, { title: 'gpt-image-2.6/张', dataIndex: 'cost' }, { title: 'gpt-image-2/张', dataIndex: 'economy_cost' }, { title: '会员费（元）', dataIndex: 'price_cents', render: (v: number) => (v / 100).toFixed(2) }, { title: '赠送积分', dataIndex: 'credits' }, { title: '用光套餐折合费用（元/张）', render: (_, p: Plan) => Math.floor(p.credits / p.cost) > 0 ? (p.price_cents / 100 / Math.floor(p.credits / p.cost)).toFixed(4) : '—' }, { title: 'gpt-image-2.6预计可做', render: (_, p: Plan) => p.cost ? Math.floor(p.credits / p.cost) + ' 张图' : '—' }, { title: '有效期', render: (_, p: Plan) => p.duration_days ? `${p.duration_days} 天` : '不限时' }, { title: '操作', render: (_, p: Plan) => <Space><Button onClick={() => { setCreating(false); setEditing(p); form.setFieldsValue(p) }}>编辑</Button><Popconfirm title="确定删除这个套餐？" onConfirm={() => void remove(p)}><Button danger disabled={p.id === 'ordinary'}>删除</Button></Popconfirm></Space> },
    ]} /></Card>
    <Card title="客服微信图片"><Typography.Paragraph>用户在充值中心添加此微信，由客服在用户管理中按邮箱充值积分、设置会员。</Typography.Paragraph>{serviceUrl && <img src={serviceUrl} alt="客服微信图片" style={{ width: 220, display: 'block', marginBottom: 16 }} />}<Upload accept="image/png,image/jpeg,image/webp" showUploadList={false} beforeUpload={file => { const data = new FormData(); data.append('file', file); setBusy(true); api.post('/admin/customer-service', data).then(r => { setServiceUrl(r.data.url); setError('') }).catch(e => setError(promptError(e))).finally(() => setBusy(false)); return false }}><Button loading={busy}>上传客服微信图片</Button></Upload></Card>
    <Modal title={creating ? '新增套餐' : '编辑套餐'} open={creating || !!editing} onCancel={closeEditor} confirmLoading={busy} onOk={async () => { try { const values = await form.validateFields(); const { id, ...payload } = values; setBusy(true); if (creating) await api.post(`/admin/membership-plans/${id}`, payload); else await api.put(`/admin/membership-plans/${editing?.id}`, payload); closeEditor(); setError(''); await load() } catch (e) { setError(promptError(e)) } finally { setBusy(false) } }}><Form form={form} layout="vertical">
      {creating && <Form.Item name="id" label="套餐标识" rules={[{ required: true }, { pattern: /^[a-z][a-z0-9_-]{1,49}$/, message: '使用小写字母、数字、下划线或短横线' }]}><Input placeholder="例如 vip_yearly" /></Form.Item>}
      <Form.Item name="name" label="套餐名称" rules={[{ required: true }]}><Input /></Form.Item>
      <Form.Item name="max_processing_count" label="最大处理数" initialValue={50} extra="限制单次任务最终生成总张数：所有步骤的比例数 × 创作数量之和。修改后立即应用于该套餐用户的新任务。" rules={[{ required: true }, { type: 'integer', min: 1, message: '请输入大于 0 的整数' }]}><InputNumber min={1} precision={0} /></Form.Item>
      {editing?.id !== 'ordinary' && <Form.Item name="duration_days" label="有效期（天）" rules={[{ required: true }]}><InputNumber min={1} max={3650} precision={0} /></Form.Item>}
      <Form.Item name="newcomer_only" valuePropName="checked" initialValue={false}><Checkbox disabled={editing?.id === 'ordinary'}>新人专享（注册24小时内首单，账户终身限购一次）</Checkbox></Form.Item>
      <Form.Item name="cost" label="gpt-image-2.6超高速线路单张消耗积分" rules={[{ required: true }]}><InputNumber min={1} max={100000} precision={0} /></Form.Item>
      <Form.Item name="economy_cost" label="gpt-image-2m慢速线路单张消耗积分" extra="独立设置，最少 0.5 积分，以 0.5 为单位。已有会员沿用开通时的单价。" rules={[{ required: true }, { validator: (_, value) => value != null && value >= 0.5 && Number.isInteger(value * 2) ? Promise.resolve() : Promise.reject(new Error('请输入大于等于 0.5 的整数或半积分')) }]}><InputNumber min={0.5} max={100000} step={0.5} precision={1} /></Form.Item>
      {([['price_cents', '会员费（整数分）'], ['credits', '赠送积分']] as const).map(([name, label]) => <Form.Item key={name} name={name} label={label} rules={[{ required: true }]}><InputNumber min={0} precision={0} /></Form.Item>)}
      <Form.Item shouldUpdate noStyle>{() => <Typography.Paragraph strong>预计可做：gpt-image-2.6超高速线路 {form.getFieldValue('cost') ? Math.floor((form.getFieldValue('credits') || 0) / form.getFieldValue('cost')) : 0} 张，gpt-image-2慢速线路 {form.getFieldValue('economy_cost') ? Math.floor((form.getFieldValue('credits') || 0) / form.getFieldValue('economy_cost')) : 0} 张。</Typography.Paragraph>}</Form.Item>
    </Form></Modal>
  </Space></main></div>
}
