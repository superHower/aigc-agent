import { useEffect, useState } from 'react'
import { Badge, Button, Drawer, Layout, Popover, Space, Tag, Typography } from 'antd'
import { ArrowRightOutlined, DownOutlined, LogoutOutlined, MenuOutlined, UserOutlined, WalletOutlined } from '@ant-design/icons'
import { Brand } from './Brand'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { useAuth } from './AuthProvider'
import type { CreditLot } from './CreditBreakdown'

const management = [
  { key: '/admin', label: '经营总览' }, { key: '/admin/users', label: '用户管理' },
  { key: '/admin/packages', label: '套餐设置' }, { key: '/channels', label: '渠道管理' },
  { key: '/admin/attempts', label: '调用明细' }, { key: '/admin/audit', label: '操作审计' },
]
type Account = { available: number; frozen: number; abnormal_frozen: number; active: boolean; expires_at: string | null; concurrency: number; lots: CreditLot[]; plan_name: string; max_processing_count: number; cost_per_image: number; economy_cost_per_image: number; daily_limit: number }

export function AppHeader() {
  const { user } = useAuth()
  const isAdmin = user?.role === 'admin'
  const location = useLocation()
  const navigate = useNavigate()
  const [account, setAccount] = useState<Account>()
  const [unavailable, setUnavailable] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [channelAlerts, setChannelAlerts] = useState<{ id: string; name: string; error: string }[]>([])
  useEffect(() => {
    if (!isAdmin) return
    let disposed = false
    const refresh = () => api.get('/channels/alerts').then(response => {
      if (!disposed) setChannelAlerts(response.data.items)
    }).catch(() => {})
    void refresh()
    const timer = location.pathname === '/account/recharge' ? undefined : window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh()
    }, 10000)
    window.addEventListener('focus', refresh)
    return () => { disposed = true; window.clearInterval(timer); window.removeEventListener('focus', refresh) }
  }, [isAdmin, location.pathname])
  useEffect(() => {
    if (!user || isAdmin) return
    let disposed = false
    let pending = false
    const refresh = async () => {
      if (pending || document.visibilityState !== 'visible') return
      pending = true
      try {
        const [c, m] = await Promise.all([api.get('/account/credits'), api.get('/account/membership')])
        if (!disposed) { setAccount({ ...c.data, ...m.data }); setUnavailable(false) }
      } catch { if (!disposed) setUnavailable(true) }
      finally { pending = false }
    }
    void refresh()
    const timer = location.pathname === '/account/recharge' ? undefined : window.setInterval(() => void refresh(), 10000)
    window.addEventListener('focus', refresh)
    window.addEventListener('credits-updated', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      disposed = true; window.clearInterval(timer)
      window.removeEventListener('focus', refresh)
      window.removeEventListener('credits-updated', refresh)
      document.removeEventListener('visibilitychange', refresh)
    }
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
  const openAccountPage = (path: string) => { setAccountOpen(false); navigate(path) }
  const details = <div className="account-popover">
    <div className="account-profile"><span className="account-avatar"><UserOutlined /></span><div className="account-identity"><strong title={user?.username}>{user?.username}</strong><span>{isAdmin ? '平台管理账户' : '我的创作账户'}</span></div><Tag>{isAdmin ? '超级管理员' : account?.plan_name ?? '加载中'}</Tag></div>
    {isAdmin && channelAlerts.length > 0 && <div className="account-notice">{channelAlerts.map(alert => <Typography.Paragraph key={alert.id} type="danger">{alert.error}</Typography.Paragraph>)}<Button size="small" danger onClick={() => openAccountPage('/channels')}>查看异常渠道</Button></div>}
    {isAdmin ? <div className="account-admin-summary"><span>创作权限</span><strong>不限使用 <span>∞</span></strong><p>生图不限积分，无需购买套餐。</p><Button block onClick={() => openAccountPage('/admin')}>经营总览 <ArrowRightOutlined /></Button></div> : <>
      {unavailable && <p className="account-notice" role="status">账户信息暂时无法更新，请稍后重试。</p>}
      <div className="account-balance"><span><WalletOutlined /> 可用积分</span><strong>{account?.available.toLocaleString() ?? '—'}<small>积分</small></strong><div className="account-credit-split"><div><span>通用积分</span><b>{generalAvailable?.toLocaleString() ?? '—'}</b><small>永久有效</small></div><div><span>会员赠送</span><b>{giftedAvailable?.toLocaleString() ?? '—'}</b><small>随会员到期</small></div></div></div>
      {!!account?.abnormal_frozen && <div className="account-notice">仍有 {account.abnormal_frozen} 积分异常冻结，请联系客服核查。<Button size="small" type="link" onClick={() => openAccountPage('/tasks')}>查看任务进度</Button></div>}
      <div className="account-membership-expiry"><span>会员到期</span><time>{account?.expires_at ? new Date(account.expires_at).toLocaleString() : '未开通'}</time></div>
      <dl className="account-limits">
        <div><dt>最大处理数</dt><dd>{account?.max_processing_count ?? '—'} 张 / 次</dd></div>
        <div><dt>每日积分上限</dt><dd>{account?.daily_limit === 0 ? '不限' : account?.daily_limit ?? '—'}</dd></div>
        <div><dt>gpt-image-2.6单张消耗</dt><dd>{account?.cost_per_image ?? '—'} 积分</dd></div>
        <div><dt>gpt-image-2单张消耗</dt><dd>{account?.economy_cost_per_image ?? '—'} 积分</dd></div>
        {/* <div><dt>同时生成上限</dt><dd>{account?.concurrency === 0 ? '不限' : `${account?.concurrency ?? '—'} 张`}</dd></div> */}
      </dl>
    </>}
    <div className="account-popover-footer">{!isAdmin && <Button className="account-recharge-button" onClick={() => openAccountPage('/account/recharge')}>充值与会员 <ArrowRightOutlined /></Button>}<Button type="text" icon={<LogoutOutlined />} onClick={async () => { await api.post('/auth/logout'); window.location.assign('/login') }}>退出登录</Button></div>
  </div>
  const sidebar = <><NavLink to="/admin" className="brand-mark sidebar-brand" onClick={() => setSidebarOpen(false)}><Brand subtitle="" /></NavLink><nav aria-label="管理导航" className="admin-sidebar-nav">{management.map(item => <NavLink key={item.key} to={item.key} onClick={() => setSidebarOpen(false)} className={`admin-sidebar-link${currentManagement?.key === item.key ? ' admin-sidebar-link-active' : ''}`} aria-current={currentManagement?.key === item.key ? 'page' : undefined}>{item.label}</NavLink>)}</nav></>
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
      <Popover content={details} open={accountOpen} onOpenChange={setAccountOpen} overlayClassName="account-popover-overlay" arrow={false} trigger={['hover', 'click']} placement="bottomRight"><Badge dot={isAdmin && channelAlerts.length > 0}><Button type="text" className="header-username" icon={<UserOutlined />} aria-expanded={accountOpen} aria-label={`${user?.username}的账户信息`}>{user?.username}<DownOutlined /></Button></Badge></Popover>
      </>}
    </div>
  </Layout.Header></>
}
