import { useEffect, useState } from 'react'
import { Alert, Card, Collapse, Empty, Space, Statistic, Table, Tag, Typography } from 'antd'
import { Link } from 'react-router-dom'
import { api, promptError } from '../api/client'
import { Chart } from '../components/Chart'
import { AnalyticsControls, defaultRange, duration, modeName, rangeParams, rate } from '../components/AnalyticsControls'

type Performance = { id: string; channel_id: string | null; name: string; mode: string; images: number; users: number; done: number; failed: number; consumed: number; success_rate: number | null; median: number | null; p90: number | null; attempts: number; retries: number }
type Data = { summary: Record<string, number>; previous: Record<string, number>; updated_at: string; trend: { label: string; revenue: number; cost: number; profit: number; consumed: number; granted: number; done: number; failed: number }[]; modes: Performance[]; channels: Performance[]; sales: { id: string; name: string; orders: number; users: number; revenue: number }[]; alerts: { failed: number; active: number; slow: number; frozen: number; channels: number; unavailable_modes: string[] } }
export function BusinessOverview() {
  const [range, setRange] = useState(defaultRange)
  const [revision, setRevision] = useState(0)
  const [data, setData] = useState<Data>()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true); setError('')
    api.get('/admin/overview', { params: rangeParams(range), signal: controller.signal }).then(r => setData(r.data)).catch(e => { if (!controller.signal.aborted) setError(promptError(e)) }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [range, revision])
  const s = data?.summary
  const compare = (key: string) => {
    if (!data) return '—'
    const previous = data.previous[key], current = data.summary[key]
    return !previous ? current ? '上期为 0' : '与上期持平' : `较上期 ${current >= previous ? '+' : ''}${((current - previous) / Math.abs(previous) * 100).toFixed(1)}%`
  }
  const axes = { tooltip: { trigger: 'axis' }, legend: { bottom: 0 }, grid: { left: 56, right: 24, top: 25, bottom: 55 }, xAxis: { type: 'category', data: data?.trend.map(t => t.label) }, yAxis: { type: 'value' } }
  return <div className="analytics-stack">
    <div className="analytics-heading"><div><h1>经营总览</h1><p>收入、创作与服务表现，一眼掌握。</p></div><AnalyticsControls range={range} onChange={setRange} refresh={() => setRevision(v => v + 1)} /></div>
    {error && <Alert type="error" message={error} />}
    <Typography.Text type="secondary">{range[0].format('YYYY-MM-DD')} 至 {range[1].format('YYYY-MM-DD')} · {data ? `更新于 ${new Date(data.updated_at).toLocaleTimeString()}` : '加载中'} · 用户指标排除超管，生图成本包含超管</Typography.Text>
    <div className="analytics-metrics">{[['充值与会员收入（元）', 'revenue'], ['生图成本（元）', 'cost'], ['净收入（元）', 'profit'], ['付费人数', 'paying'], ['新增用户', 'registered'], ['创作活跃用户', 'active']].map(([label, key]) => <Card key={key} loading={loading}><Statistic title={label} precision={['revenue', 'cost', 'profit'].includes(key) ? 2 : 0} value={s ? ['revenue', 'cost', 'profit'].includes(key) ? s[key] / 100 : s[key] : '—'} /><span className="analytics-comparison">{compare(key)}</span></Card>)}</div>
    <Card loading={loading}><Space wrap size="large"><Statistic title="积分充值收入（元）" value={(s?.topup_revenue ?? 0) / 100} precision={2} /><Statistic title="会员开通收入（元）" value={(s?.membership_revenue ?? 0) / 100} precision={2} /><Statistic title="gpt-image-2.6成本 · 0.05 元 / 张" value={s?.standard_cost_images ?? 0} suffix="张" /><Statistic title="gpt-image-2成本 · 0.15 元 / 张" value={s?.economy_cost_images ?? 0} suffix="张" /><Statistic title="用户成功图片" value={s?.done ?? 0} /><Statistic title="结算消耗积分" value={s?.consumed ?? 0} /></Space></Card>
    <div className="analytics-grid">
      <Card title="收入、成本与净收入趋势" loading={loading}>{data && <Chart label="每日收入、成本与净收入（元）" option={{ ...axes, yAxis: { type: 'value', name: '元' }, series: [{ type: 'bar', name: '收入', itemStyle: { color: '#b6db89', borderRadius: [5, 5, 0, 0] }, data: data.trend.map(t => t.revenue / 100) }, { type: 'line', name: '成本', itemStyle: { color: '#ed9298' }, data: data.trend.map(t => t.cost / 100) }, { type: 'line', name: '净收入', itemStyle: { color: '#80bfff' }, data: data.trend.map(t => t.profit / 100) }] }} />}</Card>
      <Card title="生成图片趋势" loading={loading}>{data && <Chart label="任务创建日期对应的成功与最终失败图片" option={{ ...axes, yAxis: { type: 'value', minInterval: 1 }, series: [{ type: 'line', name: '成功', itemStyle: { color: '#b6db89' }, data: data.trend.map(t => t.done) }, { type: 'line', name: '最终失败', itemStyle: { color: '#ed9298' }, data: data.trend.map(t => t.failed) }] }} />}</Card>
    </div>
    <Card title="生成模式表现" extra={<Tag>任务创建周期 · 当前结果</Tag>}><Table rowKey="mode" dataSource={data?.modes.filter(m => m.images || m.consumed || m.mode !== 'unknown')} loading={loading} pagination={false} scroll={{ x: 900 }} columns={[
      { title: '模式', dataIndex: 'mode', render: modeName }, { title: '使用人数', dataIndex: 'users' }, { title: '逻辑图片', dataIndex: 'images' },
      { title: '图片占比', render: (_, r) => { const total = data?.modes.reduce((sum, m) => sum + m.images, 0) ?? 0; return total ? `${(r.images / total * 100).toFixed(1)}%` : '—' } },
      { title: '成功', dataIndex: 'done' }, { title: '最终失败', dataIndex: 'failed' }, { title: '成功率', dataIndex: 'success_rate', render: rate }, { title: '结算积分', dataIndex: 'consumed' }, { title: '等待中位数', dataIndex: 'median', render: duration }, { title: '等待 P90', dataIndex: 'p90', render: duration },
    ]} /><p className="analytics-note">等待时间含排队与重试，按任务创建至成功图片最后更新时间计算。结算积分按流水发生时间，可能来自更早创建的任务。成功率不含取消与执行中图片。</p></Card>
    <div className="analytics-grid">
      <Card title="渠道表现" extra={<Link to="/admin/attempts">查看调用明细 →</Link>}><Table rowKey="id" dataSource={data?.channels} loading={loading} pagination={{ pageSize: 5 }} scroll={{ x: 800 }} columns={[
        { title: '渠道快照', dataIndex: 'name', render: (name: string, row: Performance) => row.channel_id ? <Link to={`/admin/attempts?channel_id=${encodeURIComponent(row.channel_id)}`}>{name}</Link> : name }, { title: '模式', dataIndex: 'mode', render: modeName }, { title: '执行次数', dataIndex: 'attempts' }, { title: '成功率', dataIndex: 'success_rate', render: rate }, { title: '失败', dataIndex: 'failed' }, { title: '重试', dataIndex: 'retries' }, { title: '调用中位数', dataIndex: 'median', render: duration },
      ]} /><p className="analytics-note">按执行记录开始时间统计，含重试及恢复执行；恢复原请求不代表新发出了一次上游生图。成功率为已完成执行的成功占比，尚非上游计费次数。</p></Card>
      <Card title="当前待处理" extra={<Tag>实时快照</Tag>}><div className="analytics-alerts">
        <Link to="/tasks?status=failed"><span>失败任务</span><strong>{data?.alerts.failed ?? '—'}</strong></Link>
        <Link to="/tasks"><span>排队 / 执行中 · 超 30 分钟 {data?.alerts.slow ?? '—'} 个</span><strong>{data?.alerts.active ?? '—'}</strong></Link>
        <Link to="/admin/users?category=frozen"><span>异常冻结积分</span><strong>{data?.alerts.frozen ?? '—'}</strong></Link>
        <Link to="/channels"><span>停用 / 异常渠道</span><strong>{data?.alerts.channels ?? '—'}</strong></Link>
      </div>{!!data?.alerts.unavailable_modes.length && <Alert type="warning" message={`${data.alerts.unavailable_modes.map(modeName).join('、')}模式暂无可用渠道`} />}</Card>
    </div>
    <Card title="充值与会员销售"><Table rowKey="id" dataSource={data?.sales} loading={loading} pagination={{ pageSize: 5 }} columns={[{ title: '充值 / 会员套餐', dataIndex: 'name' }, { title: '充值 / 开通次数', dataIndex: 'orders' }, { title: '付费人数', dataIndex: 'users' }, { title: '收入（元）', dataIndex: 'revenue', render: (v: number) => (v / 100).toFixed(2) }]} /></Card>
    <Alert type="info" message="净收入 = 积分充值收入 + 会员开通收入 − 生图成本。人工充值按 100 积分 = 1 元，会员按开通时套餐价格；会员赠送、注册赠送不重复计收入。成本按实际成功生图计：gpt-image-2.6： 0.05 元 / 张，gpt-image-2: 0.15 元 / 张，包含超管及精修旧版本；失败不计，重复轮询不重复计。" />
    <Collapse items={[{ key: 'credits', label: '积分流转与调用诊断', children: <div className="analytics-stack"><Space wrap size="large">{[['历史充值发放', 'paid'], ['会员赠送', 'membership'], ['体验赠送', 'trial'], ['人工充值发放', 'adjustment'], ['释放', 'released'], ['过期', 'expired'], ['人工调整', 'adjusted'], ['执行记录', 'attempts'], ['重试执行', 'retries']].map(([title, key]) => <Statistic key={key} title={title} value={s ? s[key] : '—'} />)}</Space><p className="analytics-note">积分发放与收入分别统计；释放积分不等于额外赠送。</p>{data ? <Chart label="积分发放与结算趋势" option={{ ...axes, series: [{ type: 'line', name: '发放', data: data.trend.map(t => t.granted) }, { type: 'line', name: '结算消耗', data: data.trend.map(t => t.consumed) }] }} /> : <Empty />}</div> }]} />
    <p className="analytics-note">日期按浏览器时区计算。收入按充值 / 开通时间，成本按生图成功时间，积分按流水发生时间统计；用户图片表现按任务创建时间归组，历史结果会随重试更新。环比为前一等长周期。仅统计收入，不抵扣负向积分调整或会员替换。</p>
  </div>
}
