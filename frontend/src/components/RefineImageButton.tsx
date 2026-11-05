import { useRef, useState } from 'react'
import { Alert, Button, Image, Input, Modal, Typography, message } from 'antd'
import { api, idempotencyKey, promptError, type TaskJob } from '../api/client'

export function RefineImageButton({ job, disabled, onSubmitted }: { job: TaskJob; disabled?: boolean; onSubmitted?: () => void }) {
  const [open, setOpen] = useState(false)
  const [prompt, setPrompt] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const submission = useRef<{ prompt: string; key: string }>()
  return <><Button size="small" disabled={disabled || job.status !== 'done'} title={disabled ? '请等待当前任务结束后重新生成' : '只重新生成此张图片，保留原结果'} onClick={() => { setPrompt(job.prompt ?? ''); setOpen(true); setError('') }}>重新生成</Button>
    <Modal title="重新生成此张图片" open={open} confirmLoading={busy} okText="开始生成" cancelText="取消" okButtonProps={{ disabled: !prompt.trim() }} onCancel={() => { if (!busy) setOpen(false) }} onOk={async () => {
      if (busy || !prompt.trim()) return
      setBusy(true); setError('')
      if (submission.current?.prompt !== prompt.trim()) submission.current = { prompt: prompt.trim(), key: idempotencyKey() }
      try {
        await api.post(`/task/${job.task_id}/jobs/${job.id}/rerun`, { prompt: prompt.trim() }, { headers: { 'Idempotency-Key': submission.current.key } })
        submission.current = undefined; setOpen(false); setPrompt(''); onSubmitted?.(); message.success('已在当前任务中提交重试，原结果保留')
      } catch (reason) { setError(promptError(reason)) } finally { setBusy(false) }
    }}>
      {job.source_id && <Image src={`/api/files/${job.source_id}`} alt="原待处理图" width={160} />}
      <Typography.Paragraph type="secondary">仅重新生成这张图片，原结果保留。可以保持当前提示词，也可以修改后生成；按生成张数正常计费。</Typography.Paragraph>
      {error && <Alert type="error" message={error} />}
      <Input.TextArea aria-label="重试提示词" placeholder="编辑本步骤的提示词" value={prompt} onChange={event => setPrompt(event.target.value)} maxLength={32000} autoSize={{ minRows: 4, maxRows: 10 }} />
    </Modal></>
}
