import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Checkbox, ConfigProvider, InputNumber, Layout, Modal, Progress, Radio, Skeleton, Space, Table, Tag, Typography, message } from 'antd'
import { BrandLoading } from '../components/Brand'
import { PreviewImage } from '../components/PreviewImage'
import type { UploadProps } from 'antd'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api, cancelTask, generateMultiImage, idempotencyKey, promptError, retryTask, uploadFiles, type CreationRow, type TaskJob, type UploadedFile } from '../api/client'
import { AppHeader } from '../components/AppHeader'
import { FrozenCreditsNotice } from '../components/FrozenCreditsNotice'
import { PromptTemplatePicker } from '../components/PromptTemplatePicker'
import { ReferencePromptInput, remapReferences, referenceLabel, referenceError } from '../components/ReferencePromptInput'
import { WorkspaceUpload } from '../components/WorkspaceUpload'
import { expandReferencePrompts } from '../services/references'
import { useAuth } from '../components/AuthProvider'
import { useTaskProgress } from '../hooks/useTaskProgress'
import { readGuestDraft, saveGuestDraft, type GuestDraft, type DraftFile } from '../services/guestDraft'
import { DeleteOutlined, DownloadOutlined, PictureOutlined, ReloadOutlined } from '@ant-design/icons'

const ratioOptions = ['original', '1:1', '3:4', '4:3', '9:16', '16:9'].map(value => ({ value, label: value === 'original' ? '原比例' : value }))
const terminal = ['completed', 'partial_failed', 'failed', 'cancelled']
const jobLabels: Record<string, string> = { pending: '排队中', processing: '生成中', done: '已完成', failed: '生成失败', cancelled: '已取消' }
type Overrides = Partial<Pick<CreationRow, 'prompt' | 'aspect_ratios' | 'output_count'>>
type Row = CreationRow & { file?: UploadedFile; overrides: Overrides; jobs: TaskJob[] }
const uploaded = (id: string, name: string): UploadedFile => ({ file_id: id, filename: name, url: `/api/files/${id}`, width: 0, height: 0, size: 0, content_type: 'image/png' })

export function Workspace({ readOnly = false }: { readOnly?: boolean }) {
  const { id } = useParams()
  const [search] = useSearchParams()
  const navigate = useNavigate()
  const { user, loading: authLoading } = useAuth()
  const isAdmin = user?.role === 'admin'
  const { task, error, refresh } = useTaskProgress(id ?? null, readOnly)
  const [files, setFiles] = useState<UploadedFile[]>([])
  const [references, setReferences] = useState<UploadedFile[]>([])
  const [prompt, setPrompt] = useState('')
  const [ratios, setRatios] = useState<string[]>(['original'])
  const [count, setCount] = useState<number | null>(1)
  const [overrides, setOverrides] = useState<Record<string, Overrides>>({})
  const [rowIds, setRowIds] = useState<Record<string, string>>({})
  const [rowCopies, setRowCopies] = useState<Record<string, string[]>>({})
  const [uploading, setUploading] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [available, setAvailable] = useState<number | null>(null)
  const [baseCost, setCost] = useState(20)
  const [generationMode, setGenerationMode] = useState<'standard' | 'economy'>('standard')
  const cost = generationMode === 'economy' ? baseCost / 2 : baseCost
  const retryCost = task?.generation_mode === 'economy' ? baseCost / 2 : baseCost
  const [limit, setLimit] = useState(50)
  const [dirty, setDirty] = useState(false)
  const hydrated = useRef<string | null>(null)
  const uploadingRef = useRef(false)
  const submission = useRef<{ body: string; key: string } | null>(null)
  const localFiles = useRef(new Map<string, File>())
  const localUrls = useRef<string[]>([])
  const draftLoaded = useRef(false)
  const [restoring, setRestoring] = useState(false)
  const [draftFailure, setDraftFailure] = useState('')
  const [restoreVersion, setRestoreVersion] = useState(0)
  const active = !!task && !terminal.includes(task.status)

  useEffect(() => {
    if (readOnly || !user || isAdmin) return
    const load = () => Promise.all([api.get('/account/credits'), api.get('/recharge')]).then(([a, b]) => {
      setAvailable(a.data.available); setCost(b.data.current_plan.cost); setLimit(b.data.current_plan.max_processing_count)
    }).catch(() => setAvailable(null))
    void load(); const timer = window.setInterval(() => void load(), 10000)
    return () => window.clearInterval(timer)
  }, [user?.id, isAdmin, readOnly])

  useEffect(() => () => { localUrls.current.forEach(url => URL.revokeObjectURL(url)) }, [])
  useEffect(() => {
    if (id || authLoading || draftLoaded.current) return
    if (search.get('fresh') === '1') { draftLoaded.current = true; return }
    let active = true
    setRestoring(true); setDraftFailure('')
    const restore = async () => {
      const draft = await readGuestDraft()
      if (!active || !draft) return
      const restored = new Map<string, UploadedFile>()
      for (const file of [...draft.files, ...draft.references]) {
        const original = new File([file.blob], file.name, { type: file.blob.type })
        if (user) {
          const response = await uploadFiles([original])
          restored.set(file.id, response.files[0])
        } else {
          const url = URL.createObjectURL(original); localUrls.current.push(url); localFiles.current.set(file.id, original)
          restored.set(file.id, { ...uploaded(file.id, file.name), url, size: original.size, content_type: original.type })
        }
      }
      if (!active) return
      const remap = (key: string) => restored.get(key)?.file_id ?? key
      setFiles(draft.files.map(file => restored.get(file.id)!)); setReferences(draft.references.map(file => restored.get(file.id)!))
      setGenerationMode(draft.generationMode ?? 'standard'); setPrompt(draft.prompt); setRatios(draft.ratios); setCount(draft.count)
      setOverrides(Object.fromEntries(Object.entries(draft.overrides).map(([key, value]) => [remap(key), value as Overrides])))
      setRowIds(Object.fromEntries(Object.entries(draft.rowIds).map(([key, value]) => [remap(key), remap(value)])))
      setRowCopies(Object.fromEntries(Object.entries(draft.rowCopies).map(([key, value]) => [remap(key), value])))
      setDirty(true)
      if (user) { await saveGuestDraft(null); message.success('创作草稿已恢复，请确认后提交生成') }
    }
    void restore().then(() => { if (active) draftLoaded.current = true }).catch(reason => {
      if (active) { setDraftFailure(reason instanceof Error ? reason.message : '草稿恢复失败，请重试'); message.error('草稿恢复失败，原草稿仍保留') }
    }).finally(() => { if (active) setRestoring(false) })
    return () => { active = false }
  }, [id, authLoading, user?.id, restoreVersion])

  useEffect(() => {
    if (!id) {
      hydrated.current = null; setFiles([]); setReferences([]); setPrompt(''); setRatios(['original']); setCount(1); setOverrides({}); setRowIds({}); setRowCopies({}); setDirty(false)
      return
    }
    if (!task || task.id !== id || hydrated.current === id) return
    hydrated.current = id
    const displayFile = (source: string, name: string) => ({ ...uploaded(source, name), url: task.file_urls?.[source] ?? `/api/files/${source}` })
    setGenerationMode(task.generation_mode ?? 'standard')
    const snapshot = task.workspace
    const ids = snapshot?.source_ids ?? [...new Set(task.jobs.map(job => job.source_id).filter(Boolean))]
    setFiles(ids.map(source => displayFile(source, task.jobs.find(job => job.source_id === source)?.source_filename ?? source)))
    const refIds = snapshot?.reference_file_ids ?? [...new Set(task.jobs.flatMap(job => job.reference_urls ?? []))].map(url => url.split('/').pop()!)
    setReferences(refIds.map((source, index) => displayFile(source, referenceLabel(index))))
    setPrompt(snapshot?.prompt ?? task.user_prompt ?? '')
    setRatios(snapshot?.aspect_ratios ?? ['original']); setCount(snapshot?.output_count ?? 1)
    const restored: Record<string, Overrides> = {}; const restoredIds: Record<string, string> = {}; const copies: Record<string, string[]> = {}
    if (snapshot) for (const row of snapshot.rows) {
      const key = row.source_id || 'free'; if (!restoredIds[key]) restoredIds[key] = row.id; else (copies[key] ??= []).push(row.id)
      restored[row.id] = Object.fromEntries((row.overridden_fields ?? ['prompt', 'aspect_ratios', 'output_count']).map(field => [field, row[field as keyof CreationRow]]))
    }
    else for (const source of ids.length ? ids : ['']) {
      const jobs = task.jobs.filter(job => job.source_id === source)
      const legacyRatios = [...new Set(jobs.map(job => job.aspect_ratio ?? (ratioOptions.some(option => option.value === job.target_id) ? job.target_id! : '')).filter(Boolean))]
      restored[source || 'free'] = { prompt: jobs[0]?.user_prompt ?? '', ...(legacyRatios.length ? { aspect_ratios: legacyRatios } : {}) }
    }
    setOverrides(restored); setRowIds(restoredIds); setRowCopies(copies); setDirty(false)
  }, [id, task])

  const rows: Row[] = (files.length ? files : [undefined]).flatMap(file => {
    const key = file?.file_id ?? 'free'; const ids = [rowIds[key] ?? key, ...(rowCopies[key] ?? [])]
    return ids.map((rowId, rowIndex) => { const own = overrides[rowId] ?? {}
      return { id: rowId, source_id: file?.file_id ?? '', prompt: own.prompt ?? prompt,
        aspect_ratios: own.aspect_ratios ?? ratios, output_count: own.output_count ?? count ?? 0,
        file, overrides: own, jobs: task?.jobs.filter(job => job.row_id ? job.row_id === rowId : rowIndex === 0 && job.source_id === (file?.file_id ?? '')) ?? [] }
    })
  })
  const total = rows.reduce((sum, row) => sum + row.aspect_ratios.length * row.output_count, 0)
  const valid = rows.every(row => row.prompt.trim() && !referenceError(row.prompt, references.length) && !row.prompt.includes('（已移除的参考图）') && row.aspect_ratios.length && Number.isInteger(row.output_count) && row.output_count > 0)
    && (!user || isAdmin || total <= limit)
  const edit = (row: Row, field: keyof Overrides, value: string | string[] | number | undefined) => {
    setOverrides(previous => ({ ...previous, [row.id]: { ...previous[row.id], [field]: value } })); setDirty(true)
  }
  const copyRow = (row: Row) => {
    const key = row.source_id || 'free'; const copyId = `${key}-copy-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    setOverrides(previous => ({ ...previous, [copyId]: { prompt: row.prompt, aspect_ratios: [...row.aspect_ratios], output_count: row.output_count } }))
    setRowCopies(previous => {
      const next = [...(previous[key] ?? [])]
      const position = row.id === (rowIds[key] ?? key) ? 0 : next.indexOf(row.id) + 1
      next.splice(position, 0, copyId)
      return { ...previous, [key]: next }
    })
    setDirty(true); message.success('已在下方复制创作行')
  }
  const updateReferences = (next: UploadedFile[]) => {
    setPrompt(value => remapReferences(value, references, next))
    setOverrides(previous => Object.fromEntries(Object.entries(previous).map(([key, own]) => [key, { ...own, ...(own.prompt !== undefined ? { prompt: remapReferences(own.prompt, references, next) } : {}) }])))
    setReferences(next); setDirty(true)
  }
  const expandReferences = () => {
    if (id || files.length !== 1 || !references.length || !prompt.includes('参考图X')) return
    const template = rows[0]
    if (!template.aspect_ratios.length || !Number.isInteger(template.output_count) || template.output_count < 1) {
      message.warning('请先设置步骤的比例和数量'); return
    }
    const amount = references.length * template.aspect_ratios.length * template.output_count
    if (!isAdmin && amount > limit) {
      message.warning(`展开后预计生成 ${amount} 张，超过套餐上限 ${limit} 张`); return
    }
    let prompts: string[]
    try { prompts = expandReferencePrompts(prompt, references.length) }
    catch (error) { message.warning((error as Error).message); return }
    const apply = () => {
      const key = files[0].file_id
      const ids = prompts.map((_, index) => index === 0 ? template.id : `${key}-reference-${idempotencyKey()}`)
      const removed = new Set(rows.map(row => row.id))
      setOverrides(previous => {
        const next = Object.fromEntries(Object.entries(previous).filter(([rowId]) => !removed.has(rowId)))
        ids.forEach((rowId, index) => { next[rowId] = { prompt: prompts[index], aspect_ratios: [...template.aspect_ratios], output_count: template.output_count } })
        return next
      })
      setRowCopies(previous => ({ ...previous, [key]: ids.slice(1) }))
      setDirty(true)
      message.success(`已按 ${references.length} 张参考图展开步骤，预计生成 ${amount} 张`)
    }
    apply()
  }
  const uploadProps = (reference: boolean): UploadProps => ({
    multiple: true, fileList: [], showUploadList: false, accept: 'image/png,image/jpeg,image/webp', disabled: readOnly || uploading || submitting,
    beforeUpload: async (file, batch) => {
      if (readOnly || file !== batch[batch.length - 1] || uploadingRef.current) return false
      const existing = reference ? references : files
      const uploadLimit = isAdmin ? Number.MAX_SAFE_INTEGER : limit
      if (existing.length + batch.length > uploadLimit) { message.warning(`${reference ? '参考图' : '待处理图'}最多上传 ${uploadLimit} 张`); return false }
      uploadingRef.current = true; setUploading(true)
      try {
        if (!user) {
          if (batch.some(item => !['image/png', 'image/jpeg', 'image/webp'].includes(item.type) || item.size > 50 * 1024 * 1024)) throw new Error('请选择 50MB 以内的 PNG、JPG 或 WebP 图片')
          const chosen = batch.map(item => {
            const fileId = `guest-${idempotencyKey()}`; const url = URL.createObjectURL(item)
            localFiles.current.set(fileId, item); localUrls.current.push(url)
            return { ...uploaded(fileId, item.name), url, size: item.size, content_type: item.type }
          })
          const next = [...existing, ...chosen].sort((a, b) => a.filename.localeCompare(b.filename, 'zh-CN', { numeric: true }))
          if (reference) updateReferences(next); else { setFiles(next); setDirty(true) }
          return false
        }
        const result = await uploadFiles([...batch])
        const next = [...existing, ...result.files].sort((a, b) => a.filename.localeCompare(b.filename, 'zh-CN', { numeric: true }))
        if (reference) updateReferences(next); else { setFiles(next); setDirty(true) }
      } catch (reason) { message.error(promptError(reason)) }
      finally { uploadingRef.current = false; setUploading(false) }
      return false
    },
  })
  const generate = async () => {
    if (readOnly) return
    if (!valid) { message.warning('请检查每行提示词、比例和数量，并处理已移除的参考图引用'); return }
    setSubmitting(true)
    try {
      if (!user) {
        const serialize = (items: UploadedFile[]): DraftFile[] => items.map(item => {
          const blob = localFiles.current.get(item.file_id)
          if (!blob) throw new Error('本地图片已失效，请重新选择后登录')
          return { id: item.file_id, name: item.filename, blob }
        })
        const draft: GuestDraft = { files: serialize(files), references: serialize(references), prompt, ratios, count, overrides, rowIds, rowCopies, generationMode }
        await saveGuestDraft(draft)
        message.info('草稿已保存，请登录后继续创作')
        navigate('/login?next=%2Fworkspace')
        return
      }
      const payload = { generation_mode: generationMode, mode: files.length ? references.length ? 'reference' : 'shared' : 'free',
        source_ids: files.map(file => file.file_id), reference_file_ids: references.map(file => file.file_id),
        prompt, aspect_ratios: ratios.length ? ratios : ['original'], output_count: count ?? 1,
        rows: rows.map(({ id: rowId, source_id, prompt: text, aspect_ratios, output_count, overrides: own }) => ({ id: rowId, source_id, prompt: text, aspect_ratios, output_count, overridden_fields: Object.keys(own).filter(field => own[field as keyof Overrides] !== undefined) })), quality: 'high' }
      const preview = (await api.post('/generate/preview', payload)).data
      if (!isAdmin && preview.required_credits > preview.available) { message.error('可用积分不足'); return }
      const body = JSON.stringify(payload)
      if (submission.current?.body !== body) submission.current = { body, key: idempotencyKey() }
      const result = await generateMultiImage(payload, submission.current!.key)
      submission.current = null; navigate(`/tasks/${result.task_id}`); message.success('任务已提交')
    } catch (reason) { message.error(promptError(reason)) } finally { setSubmitting(false) }
  }
  const action = async (fn: () => Promise<unknown>) => { try { await fn(); refresh() } catch (reason) { message.error(promptError(reason)) } }
  const retryFailed = () => {
    if (readOnly) return
    if (!task) return
    const amount = task.jobs.filter(job => ['failed', 'cancelled'].includes(job.status)).length
    Modal.confirm({ title: '付费重试所有失败步骤', content: `重新提交 ${amount} 张失败或取消的图片。${isAdmin ? '' : `预计消耗 ${amount * retryCost} 积分。`}本次付费重试不受自动失败重试上限限制。`,
      okText: '确认重试', cancelText: '取消', onOk: async () => {
        try { await retryTask(task.id); refresh() } catch (reason) { message.error(promptError(reason)); throw reason }
      } })
  }
  const rerunRow = (row: Row) => {
    if (readOnly) return
    if (referenceError(row.prompt, references.length) || !row.prompt.trim() || row.prompt.includes('（已移除的参考图）') || !row.aspect_ratios.length || !Number.isInteger(row.output_count) || row.output_count < 1) {
      message.warning('请检查此步骤的提示词、比例和数量'); return
    }
    const amount = row.aspect_ratios.length * row.output_count
    if (!isAdmin && amount > limit) { message.warning(`此步骤预计生成 ${amount} 张，超过套餐上限 ${limit} 张`); return }
    const key = idempotencyKey()
    Modal.confirm({ title: '重试整个步骤', content: `按此行当前提示词、${row.aspect_ratios.length} 种比例和每种 ${row.output_count} 张，重新生成共 ${amount} 张图片。使用本任务原参考图，提交成功后替换此步骤的全部原结果，展示与 ZIP 下载只包含新结果。${isAdmin ? '' : `预计消耗 ${amount * retryCost} 积分。`}`,
      okText: '重试此步骤', cancelText: '取消', onOk: async () => {
        try {
          await api.post(`/task/${task!.id}/rows/rerun`, { id: row.id, source_id: row.source_id, prompt: row.prompt, aspect_ratios: row.aspect_ratios, output_count: row.output_count }, { headers: { 'Idempotency-Key': key } })
          refresh(); message.success(`已提交此步骤，共 ${amount} 张图片`)
        } catch (reason) { message.error(promptError(reason)); throw reason }
      } })
  }
  const reset = (row: Row, field: keyof Overrides) => row.overrides[field] !== undefined && <div className="creation-override-actions"><span>已单独设置</span><Button size="small" type="link" onClick={() => edit(row, field, undefined)}>恢复全局</Button></div>
  if (!id && (authLoading || restoring)) return <Layout className="app-shell"><AppHeader /><Layout.Content className="workspace-content"><BrandLoading compact label="青柚正在准备工作台与创作草稿…" /></Layout.Content></Layout>
  if (id && (!task || hydrated.current !== id)) return <Layout className="app-shell"><AppHeader /><Layout.Content className="workspace-content">
    <Card className="panel-card task-loading-panel">
      {error ? <Alert type="error" message={error} action={<Button onClick={refresh}>重新加载</Button>} /> : <>
        <BrandLoading compact label="青柚正在载入创作步骤…" />
        <Typography.Paragraph type="secondary">正在读取提示词与步骤设置，图片将单独加载。</Typography.Paragraph>
        <Skeleton active paragraph={{ rows: 5 }} />
      </>}
      <Link to="/tasks">返回任务历史</Link>
    </Card>
  </Layout.Content></Layout>
  return <Layout className="app-shell"><AppHeader /><ConfigProvider componentDisabled={readOnly}><Layout.Content className={`workspace-content creation-workspace${readOnly ? ' creation-readonly' : ''}`}>
    <aside className="creation-sidebar"><WorkspaceUpload title="参考图（可选）" files={references} limit={isAdmin ? Number.MAX_SAFE_INTEGER : limit} uploadProps={uploadProps(true)} onRemove={source => updateReferences(references.filter(file => file.file_id !== source))} numbered /></aside>
    <section className="creation-main">
      {draftFailure && <Alert type="error" message={draftFailure} action={<Button onClick={() => setRestoreVersion(v => v + 1)}>重试恢复草稿</Button>} />}
      <div className="creation-top">
        <WorkspaceUpload title="待处理图片（可选）" files={files} limit={isAdmin ? Number.MAX_SAFE_INTEGER : limit} uploadProps={uploadProps(false)} onRemove={source => { setFiles(previous => previous.filter(file => file.file_id !== source)); setDirty(true) }} compact />
        <Card title="全局设置" className="panel-card"><div className="creation-settings-columns">
          <div className="creation-prompt-settings"><PromptTemplatePicker disabled={readOnly} value={prompt} onChange={value => { setPrompt(value); setDirty(true) }} /><ReferencePromptInput disabled={readOnly} value={prompt} onChange={value => { setPrompt(value); setDirty(true) }} references={references} />{!readOnly && files.length === 1 && references.length > 1 && <Alert type="info" showIcon message="试试在提示词中输入「参考图X」，用「一键参考」自动为每张参考图创建步骤，省去逐张填写。" />}{!id && files.length === 1 && references.length > 0 && prompt.includes('参考图X') && <Button disabled={uploading || submitting} onClick={expandReferences}>一键参考</Button>}</div>
          <div className="creation-generation-settings"><div><Typography.Text>生成模式</Typography.Text><Radio.Group disabled={readOnly} value={generationMode} onChange={e => { setGenerationMode(e.target.value); setDirty(true) }} style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 8 }}><Radio.Button value="standard">常规{user && !isAdmin ? ` · ${baseCost} 积分/张` : ''}</Radio.Button><Radio.Button value="economy">省积分{user && !isAdmin ? ` · ${baseCost / 2} 积分/张` : ''}</Radio.Button></Radio.Group><Typography.Text type="secondary">省积分模式积分减半，速度较慢。</Typography.Text></div><Checkbox.Group options={ratioOptions} value={ratios} onChange={values => { setRatios(values.map(String)); setDirty(true) }} /><Space><Typography.Text>每种比例创作数量</Typography.Text><InputNumber aria-label="全局创作数量" min={1} precision={0} value={count} onChange={value => { setCount(value); setDirty(true) }} /></Space><Typography.Text type="secondary">全局设置只更新未单独设置的字段。{!!user && !isAdmin && `所有步骤的比例数 × 创作数量合计最多 ${limit} 张。`}</Typography.Text>{!!user && !isAdmin && total > limit && <Alert type="warning" message={`预计生成 ${total} 张，超过套餐最大处理张数 ${limit} 张，请调整列表中的比例、数量或步骤行数。`} />}<Space wrap><Button type="primary" loading={submitting} disabled={readOnly || !valid || uploading || active || (!!id && !task) || (!!user && !isAdmin && (available === null || available < total * cost))} onClick={() => void generate()}>{!user ? '登录并生成' : id ? '再次创作（新任务）' : '提交创作任务'}</Button><Typography.Text>预计 {total} 张{!!user && !isAdmin && ` · ${total * cost} 积分`}</Typography.Text>{!readOnly && user && <Link to="/tasks">任务历史</Link>}{id && <Link to={readOnly ? "/workspace?fresh=1" : "/workspace"}>新建创作</Link>}</Space></div>
        </div></Card>
      </div>
      <Card title="处理步骤列表" className="panel-card creation-comparison" extra={<Typography.Text type="secondary">{rows.length} 个创作步骤</Typography.Text>}>
        {error && <Alert type="error" message={error} action={<Button onClick={refresh}>重新加载</Button>} />}
        {id && !task && !error && <Typography.Text>正在加载任务…</Typography.Text>}
        {task && !readOnly && <><Space wrap><Tag>{task.status}</Tag><Typography.Text>成功 {task.completed_jobs}/{task.total_jobs} · 失败 {task.failed_jobs} · 取消 {task.cancelled_jobs}</Typography.Text><Typography.Text>执行中 {task.jobs.filter(job => job.status === 'processing').length} · 排队 {task.jobs.filter(job => job.status === 'pending').length}</Typography.Text><Typography.Text>自动重试 {task.auto_retry_count ?? 0}/{task.auto_retry_limit === 0 ? '不限' : task.auto_retry_limit ?? 3} · 并发上限 {task.max_concurrency}</Typography.Text><Typography.Text>已扣 {task.credit_summary?.settled ?? 0} 积分</Typography.Text></Space>
          <Progress percent={Math.round(task.progress * 100)} status={task.failed_jobs ? 'exception' : active ? 'active' : 'normal'} />
          <Space wrap><Button disabled={readOnly || !active} danger onClick={() => void action(() => cancelTask(task.id))}>取消任务</Button><Button disabled={readOnly || active || !task.failed_jobs} onClick={retryFailed}>重试所有失败步骤</Button><Button href={`/api/task/${task.id}/download`} disabled={readOnly || !task.completed_jobs}>下载结果 ZIP</Button></Space>
          {!isAdmin && <FrozenCreditsNotice amount={task.credit_summary?.frozen ?? 0} abnormal={!active} taskId={task.id} />}
          {dirty && <Alert type="info" message="修改用于下一次创作；下方已有结果仍属于本次提交的设置。" />}
          {!task.workspace && <Alert type="info" message="此历史任务未保存完整工作台配置。可恢复的内容已载入；缺失的比例或数量使用默认值，请在再次创作前核对。" />}
        </>}
        <Table<Row> className="creation-table" rowKey="id" dataSource={id && !task ? [] : rows} pagination={false} scroll={{ x: 1100 }} columns={[
          { title: '比例', width: 125, render: (_, row) => <><Checkbox.Group className="creation-ratio-options" aria-label={`比例 ${row.file?.filename ?? '自由创作'}`} options={ratioOptions} value={row.aspect_ratios} onChange={value => edit(row, 'aspect_ratios', value.map(String))} />{reset(row, 'aspect_ratios')}</> },
          { title: task ? '提示词（下次创作）' : '提示词', width: 300, render: (_, row) => <><ReferencePromptInput disabled={readOnly} value={row.prompt} onChange={value => edit(row, 'prompt', value)} references={references} />{reset(row, 'prompt')}</> },
          { title: '待处理图', width: 220, render: (_, row, index) => <><div className="creation-step-number">步骤 {String(index + 1).padStart(2, '0')}</div><div className="creation-source"><div className="creation-result-heading creation-filename" title={row.file?.filename}>{row.file?.filename ?? '自由创作'}</div>{row.file ? <PreviewImage width={140} src={row.file.url} alt={row.file.filename} /> : <div className="creation-source-empty"><PictureOutlined /><span>自由创作</span></div>}<div className="creation-result-body"><div className="creation-source-count"><label htmlFor={`creation-count-${row.id}`}>每种比例创作数量</label><InputNumber size='small' id={`creation-count-${row.id}`} aria-label={`数量 ${row.file?.filename ?? '自由创作'}`} min={1} precision={0} value={row.output_count || null} onChange={value => edit(row, 'output_count', value ?? 0)} />{reset(row, 'output_count')}</div></div></div></> },
          { title: '本次任务结果', render: (_, row) => <><Space className="creation-row-toolbar" wrap><Typography.Text type="secondary">{row.jobs.length ? `${row.jobs.filter(job => job.status === 'done').length}/${row.jobs.length} 已完成` : '尚未提交'}</Typography.Text><Button size="small" icon={<ReloadOutlined />} disabled={readOnly || active || uploading || !row.jobs.length} onClick={() => rerunRow(row)}>重试此步骤</Button><Button disabled={readOnly} size="small" onClick={() => copyRow(row)}>复制本行</Button>{(rowCopies[row.source_id || 'free'] ?? []).includes(row.id) && <Button size="small" type="text" icon={<DeleteOutlined />} danger onClick={() => { setRowCopies(previous => ({ ...previous, [row.source_id || 'free']: previous[row.source_id || 'free'].filter(copy => copy !== row.id) })); setDirty(true) }}>删除本行</Button>}</Space><div className="creation-results">{row.jobs.map((job, index) => <div className="creation-result" key={job.id}>
            <div className="creation-result-heading">{job.aspect_ratio === 'original' ? '原比例' : job.aspect_ratio ?? job.target_id ?? '历史步骤'} · {job.creation_index ?? index + 1}</div>
            {job.output_url ? job.media_type === 'video' ? <video controls preload="none" width={140} src={job.output_url} /> : <PreviewImage width={140} src={job.output_url} /> : <div className="creation-result-placeholder"><PictureOutlined /><span>{jobLabels[job.status] ?? job.status}</span></div>}
            <div className="creation-result-body">
              <Tag color={job.status === 'done' ? 'success' : job.status === 'failed' ? 'error' : job.status === 'processing' ? 'processing' : 'default'}>{jobLabels[job.status] ?? job.status}</Tag>            
              {job.output_url && <Button disabled={readOnly} size="small" type="text" icon={<DownloadOutlined />} href={job.output_url} download={job.output_filename ?? undefined}>下载</Button>}
              {job.duration_seconds != null && <div style={{marginTop: '16px'}}>{job.duration_seconds.toFixed(1)} 秒 · 重试 {job.retry_count}</div>}{isAdmin && job.channel_name && <div>{job.channel_name}</div>}
            </div></div>)}</div></> 
          },
        ]} />
      </Card>
    </section>
  </Layout.Content></ConfigProvider></Layout>
}
