import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Modal, QRCode, Result, Spin, Typography } from 'antd'
import { api, idempotencyKey, promptError } from '../api/client'
import { useAuth } from './AuthProvider'

type Option = { sku_id: string; display_name: string; price: string; currency: string; quota_amount?: number; _plan?: { id: string; name: string } }
type Purchase = { status?: string; id: string; project: string; action_id: string; sku_id: string; option: Option; delivery?: { status: string; credits: number | null }; entry: { status: string; purchase_url?: string; expire_time?: string } | null; transaction: { status: string; checked_at: string | null } | null }
type Catalog = { configured: boolean; enabled: boolean; memberships?: { plan_id: string; option: Option | null }[]; packs?: { price_cents: number; credits: number; option: Option | null }[] }
const tiers = [600, 2000, 5000, 10000]
function safeUrl(value?: string) {
  try { return value && ['https:', 'alipays:'].includes(new URL(value).protocol) ? value : undefined } catch { return undefined }
}

function expiry(row: Purchase) {
  const value = row.entry?.expire_time
  if (!value) return NaN
  const iso = value.replace(' ', 'T')
  return Date.parse(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(iso) ? iso : `${iso}+08:00`)
}
function purchaseStatus(row: Purchase) {
  const status = row.transaction?.status ?? 'UNKNOWN'
  if (['PAID', 'REFUNDED'].includes(status)) return status
  return row.status === 'EXPIRED' || expiry(row) <= Date.now() ? 'EXPIRED' : status
}

export function OpcpayRecharge() {
  const { user } = useAuth()
  const [catalog, setCatalog] = useState<Catalog>()
  const [items, setItems] = useState<Purchase[]>([])
  const [selected, setSelected] = useState<Purchase>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const [clock, setClock] = useState(Date.now())
  useEffect(() => {
    const next = Math.min(...items.map(expiry).filter(time => time > Date.now()))
    if (!Number.isFinite(next)) return
    const timer = window.setTimeout(() => setClock(Date.now()), Math.min(next - Date.now() + 50, 2_147_483_647))
    return () => window.clearTimeout(timer)
  }, [items, clock])
  const actions = useRef<Record<string, string>>({})
  const inFlight = useRef(false)
  const polling = useRef(false)
  const lastQuery = useRef<Record<string, number>>({})
  const records = useRef<Purchase[]>([])
  const loadRecords = async () => {
    const next: Purchase[] = (await api.get('/opcpay/purchases')).data.items
    records.current = next; setItems(next)
    setSelected(current => current ? next.find(row => row.id === current.id) ?? current : next[0])
    return next
  }
  useEffect(() => {
    api.get<Catalog>('/opcpay/catalog').then(async ({ data }) => {
      setCatalog(data)
      if (data.configured) await loadRecords()
    }).catch(reason => setError(promptError(reason)))
  }, [])
  async function perform(action: () => Promise<unknown>) {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(true); setError('')
    try { await action() } catch (reason) { setError(promptError(reason)); await loadRecords().catch(() => {}) }
    finally { inFlight.current = false; setBusy(false) }
  }
  const terminal = (row: Purchase) => ['PAID', 'REFUNDED', 'EXPIRED'].includes(purchaseStatus(row))
  async function query(row: Purchase) {
    if (Date.now() - (lastQuery.current[row.id] ?? 0) < 15_000) return
    lastQuery.current[row.id] = Date.now()
    const { data } = await api.post<Purchase>(`/opcpay/purchases/${row.id}/refresh`)
    const previous = records.current.find(item => item.id === row.id)
    records.current = records.current.map(item => item.id === row.id ? data : item)
    setItems(records.current)
    setSelected(current => current?.id === row.id ? data : current)
    if (data.delivery?.status === 'DELIVERED' && previous?.delivery?.status !== 'DELIVERED') {
      window.dispatchEvent(new Event('credits-updated'))
    }
  }
  useEffect(() => {
    if (!catalog?.configured) return
    const poll = () => {
      if (document.visibilityState !== 'visible' || inFlight.current || polling.current) return
      const pending = records.current.filter(row => !terminal(row) || (row.transaction?.status === 'PAID' && row.delivery?.status !== 'DELIVERED')).slice(0, 5)
      if (!pending.length) return
      polling.current = true
      // Background checks never change the loading, disabled, or error UI.
      // Each order can retry on the next interval if its request fails.
      void (async () => {
        try {
          for (const row of pending) await query(row).catch(() => {})
        } finally { polling.current = false }
      })()
    }
    const timer = window.setInterval(poll, 15_000)
    window.addEventListener('focus', poll)
    window.addEventListener('online', poll)
    document.addEventListener('visibilitychange', poll)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', poll)
      window.removeEventListener('online', poll)
      document.removeEventListener('visibilitychange', poll)
    }
  }, [catalog?.configured])
  function purchase(option: Option, project = 'general', planId?: string) {
    setOpen(true)
    setSelected(undefined)
    void perform(() => checkout(option, project, planId))
  }
  async function checkout(option: Option, project = 'general', planId?: string) {
      const next = await loadRecords()
      const pending = next.find(row => row.sku_id === option.sku_id && row.project === project && !terminal(row))
      if (pending) { setSelected(pending); return }
      const storageKey = `opcpay-action:${user?.id}:${project}:${option.sku_id}`
      let actionId = actions.current[option.sku_id] ?? sessionStorage.getItem(storageKey)
      if (!actionId || next.some(row => row.action_id === actionId && terminal(row))) actionId = idempotencyKey()
      actions.current[option.sku_id] = actionId
      sessionStorage.setItem(storageKey, actionId)
      setSelected((await api.post('/opcpay/purchases', { sku_id: option.sku_id, action_id: actionId, project, plan_id: planId })).data)
      await loadRecords()
  }
  useEffect(() => {
    const buyPlan = (event: Event) => {
      const { planId, newcomer } = (event as CustomEvent<{ planId: string; newcomer: boolean }>).detail
      const project = newcomer ? 'general' : 'membership'
      setOpen(true); setSelected(undefined)
      void perform(async () => {
        const { data } = await api.get<Catalog>('/opcpay/catalog', { params: { project } })
        const option = data.memberships?.find(p => p.plan_id === planId)?.option
        if (!data.enabled || !option) { setError('会员支付尚未配置，请联系客服'); return }
        await checkout(option, project, planId)
      })
    }
    window.addEventListener('purchase-membership', buyPlan)
    return () => window.removeEventListener('purchase-membership', buyPlan)
  }, [user?.id])
  const refresh = (row: Purchase) => void perform(async () => {
    setSelected(row); await query(row)
  })
  if (catalog && !catalog.configured) return null
  const url = selected && !terminal(selected) ? safeUrl(selected.entry?.purchase_url) : undefined
  const status = selected ? purchaseStatus(selected) : undefined
  const delivered = selected?.delivery?.status === 'DELIVERED'
  const unfinished = items.find(row => !terminal(row) || (purchaseStatus(row) === 'PAID' && row.delivery?.status !== 'DELIVERED'))
  return <section className="recharge-packs" aria-label="通用积分充值">
    <div className="recharge-packs-heading"><h3>充值通用积分</h3><Typography.Text type="secondary">永久有效</Typography.Text></div>
    {!catalog && !error && <Spin />}
    {error && !open && <Alert type="error" message={error} />}
    <div className="recharge-pack-grid">{tiers.map(cents => {
      const option = catalog?.packs?.find(pack => pack.price_cents === cents)?.option
      return <article className="recharge-pack" key={cents}>
        <div className="recharge-pack-credits">{cents.toLocaleString()}<span>积分</span></div>
        <div className="recharge-pack-price">¥<strong>{cents / 100}</strong></div>
        <Button type="primary" block disabled={!catalog?.enabled || busy || !option} onClick={() => option && purchase(option)}>{!option ? '暂未开通' : '立即充值'}</Button>
      </article>
    })}</div>
    {unfinished && <div className="recharge-pending"><Typography.Text type="secondary">{unfinished.option.display_name} · {purchaseStatus(unfinished) === 'PAID' ? '正在到账' : '待付款'}</Typography.Text><Button type="link" onClick={() => { setSelected(unfinished); setError(''); setOpen(true) }}>{purchaseStatus(unfinished) === 'PAID' ? '查看' : '继续付款'}</Button></div>}
    {catalog && !catalog.enabled && <Alert type="warning" message="暂不可购买" />}
    <Modal open={open} centered width={420} rootClassName="recharge-payment-modal" styles={{ mask: { backgroundColor: 'rgba(0, 0, 0, 0.78)', backdropFilter: 'blur(5px)' } }} onCancel={() => setOpen(false)} footer={null} title="支付宝支付" maskClosable={false}>
      <div className="recharge-payment">
        {error && <Alert type="error" message={error} />}
        {!selected && !error && <div className="recharge-payment-loading"><Spin size="large" /><Typography.Text type="secondary">正在加载二维码…</Typography.Text></div>}
        {selected && <>
          <Typography.Text type="secondary">{selected.option.display_name}</Typography.Text>
          <div className="recharge-payment-amount"><span>¥</span>{selected.option.price}</div>
          {status === 'EXPIRED' ? <>
            <Result status="warning" title="付款已超时" subTitle="请重新购买" />
            <Button type="primary" block disabled={busy} onClick={() => purchase(selected.option, selected.project, selected.option._plan?.id)}>重新购买</Button>
            <Button type="link" loading={busy} onClick={() => refresh(selected)}>已付款？查询到账</Button>
          </> : status === 'REFUNDED' ? <Result status="info" title="已退款" /> : status === 'PAID' ? <>
            <Result status={delivered ? 'success' : selected.delivery?.status === 'FAILED' ? 'warning' : 'info'} title={delivered ? selected.option._plan ? '会员已开通' : '充值成功' : selected.delivery?.status === 'FAILED' ? '到账异常，请联系客服' : '已付款，正在到账'} subTitle={delivered ? `${selected.delivery?.credits ?? 0} 积分已到账` : undefined} />
            <Button type="primary" block loading={busy} onClick={() => delivered ? setOpen(false) : refresh(selected)}>{delivered ? '完成' : '刷新到账状态'}</Button>
          </> : <>
            {url && <><div className="recharge-payment-qr"><QRCode value={url} size={220} bordered={false} bgColor="#fff" color="#101211" /></div><Typography.Text>使用支付宝扫一扫</Typography.Text><Button type="link" href={url} target="_blank" rel="noopener noreferrer">打开支付宝</Button></>}
            {!url && <Alert type="warning" message="二维码暂不可用，请稍后重试" />}
            {Number.isFinite(expiry(selected)) && <Typography.Text className="recharge-payment-expiry" type="secondary">有效至 {new Date(expiry(selected)).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Shanghai' })}（北京时间）</Typography.Text>}
            {selected.option._plan && <Typography.Text className="recharge-payment-expiry" type="secondary">购买后替换当前会员，原赠送积分作废</Typography.Text>}
            <Button type="primary" block loading={busy} onClick={() => refresh(selected)}>我已付款</Button>
          </>}
        </>}
      </div>
    </Modal>
  </section>
}
