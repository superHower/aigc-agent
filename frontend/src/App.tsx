import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Workspace } from './pages/Workspace'
import { Tasks } from './pages/Tasks'
import type { ReactNode } from 'react'
import { Prompts } from './pages/Prompts'
import { Channels } from './pages/Channels'
import { lazy, Suspense } from 'react'
import { BrandLoading } from './components/Brand'
import { Login } from './pages/Login'
import { PhoneAuth } from './pages/PhoneAuth'
import { Credits } from './pages/Credits'
import { Packages } from './pages/Packages'
import { AuthProvider, RequireAuth, useAuth } from './components/AuthProvider'
import { Home } from './pages/Home'
import { Cases } from './pages/Cases'

const Operations = lazy(() => import('./pages/Operations').then(m => ({ default: m.Operations })))
const Users = lazy(() => import('./pages/Users').then(m => ({ default: m.Users })))
const OperationRecords = lazy(() => import('./pages/Operations').then(m => ({ default: m.OperationRecords })))
function AppFrame({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  return <div className={user?.role === 'admin' ? 'admin-layout' : undefined}>{children}</div>
}

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
      <AppFrame>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<PhoneAuth />} />
        <Route path="/forgot-password" element={<PhoneAuth reset />} />
        <Route path="/" element={<Home />} />
        <Route path="/workspace" element={<Workspace />} />
        <Route path="/cases" element={<Cases />} />
        <Route path="/cases/:id" element={<Workspace readOnly />} />
        <Route element={<RequireAuth />}>
        <Route path="/account/recharge" element={<Credits />} />
        <Route path="/account/credits" element={<Navigate to="/account/recharge" replace />} />
        <Route path="/account/membership" element={<Navigate to="/account/recharge" replace />} />
        <Route path="/orders/*" element={<Navigate to="/account/recharge" replace />} />
        <Route element={<RequireAuth admin />}>
          <Route path="/admin/cases" element={<Navigate to="/tasks" replace />} />
          <Route path="/admin" element={<Suspense fallback={<BrandLoading />}><Operations /></Suspense>} />
          <Route path="/admin/users" element={<Suspense fallback={<BrandLoading />}><Users /></Suspense>} />
          <Route path="/admin/audit" element={<Suspense fallback={<BrandLoading />}><OperationRecords /></Suspense>} />
          <Route path="/admin/attempts" element={<Suspense fallback={<BrandLoading />}><OperationRecords attempts /></Suspense>} />
          <Route path="/admin/orders" element={<Navigate to="/admin/users" replace />} />
          <Route path="/admin/payment-settings" element={<Navigate to="/admin/packages" replace />} />
        </Route>
        <Route element={<RequireAuth admin />}><Route path="/admin/packages" element={<Packages />} /></Route>
        <Route path="/tasks" element={<Tasks />} />
        <Route path="/tasks/:id" element={<Workspace />} />
        <Route path="/composite" element={<Navigate to="/" replace />} />
        <Route path="/prompts" element={<Prompts />} />
        <Route element={<RequireAuth admin />}><Route path="/channels" element={<Channels />} /></Route>
        <Route path="*" element={<Workspace />} />
        </Route>
      </Routes>
      </AppFrame>
      </AuthProvider>
    </BrowserRouter>
  )
}
