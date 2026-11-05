import { useEffect, useState } from 'react'
import { Button, Card, Empty, Pagination, Tag, Typography, message } from 'antd'
import { Link } from 'react-router-dom'
import { listTaskSummaries, type TaskSummary } from '../api/client'
import { AppHeader } from '../components/AppHeader'
import { BrandLoading } from '../components/Brand'
import { PreviewImage } from '../components/PreviewImage'

const colors: Record<string, string> = { completed: 'success', partial_failed: 'warning', failed: 'error', cancelled: 'default', running: 'processing', queued: 'blue', cancelling: 'warning' }
export function Tasks() {
  const [tasks, setTasks] = useState<TaskSummary[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const pageSize = 9
  useEffect(() => {
    let active = true
    const controller = new AbortController()
    const load = async () => {
      setLoading(true)
      try {
        const result = await listTaskSummaries(page, pageSize, controller.signal)
        if (active) { setTasks(result.items); setTotal(result.total) }
      } catch {
        if (active) message.error('任务列表加载失败，请刷新页面重试')
      } finally {
        if (active) setLoading(false)
      }
    }
    void load()
    return () => { active = false; controller.abort() }
  }, [page])
  return <div className="app-shell"><AppHeader /><main className="workspace-content"><Card title="任务历史" extra={<Link to="/workspace"><Button>返回工作台</Button></Link>}>
    {loading ? <BrandLoading compact label="青柚正在整理任务记录…" /> : <>
      {tasks.length ? <div className="task-history-grid">{tasks.map(task => {
        return <article className="task-history-card" key={task.id}>
          <Link className="task-history-images" to={`/tasks/${task.id}`} aria-label={`查看任务 ${task.id} 详情`}>
              <div className="task-history-image">
                <span className="task-history-image-label">原待图</span>
                {task.source_url ? <PreviewImage preview={false} src={task.source_url} alt="原待图" /> : <div className="task-history-placeholder">暂无原图</div>}
              </div>
              <div className="task-history-image">
                <span className="task-history-image-label">生成结果</span>
                {task.output_url ? task.media_type === 'video' ? <video muted preload="none" src={task.output_url} style={{ width: '100%', height: '100%', objectFit: 'contain' }} /> : <PreviewImage preview={false} src={task.output_url} alt="生成结果" /> : <div className="task-history-placeholder">{['failed', 'partial_failed'].includes(task.status) ? '暂无结果' : task.status === 'cancelled' ? '已取消' : '等待生成'}</div>}
              </div>
          </Link>
          <div className="task-history-footer">
            <Typography.Paragraph className="task-history-prompt" ellipsis={{ rows: 2 }} title={task.user_prompt || undefined}>{task.user_prompt || '暂无用户提示词记录'}</Typography.Paragraph>
            <dl className="task-history-meta">
              <div><dt>状态</dt><dd><Tag color={colors[task.status]}>{task.status}</Tag></dd></div>
              <div className="task-history-progress"><dt>进度</dt><dd>{task.completed_jobs}/{task.total_jobs}</dd></div>
              <div className="task-history-updated"><dt>更新时间</dt><dd>{task.updated_at ? <time dateTime={task.updated_at}>{new Date(task.updated_at).toLocaleString()}</time> : '—'}</dd></div>
            </dl>
          </div>
        </article>
      })}</div> : <Empty description={loading ? '正在加载任务' : '暂无任务'} />}
    </>}
    {!!total && <Pagination className="task-history-pagination" current={page} pageSize={pageSize} total={total} onChange={setPage} showSizeChanger={false} showTotal={value => `共 ${value} 条`} />}
    <Typography.Paragraph type="secondary" className="page-note">任务结果会保留在本地数据库，可进入详情页查看失败原因并重试。</Typography.Paragraph>
  </Card></main></div>
}
