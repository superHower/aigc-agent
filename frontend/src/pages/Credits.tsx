import { useEffect, useRef, useState } from 'react'
import { ArrowLeftOutlined, ArrowRightOutlined } from '@ant-design/icons'
import { Alert, Button, Card, Collapse, Empty, Space, Statistic, Table, Tag, Typography } from 'antd'
import { api, promptError } from '../api/client'
import { AppHeader } from '../components/AppHeader'
import { BrandIcon } from '../components/Brand'
import { FrozenCreditsNotice } from '../components/FrozenCreditsNotice'
import { CreditBreakdown } from '../components/CreditBreakdown'
import { NewcomerOffer, type NewcomerPromotion } from '../components/NewcomerOffer'
import { OpcpayRecharge } from '../components/OpcpayRecharge'

type Entry = { id: string; event: string; available_delta: number; frozen_delta: number; created_at: string }
type Lot = { id: string; source: string; available: number; frozen: number; expires_at: string | null }
export type Plan = { id: string; name: string; cost: number; economy_cost: number; price_cents: number; credits: number; duration_days: number; newcomer_only: boolean; max_processing_count: number; image_limit: number; total_limit: number; risk_limit: number }
export const issuance = (id: string) => ({ ordinary: '无', weekly: '立即到账，会员期内有效', monthly: '立即到账，会员期内有效', quarterly: '立即到账，会员期内有效' }[id] ?? '')
const labels: Record<string, string> = { grant: '发放', freeze: '冻结', settle: '成功扣费', release: '释放', expire: '到期', adjust: '管理员调整' }
const sources: Record<string, string> = { membership: '会员赠送积分', paid: '通用积分包', adjustment: '客服充值通用积分', trial: '注册 / 体验赠送积分' }
export function Credits() {
  const planRail = useRef<HTMLDivElement>(null)
  const [balance, setBalance] = useState<{ available: number; frozen: number; abnormal_frozen: number; lots: Lot[] } | null>(null)
  const [entries, setEntries] = useState<Entry[]>([])
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState('')
  const [creditVersion, setCreditVersion] = useState(0)
  useEffect(() => {
    const reload = () => setCreditVersion(value => value + 1)
    window.addEventListener('credits-updated', reload)
    return () => window.removeEventListener('credits-updated', reload)
  }, [])
  const [recharge, setRecharge] = useState<{ plans: Plan[]; current_plan: Plan; expires_at: string | null; customer_service_url: string | null; newcomer_offer: NewcomerPromotion; newcomer_offers: NewcomerPromotion[] }>()
  useEffect(() => {
    Promise.all([api.get('/account/credits'), api.get('/account/credit-entries', { params: { offset, limit: 50 } }), api.get('/recharge')]).then(([account, ledger, center]) => {
      setBalance(account.data); setEntries(ledger.data.items); setRecharge(center.data); setError('')
    }).catch(reason => setError(promptError(reason)))
  }, [offset, creditVersion])
  const plans = [...(recharge?.plans ?? [])].sort((a, b) => Number(b.id === 'ordinary') - Number(a.id === 'ordinary') || b.cost - a.cost)
  const paidCosts = [...new Set(plans.filter(plan => plan.id !== 'ordinary').map(plan => plan.cost))].sort((a, b) => b - a)
  const tier = (plan: Plan) => plan.id === 'ordinary' ? 'white' : ['blue', 'green', 'yellow', 'red', 'black'][Math.min(paidCosts.indexOf(plan.cost), 4)]
  return <div className="app-shell"><AppHeader /><main className="workspace-content recharge-page"><Space direction="vertical" className="page-stack" size="large">
    {/* <div className="recharge-page-heading"><div><span className="recharge-eyebrow">创作能量站</span><h1>让灵感，持续发生。</h1><p>选择适合你的套餐，让每一份积分创造更多可能。</p></div><span className="recharge-heading-mark" aria-hidden="true">✦</span></div> */}
    {error && <Alert type="error" message={error} />}
    <FrozenCreditsNotice amount={balance?.abnormal_frozen ?? 0} abnormal />
    {recharge?.newcomer_offers.map(offer => <NewcomerOffer key={offer.plan.id} offer={offer} serviceUrl={recharge?.customer_service_url} />)}
    <Card className="recharge-overview" title={<span className="branded-card-title"><BrandIcon />充值中心</span>} loading={!balance}>
      <div className="recharge-layout">
        <div className="recharge-summary">
          <Space className="recharge-metrics" size="large" align="start" wrap>
            <Statistic title="总积分" value={balance?.available ?? 0} />
            <CreditBreakdown lots={balance?.lots} loading={!balance} compact />
            <Statistic title="当前套餐" value={recharge?.current_plan.name ?? '—'} />
            <Statistic title="gpt-image-2.6消耗积分 / 张" value={recharge?.current_plan.cost ?? 25} />
            <Statistic title="gpt-image-2消耗积分 / 张" value={recharge?.current_plan.economy_cost ?? 12.5} />
            <Statistic className="recharge-membership-expiry" title="会员到期" value={recharge?.expires_at ? new Date(recharge.expires_at).toLocaleString() : '未开通'} />
          </Space>
          <OpcpayRecharge />
        </div>
        <div className="recharge-service"><Typography.Title level={4}>联系客服微信</Typography.Title><Typography.Paragraph type="secondary">付款或使用遇到问题，扫码联系客服。</Typography.Paragraph>{recharge?.customer_service_url ? <img src={recharge.customer_service_url} alt="客服微信二维码" /> : <Alert type="info" message="客服微信图片暂未配置，请联系管理员。" />}</div>
      </div>
    </Card>
    <Card className="recharge-plans" title={<div className="recharge-section-title">套餐介绍</div>} extra={<Space><Button aria-label="向左浏览套餐" icon={<ArrowLeftOutlined />} onClick={() => planRail.current?.scrollBy({ left: -350, behavior: 'smooth' })} /><Button aria-label="向右浏览套餐" icon={<ArrowRightOutlined />} onClick={() => planRail.current?.scrollBy({ left: 350, behavior: 'smooth' })} /></Space>} loading={!recharge && !error}>
      <div className="plan-grid" ref={planRail} tabIndex={0} role="region" aria-label="套餐列表，可横向滚动">
        {plans.map(plan => <article key={plan.id} className={`plan-card plan-tier-${tier(plan)}${plan.id === recharge?.current_plan.id ? ' plan-card-current' : ''}`}>
          <div className="plan-tier-label">{plan.id === 'ordinary' ? '免费体验' : `会员方案 · ${String(paidCosts.indexOf(plan.cost) + 1).padStart(2, '0')}`}</div>
          <div className="plan-card-heading">
            <Typography.Title level={3}>{plan.name}</Typography.Title>
            {plan.id === recharge?.current_plan.id && <Tag>当前套餐</Tag>}
          </div>
          <div className="plan-price-row"><Statistic className="plan-price" title="会员费" prefix="¥" value={plan.price_cents / 100} precision={2} /><span>{plan.duration_days ? `/ ${plan.duration_days} 天` : '免费使用'}</span></div>
          <dl className="plan-details">
            <div><dt>最大处理数</dt><dd>{plan.max_processing_count} <span>张 / 次</span></dd></div>
            <div><dt>gpt-image-2.6消耗</dt><dd>{plan.cost.toLocaleString()} <span>积分 / 张</span></dd></div>
            <div><dt>gpt-image-2消耗</dt><dd>{plan.economy_cost.toLocaleString()} <span>积分 / 张</span></dd></div>
            <div><dt>赠送积分</dt><dd>{plan.credits.toLocaleString()} <span>积分</span></dd></div>
            <div className="plan-output"><dt>预计可做</dt><dd>{`${Math.floor(plan.credits / Math.max(plan.cost, plan.economy_cost)).toLocaleString()}～${Math.floor(plan.credits / Math.min(plan.cost, plan.economy_cost)).toLocaleString()}`} <span>张图</span></dd></div>
            {/* <div><dt>套餐内不额外充值</dt><dd>{Math.floor(plan.credits / plan.cost) > 0 ? `约 ¥${(plan.price_cents / 100 / Math.floor(plan.credits / plan.cost)).toFixed(4)}` : '—'} <span>/ 张</span></dd></div> */}
          </dl>
          {plan.id !== 'ordinary' && <Button type="primary" block onClick={() => window.dispatchEvent(new CustomEvent('purchase-membership', { detail: { planId: plan.id, newcomer: false } }))}>立即购买</Button>}
        </article>)}
      </div>
      {recharge && !recharge.plans.length && <Empty description="暂无套餐" />}
      <Typography.Paragraph type="secondary">预计张数按两种模型的积分单价计算。</Typography.Paragraph>
      <Typography.Paragraph className="plan-refund-note" type="secondary">退款按未使用会员积分比例计算；已使用积分不退，赠送积分不折现，到期作废。通用积分包按未使用积分 ÷ 100 折算退款，请联系客服处理。</Typography.Paragraph>
    </Card>
    <Collapse ghost items={[{ key: 'details', label: '积分来源与明细', children: <Space direction="vertical" className="page-stack" size="middle"><Card title="积分来源"><Table rowKey="id" dataSource={balance?.lots} pagination={false} columns={[{ title: '来源', dataIndex: 'source', render: (v: string) => sources[v] ?? v }, { title: '可用', dataIndex: 'available' }, ...(balance?.abnormal_frozen ? [{ title: '冻结', dataIndex: 'frozen' }] : []), { title: '到期时间', dataIndex: 'expires_at', render: (v: string | null) => v ? new Date(v).toLocaleString() : '永久有效' }]} /></Card>
    <Card title="积分明细"><Table rowKey="id" dataSource={balance?.abnormal_frozen ? entries : entries.filter(entry => !['freeze', 'release'].includes(entry.event))} pagination={false} columns={[{ title: '事件', dataIndex: 'event', render: (v: string) => labels[v] ?? v }, { title: '可用变动', render: (_: unknown, entry: Entry) => entry.event === 'settle' ? entry.frozen_delta : entry.available_delta }, ...(balance?.abnormal_frozen ? [{ title: '冻结变动', dataIndex: 'frozen_delta' }] : []), { title: '时间', dataIndex: 'created_at', render: (v: string) => new Date(v).toLocaleString() }]} /><Space><Button disabled={!offset} onClick={() => setOffset(offset - 50)}>上一页</Button><Button disabled={entries.length < 50} onClick={() => setOffset(offset + 50)}>下一页</Button></Space></Card>
    </Space> }]} />
  </Space></main></div>
}
