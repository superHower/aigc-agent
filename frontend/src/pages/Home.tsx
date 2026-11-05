import { lazy, Suspense, useEffect, useState } from 'react'
import { Alert, Button } from 'antd'
import { api, promptError } from '../api/client'
import { useAuth } from '../components/AuthProvider'
import { BrandLoading } from '../components/Brand'
import { AppHeader } from '../components/AppHeader'
import { Cases } from './Cases'

const Dashboard = lazy(() => import('./Dashboard').then(m => ({ default: m.Dashboard })))
export function Home() {
  const { user, loading, error } = useAuth()
  const [hasCreated, setHasCreated] = useState<boolean | null>(null)
  const [failure, setFailure] = useState('')
  const [version, setVersion] = useState(0)
  useEffect(() => {
    setHasCreated(null); setFailure('')
    if (!user || user.role === 'admin') return
    const controller = new AbortController()
    api.get('/account/home', { signal: controller.signal }).then(r => setHasCreated(r.data.has_created)).catch(e => { if (!controller.signal.aborted) setFailure(promptError(e)) })
    return () => controller.abort()
  }, [user?.id, version])
  if (error || failure) return <div className="app-shell"><AppHeader /><main className="workspace-content"><Alert type="error" message={failure || '服务暂不可用'} action={<Button onClick={() => { if (error) window.location.reload(); else setVersion(v => v + 1) }}>重试</Button>} /></main></div>
  if (loading || (user && user.role !== 'admin' && hasCreated === null)) return <BrandLoading />
  if (!user || (user.role !== 'admin' && !hasCreated)) return <Cases home />
  return <Suspense fallback={<BrandLoading />}><Dashboard /></Suspense>
}
