import { Alert, Button } from 'antd'
import { Link } from 'react-router-dom'

export function FrozenCreditsNotice({ amount, taskId, abnormal = false }: { amount: number; taskId?: string; abnormal?: boolean }) {
  if (!abnormal || amount <= 0) return null
  return <Alert
    showIcon
    type="warning"
    message={`任务已结束，但仍有 ${amount} 积分冻结，请联系客服核查。`}
    style={{ marginTop: 12, marginBottom: 12 }}
    action={<Link to={taskId ? `/tasks/${taskId}` : '/tasks'}><Button size="small">查看任务进度</Button></Link>}
  />
}
