import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Card, Empty, Image, Pagination, Space, Typography } from 'antd'
import { Link } from 'react-router-dom'
import { api, promptError } from '../api/client'
import { AppHeader } from '../components/AppHeader'
import { BrandLoading } from '../components/Brand'
import { ArrowRightOutlined, PlusOutlined } from '@ant-design/icons'

type Case = { id: string; title: string; description: string; source_url: string | null; reference_urls: string[]; result_urls: string[]; media_type?: string }

function CaseCard({ item }: { item: Case }) {
  const host = useRef<HTMLElement>(null)
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    const observer = new IntersectionObserver(entries => { if (entries.some(entry => entry.isIntersecting)) { setVisible(true); observer.disconnect() } }, { rootMargin: '240px' })
    if (host.current) observer.observe(host.current)
    return () => observer.disconnect()
  }, [])
  return <article ref={host} className="showcase-card">
    <Link className="showcase-card-link" to={`/cases/${item.id}`} aria-label={`查看案例：${item.title}`}>
      <Typography.Title level={3} className="showcase-card-title">{item.title}</Typography.Title>
      <div className="showcase-comparison">
        {item.reference_urls.length > 0 && <div className="showcase-frame showcase-references" style={{ flexGrow: Math.min(item.reference_urls.length, 3) }}><span className="showcase-image-tag">参考图</span>
          <div className="showcase-image-strip">{visible && item.reference_urls.slice(0, 3).map((url, index) => <Image key={url} preview={false} src={url + '?preview=true'} alt={`本步骤参考图 ${index + 1}`} loading="lazy" />)}</div>
        </div>}
        {item.reference_urls.length > 0 && item.source_url && <span className="showcase-transform"><PlusOutlined /></span>}
        {item.source_url && <div className="showcase-frame showcase-original"><span className="showcase-image-tag">原待处理图</span>
          {visible && <Image preview={false} src={item.source_url + '?preview=true'} alt="原待处理图" loading="lazy" />}
        </div>}
        {(item.reference_urls.length > 0 || item.source_url) && <span className="showcase-transform"><ArrowRightOutlined /></span>}
        <div className="showcase-frame showcase-result" style={{ flexGrow: Math.max(1, Math.min(item.result_urls.length, 3)) }}><span className="showcase-image-tag">结果</span>
          <div className="showcase-image-strip">{visible && item.result_urls.slice(0, 3).map((url, index) => item.media_type === 'video' ? <video key={url} muted preload="metadata" src={url} aria-label={`生成结果 ${index + 1}`} /> : <Image key={url} preview={false} src={url + '?preview=true'} alt={`生成结果 ${index + 1}`} loading="lazy" />)}</div>
          {!item.result_urls.length && <span className="showcase-empty">暂无结果</span>}
        </div>
      </div>
      <div className="showcase-card-copy"><Typography.Paragraph ellipsis={{ rows: 2 }} title={item.description}>{item.description || '点击查看完整创作过程'}</Typography.Paragraph></div>
    </Link>
  </article>
}

export function Cases({ home = false }: { home?: boolean }) {
  const [items, setItems] = useState<Case[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [version, setVersion] = useState(0)
  const size = home ? 6 : 10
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
    <section className="showcase-hero"><span className="showcase-eyebrow">青柚 · 优秀案例</span><Space wrap><Link to="/workspace"><Button type="primary" size="large">开始创作</Button></Link>{home && <Link to="/cases"><Button size="large">查看全部案例</Button></Link>}</Space></section>
    {error && <Alert type="error" message={error} action={<Button onClick={() => setVersion(v => v + 1)}>重新加载</Button>} />}
    {loading ? <BrandLoading compact label="青柚正在准备优秀案例…" /> : items.length ? <div className="showcase-grid">{items.map(item => <CaseCard key={item.id} item={item} />)}</div> : !error && <Card className="panel-card"><Empty description="优秀案例正在准备中，先试试你的创意吧" /><Link to="/workspace"><Button type="primary">打开工作台</Button></Link></Card>}
    {!home && total > size && <Pagination current={page} pageSize={size} total={total} showSizeChanger={false} onChange={value => { setPage(value); window.scrollTo({ top: 0, behavior: 'smooth' }) }} />}
  </main></div>
}
