import { useEffect, useState } from 'react'
import { Alert, Button, Card, DatePicker, Input, Modal, Space, Table, Tabs, Typography, message } from 'antd'
import dayjs from 'dayjs'
import { BusinessOverview } from './BusinessOverview'
import { api, cleanupStorage, previewStorageCleanup, promptError } from '../api/client'
import { AppHeader } from '../components/AppHeader'
import { useSearchParams } from 'react-router-dom'
export function Operations() {
  const [readiness, setReadiness] = useState<Record<string, string | number | boolean>>()
  const [error, setError] = useState('')
  const [cleanupDate, setCleanupDate] = useState(dayjs().subtract(30, 'day'))
  const [cleanupBusy, setCleanupBusy] = useState(false)
  const [cleanupInfo, setCleanupInfo] = useState<{ count: number; bytes: number; protected: number; sample: string[] }>()
  const formatBytes = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(2)} MB`
  const previewCleanup = async () => {
    try { setCleanupInfo(await previewStorageCleanup(cleanupDate.format('YYYY-MM-DD'))) } catch (e) { message.error(promptError(e)) }
  }
  const executeCleanup = async () => {
    if (!cleanupInfo?.count) return message.info('没有符合条件的图片')
    Modal.confirm({ title: '确认清理图片？', content: `将删除 ${cleanupInfo.count} 个文件，共 ${formatBytes(cleanupInfo.bytes)}。任务记录会保留，但删除后图片无法下载。`, okText: '确认删除', okType: 'danger', cancelText: '取消', onOk: async () => { setCleanupBusy(true); try { const result = await cleanupStorage(cleanupDate.format('YYYY-MM-DD')); message.success(`已删除 ${result.deleted} 个文件`); setCleanupInfo(undefined) } catch (e) { message.error(promptError(e)) } finally { setCleanupBusy(false) } } })
  }
  useEffect(() => {
    api.get('/admin/readiness').then(r => setReadiness(r.data)).catch(e => setError(promptError(e)))
  }, [])
  return <div className="app-shell"><AppHeader /><main className="workspace-content analytics-page"><Tabs items={[
    { key: 'business', label: '经营总览', children: <BusinessOverview /> },
    { key: 'maintenance', label: '系统维护', children: <Space direction="vertical" className="page-stack" size="large">
    {error && <Alert type="error" message={error} />}
    <OssMigration />
    <Card title="发布配置状态"><Typography.Paragraph>数据库：{readiness?.database}；认证：{readiness?.verification_mode}；Secure Cookie：{readiness?.secure_cookie ? '开启' : '关闭'}；套餐数：{readiness?.active_packages}；客服微信：{readiness?.customer_service_configured ? '已配置' : '未配置'}；执行器：单进程。</Typography.Paragraph><Alert type="info" message={String(readiness?.external_acceptance ?? '加载中')} /></Card>
    <Card title="存储图片清理"><Typography.Paragraph type="secondary">按文件最后修改时间清理指定日期以前的上传图、生成图、遮罩和快照。正在执行的任务文件会自动保护；数据库任务记录不会删除。</Typography.Paragraph><Space wrap><DatePicker value={cleanupDate} onChange={d => d && setCleanupDate(d)} /><Button onClick={() => void previewCleanup()}>预览清理范围</Button><Button danger disabled={!cleanupInfo?.count} loading={cleanupBusy} onClick={() => void executeCleanup()}>确认删除</Button></Space>{cleanupInfo && <Alert style={{ marginTop: 16 }} type={cleanupInfo.count ? 'warning' : 'info'} message={`符合条件 ${cleanupInfo.count} 个文件，共 ${formatBytes(cleanupInfo.bytes)}；保护中 ${cleanupInfo.protected} 个文件`} description={cleanupInfo.sample.length ? `示例：${cleanupInfo.sample.join('、')}` : '没有符合条件的图片。'} />}</Card>
  </Space> },
  ]} /></main></div>
}

type RecordRow = Record<string, string | number | null>
export function OperationRecords({ attempts = false }: { attempts?: boolean }) {
  const [search] = useSearchParams()
  const channelId = attempts ? search.get('channel_id') : null
  const [items, setItems] = useState<RecordRow[]>([])
  const [target, setTarget] = useState('')
  const [filter, setFilter] = useState('')
  const [page, setPage] = useState(1)
  const [total, setTotal] = useState(0)
  const [error, setError] = useState('')
  useEffect(() => { api.get(attempts ? '/admin/attempts' : '/admin/audit', { params: { limit: 30, offset: (page - 1) * 30, target_id: filter || undefined, channel_id: channelId || undefined } }).then(r => { setItems(r.data.items); setTotal(r.data.total); setError('') }).catch(e => setError(promptError(e))) }, [attempts, page, filter, channelId])
  const fields = attempts ? [['job_id', '逻辑图片 job'], ['id', '请求记录'], ['channel_name', '渠道快照'], ['model', '模型快照'], ['retry_round', '重试轮次'], ['started_at', '开始'], ['ended_at', '结束'], ['status', '结果'], ['dispatched', '调用 SDK（1/0/未知）'], ['response_after_cancel', '取消后响应'], ['cost_source', '实际成本来源'], ['estimated_cost_cents', '估算分'], ['error_code', '错误类别']] : [['created_at', '时间'], ['actor_id', '操作者'], ['action', '操作'], ['target_id', '对象'], ['reason', '原因'], ['details', '变更摘要']]
  return <div className="app-shell"><AppHeader /><main className="workspace-content"><Card title={attempts ? '调用明细' : '操作审计'}>{error && <Alert type="error" message={error} />}<Input.Search placeholder={attempts ? '按 job ID 筛选' : '按对象 ID 筛选'} value={target} onChange={e => setTarget(e.target.value)} onSearch={() => { setFilter(target); setPage(1) }} style={{ maxWidth: 420, marginBottom: 16 }} /><Table rowKey="id" dataSource={items} scroll={{ x: attempts ? 2400 : 1600 }} pagination={{ current: page, pageSize: 30, total, onChange: setPage }} columns={fields.map(([key, title]) => ({ title, dataIndex: key, render: (v: unknown) => v === null ? '未知' : String(v) }))} /></Card></main></div>
}



type OssMigrationState = { enabled: boolean; bucket?: string; migration: { id: string; status: string; counts: Record<string, number>; released_bytes: number; errors: { path: string; error: string }[] } | null }
function OssMigration() {
  const [state, setState] = useState<OssMigrationState>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [preview, setPreview] = useState<{ count: number; bytes: number; missing: number; rejected: number; unreferenced: number; sample: string[] }>()
  const refresh = async () => {
    try { setState((await api.get('/admin/storage/oss')).data); setError('') }
    catch (e) { setError(promptError(e)) }
  }
  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(), 3000); return () => window.clearInterval(timer) }, [])
  const inspect = async () => {
    setBusy(true)
    try { setPreview((await api.get('/admin/storage/oss/preview')).data) }
    catch (e) { message.error(promptError(e)) }
    finally { setBusy(false) }
  }
  const migrate = (retry = false) => Modal.confirm({
    title: retry ? '重试未完成的图片迁移？' : '迁移图片并删除本地原件？',
    content: '图片上传并校验成功后才删除本地原件。视频不参与迁移。请确认备份已完成；关闭页面不会中断迁移。',
    okText: '确认迁移', cancelText: '取消',
    onOk: async () => {
      try { await api.post('/admin/storage/oss/migrate', { confirm: true, retry }); setPreview(undefined); await refresh() }
      catch (e) { message.error(promptError(e)); throw e }
    },
  })
  const task = state?.migration
  const running = task?.status === 'running'
  const labels: Record<string, string> = { running: '迁移中', interrupted: '已中断，可重试', completed: '已完成', partial_failed: '部分未完成', pending: '待处理', failed: '失败或使用中', done: '已迁移并释放本地原件' }
  return <Card title="对象存储 · 图片迁移">
    {error && <Alert type="error" message={error} />}
    <Typography.Paragraph>{state?.enabled ? `已启用 OSS：${state.bucket}。预览时将检查连接。` : 'OSS 尚未启用，请配置服务器环境变量并重启服务。'}</Typography.Paragraph>
    <Typography.Paragraph type="secondary">图片长期保存在 OSS，处理时使用临时文件。视频继续保存在服务器。OSS 模式下旧版永久图片清理已停用。</Typography.Paragraph>
    <Space wrap>
      <Button disabled={!state?.enabled || running} loading={busy} onClick={() => void inspect()}>预览图片迁移</Button>
      <Button type="primary" disabled={!preview?.count || running} onClick={() => migrate()}>迁移到 OSS 并删除本地原件</Button>
      {task && task.status !== 'completed' && <Button disabled={running} onClick={() => migrate(true)}>重试未完成项</Button>}
    </Space>
    {preview && <Alert style={{ marginTop: 16 }} type="info" message={`待迁移 ${preview.count} 张，共 ${(preview.bytes / 1024 / 1024).toFixed(2)} MB；缺失 ${preview.missing}；拒绝路径 ${preview.rejected}；无直接数据库引用 ${preview.unreferenced}`} description={preview.sample.join('、')} />}
    {task && <><Typography.Paragraph style={{ marginTop: 16 }}>状态：{labels[task.status] || task.status}；{Object.entries(task.counts).map(([key, value]) => `${labels[key] || key} ${value}`).join('；')}；已释放 {(task.released_bytes / 1024 / 1024).toFixed(2)} MB</Typography.Paragraph>
      {task.errors.length > 0 && <Alert type="warning" message="未完成项可重试，迁移失败不会删除本地原件" description={task.errors.map(item => `${item.path}：${item.error}`).join('；')} />}</>}
  </Card>
}
