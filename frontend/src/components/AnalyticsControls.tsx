import { Button, DatePicker, Segmented, Space } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'

export type DateRange = [Dayjs, Dayjs]
export const defaultRange = (): DateRange => [dayjs().subtract(6, 'day'), dayjs()]
export const rangeParams = (range: DateRange) => ({ start_date: range[0].format('YYYY-MM-DD'), end_date: range[1].format('YYYY-MM-DD'), timezone_offset: range[0].toDate().getTimezoneOffset() })

export function AnalyticsControls({ range, onChange, refresh }: { range: DateRange; onChange: (value: DateRange) => void; refresh: () => void }) {
  const span = range[1].startOf('day').diff(range[0].startOf('day'), 'day') + 1
  const preset = range[1].isSame(dayjs(), 'day') && [1, 7, 30].includes(span) ? span : 0
  return <Space wrap className="analytics-controls">
    <Segmented value={preset} options={[{ label: '今天', value: 1 }, { label: '近 7 天', value: 7 }, { label: '近 30 天', value: 30 }, { label: '自定义', value: 0 }]} onChange={days => { if (days) onChange([dayjs().subtract(Number(days) - 1, 'day'), dayjs()]) }} />
    <DatePicker.RangePicker value={range} allowClear={false} onChange={value => { if (value?.[0] && value?.[1]) onChange([value[0], value[1]]) }} disabledDate={d => d.isAfter(dayjs(), 'day')} />
    <Button onClick={refresh}>刷新</Button>
  </Space>
}

export const modeName = (mode: string) => ({ standard: 'gpt-image-2.6', economy: 'gpt-image-2', unknown: '历史未知' }[mode] ?? mode)
export const duration = (seconds: number | null) => seconds == null ? '暂无记录' : seconds < 60 ? `${seconds} 秒` : `${(seconds / 60).toFixed(1)} 分钟`
export const rate = (value: number | null) => value == null ? '—' : `${value}%`
