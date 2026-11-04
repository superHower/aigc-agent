import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Checkbox, Input, InputNumber, Layout, Popconfirm, Progress, Space, Tag, Typography, message } from 'antd'
import { PlayCircleOutlined } from '@ant-design/icons'
import { Link } from 'react-router-dom'
import type { UploadProps } from 'antd'
import { api, cancelTask, generateMultiImage, idempotencyKey, promptError, uploadFiles, type UploadedFile } from '../api/client'
import { useTaskProgress } from '../hooks/useTaskProgress'
import { AppHeader } from '../components/AppHeader'
import { FrozenCreditsNotice } from '../components/FrozenCreditsNotice'
import { TaskResults } from '../components/TaskResults'
import { PromptTemplatePicker } from '../components/PromptTemplatePicker'
import { useAuth } from '../components/AuthProvider'
import { WorkspaceUpload } from '../components/WorkspaceUpload'
import { BrandProgress } from '../components/Brand'

const ratioOptions = [
  { label: '原比例', value: 'original' },
  { label: '方形（1:1）', value: '1:1' },
  { label: '标准竖屏（3:4）', value: '3:4' },
  { label: '标准横屏（4:3）', value: '4:3' },
  { label: '竖屏（9:16）', value: '9:16' },
  { label: '横屏（16:9）', value: '16:9' },
]
const terminalStatuses = ['completed', 'partial_failed', 'failed', 'cancelled']
export function Workspace() {
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const [available, setAvailable] = useState<number | null>(null)
  const [costPerImage, setCostPerImage] = useState(20)
  const [maxProcessingCount, setMaxProcessingCount] = useState(50)
  const submission = useRef<{ payload: string; key: string } | null>(null)
  useEffect(() => {
    if (isAdmin) { setAvailable(0); return }
    const refresh = () => Promise.all([api.get('/account/credits'), api.get('/recharge')])
      .then(([r, c]) => { setAvailable(r.data.available); setCostPerImage(c.data.current_plan.cost); setMaxProcessingCount(c.data.current_plan.max_processing_count) })
      .catch(() => setAvailable(null))
    void refresh()
    const timer = window.setInterval(() => void refresh(), 10000)
    return () => window.clearInterval(timer)
  }, [isAdmin])

  const [files, setFiles] = useState<UploadedFile[]>([])
  const [referenceFiles, setReferenceFiles] = useState<UploadedFile[]>([])
  const [prompt, setPrompt] = useState('')
  const [outputCount, setOutputCount] = useState<number | null>(1)
  const [ratios, setRatios] = useState<string[]>(['original'])
  const [selectedFile, setSelectedFile] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const uploadInProgress = useRef(false)
  const [taskId, setTaskId] = useState<string | null>(null)
  const { task, error: taskError, refresh: refreshTask } = useTaskProgress(taskId)

  const processingLimit = isAdmin ? Number.MAX_SAFE_INTEGER : maxProcessingCount
  const validOutputCount = outputCount !== null && Number.isInteger(outputCount) && outputCount >= 1 && outputCount <= processingLimit
  const hasTargets = files.length > 0
  const imageCount = (hasTargets ? files.length : validOutputCount ? outputCount! : 0) * ratios.length
  const currentFile = files.find(file => file.file_id === selectedFile) ?? files[0]
  const referenceIds = referenceFiles.map(file => file.file_id)
  const hasReferences = referenceIds.length > 0

  const removeFile = (fileId: string) => {
    setFiles(previous => previous.filter(file => file.file_id !== fileId))
    if (selectedFile === fileId) setSelectedFile(null)
  }
  const makeUploadProps = (role: 'source' | 'reference'): UploadProps => {
    const existing = role === 'reference' ? referenceFiles : files
    const limit = role === 'reference' ? 5 : processingLimit
    const save = role === 'reference' ? setReferenceFiles : setFiles
    return {
      multiple: limit > 1,
      fileList: [],
      accept: 'image/png,image/jpeg,image/webp',
      showUploadList: false,
      disabled: uploading || submitting,
      beforeUpload: async (file, batch) => {
        if (file !== batch[batch.length - 1] || uploadInProgress.current) return false
        if (batch.length > limit || (limit > 1 && existing.length + batch.length > limit)) {
          message.warning(`最多上传 ${limit} 张图片`)
          return false
        }
        uploadInProgress.current = true
        setUploading(true)
        try {
          const result = await uploadFiles([...batch].sort((a, b) => a.name.localeCompare(b.name, 'zh-CN', { numeric: true })))
          const next = (limit === 1 ? result.files : [...existing, ...result.files])
            .sort((a, b) => a.filename.localeCompare(b.filename, 'zh-CN', { numeric: true }))
          save(next)
          if (role === 'source') setSelectedFile(next[0]?.file_id ?? null)
        } catch (reason) { message.error(promptError(reason)) }
        finally { uploadInProgress.current = false; setUploading(false) }
        return false
      },
    }
  }

  const generate = async () => {
    if (!prompt.trim()) { message.warning('请填写创作提示词'); return }
    if (!ratios.length) { message.warning('请选择至少一种输出比例'); return }
    if (!hasTargets && !validOutputCount) {
      message.warning(isAdmin ? '创作数量须为大于 0 的整数' : `创作数量须为 1–${processingLimit} 的整数`)
      return
    }
    if (files.length > processingLimit) {
      message.warning(`当前套餐最多处理 ${processingLimit} 张图片，请移除多余图片`)
      return
    }
    setSubmitting(true)
    try {
      const payload = {
        mode: hasTargets ? (hasReferences ? 'reference' : 'shared') : 'free',
        source_ids: hasTargets ? files.map(file => file.file_id) : [],
        prompt,
        aspect_ratios: ratios,
        ...(!hasTargets ? { output_count: outputCount } : {}),
        ...(hasReferences ? { reference_file_ids: referenceIds } : {}),
        quality: 'high',
      }
      const preview = (await api.post('/generate/preview', payload)).data
      setAvailable(preview.available)
      if (preview.required_credits > preview.available) { message.error('可用积分不足，请前往充值中心充值。本次未扣费。'); return }
      const serialized = JSON.stringify(payload)
      if (submission.current?.payload !== serialized) submission.current = { payload: serialized, key: idempotencyKey() }
      const result = await generateMultiImage(payload, submission.current!.key)
      submission.current = null
      setTaskId(result.task_id)
      message.success('任务已提交，可继续提交其他任务；所有任务共享并发额度')
    } catch (reason) { message.error(promptError(reason)) }
    finally { setSubmitting(false) }
  }

  const cancelCurrentTask = async () => {
    if (!taskId) return
    try { await cancelTask(taskId); message.success('已请求取消本次任务'); refreshTask() }
    catch (reason) { message.error(promptError(reason)) }
  }

  return (
    <Layout className="app-shell">
      <AppHeader />
      <Layout.Content className="workspace-content">
        <Card title="图片创作" className="panel-card">
          <Typography.Paragraph type="secondary">
            输入提示词即可创作，也可上传待处理图片批量编辑。参考图可选，用于提供场景、风格或内容参考。
          </Typography.Paragraph>
          <div className="workspace-reference-uploads">
            <WorkspaceUpload title="参考图（可选）" files={referenceFiles} limit={5} uploadProps={makeUploadProps('reference')} onRemove={id => setReferenceFiles(previous => previous.filter(file => file.file_id !== id))} />
            <WorkspaceUpload title="待处理图片（可选）" files={files} limit={processingLimit} uploadProps={makeUploadProps('source')} onRemove={removeFile} selectedId={currentFile?.file_id} onSelect={setSelectedFile} />
          </div>
        </Card>
        <Card title="提示词与生成设置" className="panel-card">
          <Space direction="vertical" size="middle" className="page-stack">
            <div className="option-card">
              <Typography.Title level={5}>创作提示词</Typography.Title>
              <PromptTemplatePicker value={prompt} onChange={setPrompt} />
              <Input.TextArea aria-label="创作提示词" value={prompt} onChange={event => setPrompt(event.target.value)}
                maxLength={32000} showCount autoSize={{ minRows: 4, maxRows: 10 }}
                placeholder="描述想要的画面或图片编辑要求。上传参考图时，可说明需要参考的场景、风格或内容，以及待处理图片中需要保留的部分。" />
            </div>
            {hasTargets ? (
              <Typography.Text type="secondary">已上传 {files.length} 张待处理图片，每张按所选比例各生成一张。</Typography.Text>
            ) : (
              <Space direction="vertical">
                <Space><Typography.Text>创作数量</Typography.Text><InputNumber aria-label="创作数量" min={1} max={isAdmin ? undefined : processingLimit} step={1} value={outputCount} onChange={setOutputCount} /></Space>
                <Typography.Text type="secondary">
                  {hasReferences ? '根据参考图和提示词创作' : '根据提示词创作'}，每次按所选比例各生成一张。{!isAdmin && `最多创作 ${processingLimit} 次。`}
                </Typography.Text>
              </Space>
            )}
            <Typography.Text strong>输出比例（每种比例生成一张，独立处理）</Typography.Text>
            {!hasTargets && !hasReferences && ratios.includes('original') && <Typography.Text type="secondary">未上传图片时，“原比例”默认使用 1:1。</Typography.Text>}
            <Checkbox.Group options={ratioOptions} value={ratios} onChange={values => setRatios(values.map(String))} />
          </Space>
        </Card>
        <Card className="panel-card">
          <Space wrap>
            <Button type="primary" icon={<PlayCircleOutlined />} loading={submitting}
              disabled={!prompt.trim() || !ratios.length || files.length > processingLimit || (!hasTargets && !validOutputCount) || uploading || submitting || (!!task && !terminalStatuses.includes(task.status)) || (!isAdmin && (available === null || available < imageCount * costPerImage))}
              onClick={() => void generate()}>提交创作任务</Button>
            <Typography.Text type="secondary" aria-live="polite">
              预计生成 {imageCount} 张图片{!isAdmin && `，需要 ${imageCount * costPerImage} 积分`}
            </Typography.Text>
            <Link to="/tasks">查看所有并行任务</Link>
          </Space>
        </Card>
        {taskId && (
          <Card
            title="任务进度与生成结果"
            className="panel-card"
            extra={<Link to={`/tasks/${taskId}`}>任务详情</Link>}
          >
            <Typography.Text>
              自动重试 {task?.auto_retry_count ?? 0} / {task?.auto_retry_limit === 0 ? '不限' : task?.auto_retry_limit ?? 3} 轮
            </Typography.Text>
            <Progress
              percent={Math.round((task?.progress ?? 0) * 100)}
              status={
                task?.status === 'failed' || task?.status === 'partial_failed'
                  ? 'exception'
                  : task?.status === 'completed'
                    ? 'success'
                    : task && terminalStatuses.includes(task.status)
                      ? 'normal'
                      : 'active'
              }
            />
            {(!task || !terminalStatuses.includes(task.status)) && <BrandProgress />}
            <Space wrap>
              <Tag>{task?.status ?? 'queued'}</Tag>
              <Typography.Text>
                成功 {task?.completed_jobs ?? 0} / {task?.total_jobs ?? 0}
              </Typography.Text>
              <Typography.Text>
                失败 {task?.failed_jobs ?? 0} · 取消 {task?.cancelled_jobs ?? 0}
              </Typography.Text>
              <Typography.Text>
                执行中 {task?.jobs.filter((job) => job.status === 'processing').length ?? 0} ·
                排队 {task?.jobs.filter((job) => job.status === 'pending').length ?? 0}
              </Typography.Text>
              <Typography.Text>全局并发上限 {task?.max_concurrency ?? '—'}</Typography.Text>
              {isAdmin ? <Typography.Text>实际成本以核实账单为准</Typography.Text> : <Typography.Text>已扣 {task?.credit_summary?.settled ?? 0} 积分</Typography.Text>}
              {!isAdmin && <FrozenCreditsNotice amount={task?.credit_summary?.frozen ?? 0} abnormal={!!task && terminalStatuses.includes(task.status)} taskId={taskId ?? undefined} />}
              <Popconfirm
                title="确定取消本次任务吗？"
                description="排队中的步骤会停止，正在执行的步骤可能在当前请求结束后停止。"
                okText="取消任务"
                cancelText="继续执行"
                onConfirm={() => void cancelCurrentTask()}
              >
                <Button
                  danger
                  disabled={
                    !taskId ||
                    !task ||
                    terminalStatuses.includes(task.status) ||
                    task.status === 'cancelling'
                  }
                >
                  {task?.status === 'cancelling' ? '正在取消…' : '取消本次任务'}
                </Button>
              </Popconfirm>
            </Space>
            {taskError && <Alert type="error" message={taskError} />}
            <div className="generated-results">
              <Button
                href={`/api/task/${taskId}/download`}
                disabled={
                  !task?.jobs.some((job) => job.output_url && (job.step.startsWith('custom_') || job.step.startsWith('prompt_')))
                }
              >
                {task && !terminalStatuses.includes(task.status)
                  ? '下载已生成图片 ZIP'
                  : '全部下载 ZIP'}
              </Button>
              <TaskResults jobs={task?.jobs ?? []} active={!task || !terminalStatuses.includes(task.status)} onSubmitted={refreshTask} />
            </div>
          </Card>
        )}
      </Layout.Content>
    </Layout>
  )
}
