import { useEffect, useState } from 'react'
import { Button, Card, DatePicker, Empty, Input, Modal, Pagination, Select, Space, Tag, Typography, message } from 'antd'
import { Link, useSearchParams } from 'react-router-dom'
import { api, promptError, listTaskSummaries, type TaskSummary } from '../api/client'
import { AppHeader } from '../components/AppHeader'
import { BrandLoading } from '../components/Brand'
import { PreviewImage } from '../components/PreviewImage'

import { useAuth } from '../components/AuthProvider'
import dayjs from 'dayjs'

const colors: Record<string, string> = { completed: 'success', partial_failed: 'warning', failed: 'error', cancelled: 'default', running: 'processing', queued: 'blue', cancelling: 'warning' }
export function Tasks() {
  const [tasks, setTasks] = useState<TaskSummary[]>([])
  const [total, setTotal] = useState(0)
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const [search, setSearch] = useSearchParams()
  const page = Math.max(1, Number(search.get('page')) || 1)
  const [version, setVersion] = useState(0)
  const [busy, setBusy] = useState<string>()
  const [caseTask, setCaseTask] = useState<TaskSummary>()
  const [caseTitle, setCaseTitle] = useState('')
  const editCase = (task: TaskSummary) => { setCaseTask(task); setCaseTitle(task.showcase_title || '') }
  const saveCase = async () => {
    if (!caseTask) return
    setBusy(caseTask.id)
    try {
      await api.put(`/admin/tasks/${caseTask.id}/showcase`, { enabled: true, title: caseTitle.trim() })
      message.success(caseTask.is_showcase ? '案例标题已保存' : '已设为优秀案例')
      setCaseTask(undefined); setVersion(v => v + 1)
    } catch (e) { message.error(promptError(e)) }
    finally { setBusy(undefined) }
  }
  const setFilter = (key: string, value?: string) => {
    setSearch(previous => { const next = new URLSearchParams(previous); next.delete('page'); if (value) next.set(key, value); else next.delete(key); return next })
  }
  const toggleCase = async (task: TaskSummary) => {
    setBusy(task.id)
    try { await api.put(`/admin/tasks/${task.id}/showcase`, { enabled: !task.is_showcase }); message.success(task.is_showcase ? '已取消优秀案例' : '已设为优秀案例'); setVersion(v => v + 1) }
    catch (e) { message.error(promptError(e)) }
    finally { setBusy(undefined) }
  }
  const [loading, setLoading] = useState(true)
  const pageSize = 24
  useEffect(() => {
    let active = true
    const controller = new AbortController()
    const load = async () => {
      setLoading(true)
      try {
        const filters = Object.fromEntries(search)
        if (!isAdmin) delete filters.showcase
        const result = await listTaskSummaries(page, pageSize, controller.signal, filters)
        if (active) { setTasks(result.items); setTotal(result.total) }
      } catch {
        if (active) message.error('任务列表加载失败，请刷新页面重试')
      } finally {
        if (active) setLoading(false)
      }
    }
    void load()
    return () => { active = false; controller.abort() }
  }, [page, search, version, isAdmin])
  return <div className="app-shell"><AppHeader /><main className="workspace-content task-history-page"><Card title="任务历史" extra={<Link to="/workspace"><Button>返回工作台</Button></Link>}>
    <Space wrap style={{ marginBottom: 20 }}>
      <Select aria-label="任务状态" placeholder="任务状态" allowClear style={{ width: 150 }} value={search.get('status') || undefined} onChange={value => setFilter('status', value)} options={[['completed', '已完成'], ['partial_failed', '部分失败'], ['failed', '失败'], ['running', '处理中'], ['queued', '排队中'], ['cancelling', '取消中'], ['cancelled', '已取消']].map(([value, label]) => ({ value, label }))} />
      {isAdmin && <Select aria-label="优秀案例状态" placeholder="优秀案例状态" allowClear style={{ width: 170 }} value={search.get('showcase') || undefined} onChange={value => setFilter('showcase', value)} options={[{ value: 'yes', label: '已设为优秀案例' }, { value: 'no', label: '未设为优秀案例' }]} />}
      <DatePicker.RangePicker aria-label="创建时间" value={search.get('created_from') && search.get('created_to') ? [dayjs(search.get('created_from')), dayjs(search.get('created_to'))] : null} onChange={values => {
        setSearch(previous => { const next = new URLSearchParams(previous); next.delete('page'); if (values?.[0] && values[1]) { next.set('created_from', values[0].startOf('day').toISOString()); next.set('created_to', values[1].endOf('day').toISOString()) } else { next.delete('created_from'); next.delete('created_to') } return next })
      }} />
      {isAdmin && <Input.Search key={search.get('creator') || ''} aria-label="创建用户" placeholder="创建用户：ID / 用户名 / 手机号" defaultValue={search.get('creator') || ''} allowClear style={{ width: 280 }} onSearch={value => setFilter('creator', value.trim())} />}
      <Button onClick={() => setSearch({})}>重置筛选</Button>
    </Space>
    {loading ? <BrandLoading compact label="青柚正在整理任务记录…" /> : <>
      {tasks.length ? <div className="task-history-grid">{tasks.map(task => {
        return <article className="task-history-card" key={task.id}>
          <Link className="task-history-images task-history-single-result" to={`/tasks/${task.id}`} aria-label={`查看任务 ${task.id} 详情`}>
              <div className="task-history-image">
                <span className="task-history-image-label">结果</span>
                {task.output_url ? task.media_type === 'video' ? <video muted preload="none" src={task.output_url} style={{ width: '100%', height: '100%', objectFit: 'contain' }} /> : <PreviewImage preview={false} src={task.output_url} alt="生成结果" /> : <div className="task-history-placeholder">{['failed', 'partial_failed'].includes(task.status) ? '暂无结果' : task.status === 'cancelled' ? '已取消' : '等待生成'}</div>}
              </div>
          </Link>
          <div className="task-history-footer">
            {task.is_showcase && <Tag color="gold">优秀案例</Tag>}
            {task.is_showcase && task.showcase_title && <Typography.Text strong>{task.showcase_title}</Typography.Text>}
            {isAdmin && <Typography.Paragraph type="secondary">创建用户：{task.creator_name || '—'}</Typography.Paragraph>}
            <Typography.Paragraph className="task-history-prompt" ellipsis={{ rows: 2 }} title={task.user_prompt || undefined}>{task.user_prompt || '暂无用户提示词记录'}</Typography.Paragraph>
            <dl className="task-history-meta">
              <div><dt>状态</dt><dd><Tag color={colors[task.status]}>{task.status}</Tag></dd></div>
              <div className="task-history-progress"><dt>进度</dt><dd>{task.completed_jobs}/{task.total_jobs}</dd></div>
              <div className="task-history-updated"><dt>更新时间</dt><dd>{task.updated_at ? <time dateTime={task.updated_at}>{new Date(task.updated_at).toLocaleString()}</time> : '—'}</dd></div>
            </dl>
            {isAdmin && <Space wrap>
              {task.is_showcase && <Button disabled={!!busy} onClick={() => editCase(task)}>编辑案例标题</Button>}
              <Button loading={busy === task.id} disabled={!!busy || (!task.is_showcase && (task.status !== 'completed' || !task.output_url))} onClick={() => task.is_showcase ? void toggleCase(task) : editCase(task)}>{task.is_showcase ? '取消优秀案例' : '设为优秀案例'}</Button>
            </Space>}
          </div>
        </article>
      })}</div> : <Empty description={loading ? '正在加载任务' : '暂无任务'} />}
    </>}
    {!!total && <Pagination className="task-history-pagination" current={page} pageSize={pageSize} total={total} onChange={value => setSearch(previous => { const next = new URLSearchParams(previous); next.set('page', String(value)); return next })} showSizeChanger={false} showTotal={value => `共 ${value} 条`} />}
    {/* <Typography.Paragraph type="secondary" className="page-note">任务结果会保留在本地数据库，可进入详情页查看失败原因并重试。</Typography.Paragraph> */}
  </Card></main>
    <Modal title={caseTask?.is_showcase ? '编辑案例标题' : '设为优秀案例'} open={!!caseTask} onOk={() => void saveCase()} onCancel={() => { if (!busy) setCaseTask(undefined) }} confirmLoading={!!busy} cancelButtonProps={{ disabled: !!busy }} okText="保存" cancelText="取消" destroyOnHidden>
      <Typography.Paragraph type="secondary">标题将展示在优秀案例列表，留空则使用默认标题。</Typography.Paragraph>
      <Input aria-label="案例标题" placeholder="输入案例标题" value={caseTitle} maxLength={100} showCount disabled={!!busy} onChange={e => setCaseTitle(e.target.value)} onPressEnter={() => { if (!busy) void saveCase() }} />
    </Modal>
  </div>
}
