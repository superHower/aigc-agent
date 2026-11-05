import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Empty, Form, Image, Input, InputNumber, Modal, Pagination, Popconfirm, Space, Switch, Typography, Upload, message } from 'antd'
import { Link } from 'react-router-dom'
import { api, promptError } from '../api/client'
import { AppHeader } from '../components/AppHeader'
import { BrandLoading } from '../components/Brand'

type Case = { id: string; title: string; description: string; image_url: string; preview_url: string; published: boolean; featured: boolean; sort_order: number }

function CaseCard({ item }: { item: Case }) {
  const host = useRef<HTMLElement>(null)
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    const observer = new IntersectionObserver(entries => { if (entries.some(entry => entry.isIntersecting)) { setVisible(true); observer.disconnect() } }, { rootMargin: '240px' })
    if (host.current) observer.observe(host.current)
    return () => observer.disconnect()
  }, [])
  return <article ref={host} className="showcase-case">
    <div className="showcase-caption"><Typography.Title level={2}>{item.title}</Typography.Title><Typography.Paragraph>{item.description}</Typography.Paragraph><Typography.Text type="secondary">点击图片查看高清完整案例，可放大阅读</Typography.Text></div>
    <div className="showcase-image">{visible ? <Image src={item.preview_url} preview={{ src: item.image_url }} alt={item.title} loading="lazy" /> : <div style={{ minHeight: 360 }} />}</div>
  </article>
}

export function Cases({ home = false }: { home?: boolean }) {
  const [items, setItems] = useState<Case[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [version, setVersion] = useState(0)
  const size = home ? 3 : 5
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true); setError('')
    api.get('/cases', { params: { featured: home, limit: size, offset: (page - 1) * size }, signal: controller.signal })
      .then(r => { setItems(r.data.items); setTotal(r.data.total) })
      .catch(e => { if (!controller.signal.aborted) setError(promptError(e)) })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [home, page, version])
  return <div className="app-shell"><AppHeader /><main className="workspace-content showcase-page">
    <section className="showcase-hero"><span className="showcase-eyebrow">青柚 · 优秀案例</span><Typography.Title>{home ? '看看青柚能帮你做什么' : '好创意，值得被看见'}</Typography.Title><Typography.Paragraph>从真实的创作效果中寻找灵感，开始你的下一次创作。</Typography.Paragraph><Space wrap><Link to="/workspace"><Button type="primary" size="large">开始创作</Button></Link>{home && <Link to="/cases"><Button size="large">查看全部案例</Button></Link>}</Space></section>
    {error && <Alert type="error" message={error} action={<Button onClick={() => setVersion(v => v + 1)}>重新加载</Button>} />}
    {loading ? <BrandLoading compact label="青柚正在准备优秀案例…" /> : items.length ? items.map(item => <CaseCard key={item.id} item={item} />) : !error && <Card className="panel-card"><Empty description="优秀案例正在准备中，先试试你的创意吧" /><Link to="/workspace"><Button type="primary">打开工作台</Button></Link></Card>}
    {!home && total > size && <Pagination current={page} pageSize={size} total={total} showSizeChanger={false} onChange={value => { setPage(value); window.scrollTo({ top: 0, behavior: 'smooth' }) }} />}
  </main></div>
}

export function CaseManagement() {
  const [items, setItems] = useState<Case[]>([])
  const [editing, setEditing] = useState<Case>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [form] = Form.useForm()
  const load = () => api.get('/admin/cases').then(r => setItems(r.data.items))
  useEffect(() => { void load().catch(e => setError(promptError(e))) }, [])
  const edit = (item: Case) => { setEditing(item); form.setFieldsValue({ ...item, published: !!item.published, featured: !!item.featured }) }
  return <div className="app-shell"><AppHeader /><main className="workspace-content showcase-page">
    <Card title="优秀案例管理" className="panel-card" extra={<Upload accept="image/png,image/jpeg,image/webp" showUploadList={false} disabled={busy} beforeUpload={file => {
      const data = new FormData(); data.append('file', file); setBusy(true)
      api.post('/admin/cases', data).then(r => { edit(r.data); return load() }).catch(e => setError(promptError(e))).finally(() => setBusy(false)); return false
    }}><Button type="primary" loading={busy}>上传新案例</Button></Upload>}>
      <Typography.Paragraph type="secondary">上传后先保存为草稿。发布前请检查截图，遮挡邮箱、手机号、渠道等不宜公开的信息。</Typography.Paragraph>
      {error && <Alert type="error" message={error} action={<Button onClick={() => { void load().then(() => setError('')).catch(e => setError(promptError(e))) }}>重新加载</Button>} />}
      {!items.length && <Empty description="暂无案例，上传一张任务截图开始" />}
      {items.map(item => <div className="showcase-admin-row" key={item.id}><Image width={180} src={item.preview_url} preview={{ src: item.image_url }} /><div><Typography.Title level={4}>{item.title}</Typography.Title><Typography.Paragraph>{item.published ? '已发布' : '草稿'} · {item.featured ? '首页精选' : '普通案例'} · 排序 {item.sort_order}</Typography.Paragraph><Space><Button onClick={() => edit(item)}>编辑 / 发布</Button><Popconfirm title="删除此案例？" onConfirm={async () => { try { await api.delete(`/admin/cases/${item.id}`); await load() } catch (e) { setError(promptError(e)) } }}><Button danger>删除</Button></Popconfirm></Space></div></div>)}
    </Card>
    <Modal title="编辑优秀案例" open={!!editing} onCancel={() => setEditing(undefined)} confirmLoading={busy} onOk={async () => {
      try { const values = await form.validateFields(); setBusy(true); await api.put(`/admin/cases/${editing!.id}`, values); setEditing(undefined); await load(); message.success('案例已保存') } catch (e) { message.error(promptError(e)) } finally { setBusy(false) }
    }} width={800}>
      {editing && <Image width="100%" style={{ maxHeight: 260, objectFit: 'contain' }} src={editing.preview_url} preview={{ src: editing.image_url }} />}
      <Form form={form} layout="vertical"><Form.Item name="title" label="案例标题" rules={[{ required: true, whitespace: true }]}><Input maxLength={100} /></Form.Item><Form.Item name="description" label="案例描述"><Input.TextArea rows={4} maxLength={5000} /></Form.Item><Space align="start"><Form.Item name="published" label="公开发布" valuePropName="checked"><Switch /></Form.Item><Form.Item name="featured" label="首页精选" valuePropName="checked"><Switch /></Form.Item><Form.Item name="sort_order" label="排序（越小越靠前）"><InputNumber min={0} max={100000} precision={0} /></Form.Item></Space></Form>
    </Modal>
  </main></div>
}
