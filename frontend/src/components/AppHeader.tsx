import { useEffect, useState } from 'react'
import { Badge, Button, Drawer, Layout, Popover, Space, Tag, Typography } from 'antd'
import { DownOutlined, MenuOutlined, UserOutlined } from '@ant-design/icons'
import { Brand } from './Brand'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { useAuth } from './AuthProvider'
import type { CreditLot } from './CreditBreakdown'

const management = [
  { key: '/admin/cases', label: '优秀案例管理' },
  { key: '/admin', label: '经营总览' }, { key: '/admin/users', label: '用户管理' },
  { key: '/admin/packages', label: '套餐设置' }, { key: '/channels', label: '渠道管理' },
  { key: '/admin/attempts', label: '调用明细' }, { key: '/admin/audit', label: '操作审计' },
]
type Account = { available: number; frozen: number; abnormal_frozen: number; active: boolean; expires_at: string | null; concurrency: number; lots: CreditLot[]; plan_name: string; max_processing_count: number; cost_per_image: number; daily_limit: number }

export function AppHeader() {
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const location = useLocation()
  const navigate = useNavigate()
  const [account, setAccount] = useState<Account>()
  const [unavailable, setUnavailable] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [channelAlerts, setChannelAlerts] = useState<{ id: string; name: string; error: string }[]>([])
  useEffect(() => {
    if (!isAdmin) return
    let disposed = false
    const refresh = () => api.get('/channels/alerts').then(response => {
      if (!disposed) setChannelAlerts(response.data.items)
    }).catch(() => {})
    void refresh()
    const timer = window.setInterval(() => void refresh(), 10000)
    window.addEventListener('focus', refresh)
    return () => { disposed = true; window.clearInterval(timer); window.removeEventListener('focus', refresh) }
  }, [isAdmin, location.pathname])
  useEffect(() => {
    if (!user || isAdmin) return
    let disposed = false
    const refresh = () => Promise.all([api.get('/account/credits'), api.get('/account/membership')]).then(([c, m]) => {
      if (!disposed) { setAccount({ ...c.data, ...m.data }); setUnavailable(false) }
    }).catch(() => { if (!disposed) setUnavailable(true) })
    void refresh()
    const timer = window.setInterval(() => void refresh(), 10000)
    window.addEventListener('focus', refresh)
    return () => { disposed = true; window.clearInterval(timer); window.removeEventListener('focus', refresh) }
  }, [user?.id, isAdmin, location.pathname])
  const items = !user ? [
    { key: '/', label: '首页' }, { key: '/workspace', label: '工作台' }, { key: '/cases', label: '优秀案例' },
  ] : isAdmin ? [
    { key: '/', label: '首页' }, { key: '/workspace', label: '工作台' },
    { key: '/tasks', label: '任务记录' }, { key: '/prompts', label: '提示词管理' },
  ] : [
    { key: '/', label: '首页' }, { key: '/workspace', label: '工作台' }, { key: '/tasks', label: '任务历史' },
    { key: '/account/recharge', label: '充值中心' }, { key: '/prompts', label: '提示词管理' },
  ]
  if (user) items.splice(2, 0, { key: '/cases', label: '优秀案例' })
  const selected = (key: string) => key === '/' ? location.pathname === '/' : location.pathname === key || location.pathname.startsWith(key + '/')
  const currentManagement = management.find(item => item.key === location.pathname)
  const generalAvailable = account?.lots.filter(lot => !lot.expires_at).reduce((sum, lot) => sum + lot.available, 0)
  const giftedAvailable = account?.lots.filter(lot => lot.source === 'membership').reduce((sum, lot) => sum + lot.available, 0)
  const details = <div className="account-popover">
    <Space><UserOutlined /><Typography.Text strong>{user?.username}</Typography.Text><Tag color={isAdmin ? 'purple' : account?.active ? 'blue' : 'default'}>{isAdmin ? '超级管理员' : account?.plan_name ?? '加载中'}</Tag></Space>
    {isAdmin && channelAlerts.length > 0 && <div style={{ marginTop: 12 }}>{channelAlerts.map(alert => <Typography.Paragraph key={alert.id} type="danger">{alert.error}</Typography.Paragraph>)}<Button danger onClick={() => navigate('/channels')}>查看异常渠道</Button></div>}
    {isAdmin ? <><p>生图不限积分使用，无需购买套餐。</p><Typography.Text type="secondary">管理用户、充值、渠道和平台数据。</Typography.Text></> : <>
      {unavailable && <p>账户信息暂时无法更新，请稍后重试。</p>}
      <p>可用积分：{account?.available ?? '—'}</p>
      <Space direction="vertical" size={8}>
        <Space size={8}><Tag color="success" style={{ margin: 0 }}>永不过期</Tag><Typography.Text>通用可用积分</Typography.Text><Typography.Text strong>{generalAvailable ?? '—'}</Typography.Text></Space>
        <Space size={8}><Tag color="warning" style={{ margin: 0 }}>会员到期作废</Tag><Typography.Text>会员赠送可用积分</Typography.Text><Typography.Text strong>{giftedAvailable ?? '—'}</Typography.Text></Space>
      </Space>
      {!!account?.abnormal_frozen && <><p>任务已结束，仍有 {account.abnormal_frozen} 积分冻结，请联系客服核查。</p><Button type="link" onClick={() => navigate('/tasks')}>查看任务进度</Button></>}
      <p>会员到期：{account?.expires_at ? new Date(account.expires_at).toLocaleString() : '未开通'}</p>
      <p>最大处理数：{account?.max_processing_count ?? '—'}</p>
      <p>每张消耗：{account?.cost_per_image ?? '—'} 积分</p>
      <p>日消耗积分上限：{account?.daily_limit === 0 ? '不限' : account?.daily_limit ?? '—'}</p>
      <p>单账号并发上限：{account?.concurrency === 0 ? '不限' : `${account?.concurrency ?? '—'} 张`}</p>
      <Button type="link" onClick={() => navigate('/account/recharge')}>充值中心</Button>
    </>}
    <div className="account-popover-footer"><Button block onClick={async () => { await api.post('/auth/logout'); window.location.assign('/login') }}>退出登录</Button></div>
  </div>
  const sidebar = <><NavLink to="/admin" className="brand-mark sidebar-brand" onClick={() => setSidebarOpen(false)}><Brand subtitle="管理后台" /></NavLink><nav aria-label="管理导航" className="admin-sidebar-nav">{management.map(item => <NavLink key={item.key} to={item.key} onClick={() => setSidebarOpen(false)} className={`admin-sidebar-link${currentManagement?.key === item.key ? ' admin-sidebar-link-active' : ''}`} aria-current={currentManagement?.key === item.key ? 'page' : undefined}>{item.label}</NavLink>)}</nav></>
  return <>{isAdmin && <><aside className="admin-sidebar">{sidebar}</aside><Drawer placement="left" width={236} title="管理菜单" open={sidebarOpen} onClose={() => setSidebarOpen(false)}>{sidebar}</Drawer></>}<Layout.Header className={`app-header${isAdmin ? ' admin-header' : ''}`}>
    {isAdmin && <Button className="admin-sidebar-toggle" type="text" icon={<MenuOutlined />} aria-label="打开管理菜单" onClick={() => setSidebarOpen(true)} />}
    {!isAdmin && <NavLink to="/" className="brand-mark" aria-label="青柚 AI 生图首页"><Brand responsive /></NavLink>}
    <nav className="app-nav" aria-label="页面导航">
      {items.map(item => <NavLink key={item.key} to={item.key} className={`app-nav-link${selected(item.key) ? ' app-nav-link-active' : ''}`} aria-current={selected(item.key) ? 'page' : undefined}>{item.label}</NavLink>)}
    </nav>
    <div className="header-account">
      {!user ? <Space><NavLink to="/login"><Button type="text">登录</Button></NavLink><NavLink to="/register"><Button type="primary">注册</Button></NavLink></Space> : <>
      {isAdmin ? <span className="header-credit">不限使用</span> : <Button type="text" className="header-credit" onClick={() => navigate('/account/credits')}>{unavailable ? '积分待更新' : `积分 ${account?.available ?? '—'}`}</Button>}
      {isAdmin && channelAlerts.length > 0 && <Button type="text" danger onClick={() => navigate('/channels')}>渠道异常 ({channelAlerts.length})</Button>}
      <Popover content={details} trigger={['hover', 'click']} placement="bottomRight"><Badge dot={isAdmin && channelAlerts.length > 0}><Button type="text" className="header-username" icon={<UserOutlined />} aria-label={`${user?.username}的账户信息`}>{user?.username}<DownOutlined /></Button></Badge></Popover>
      </>}
    </div>
  </Layout.Header></>
}
