export function numberToChinese(value: number): string {
  const digits = '零一二三四五六七八九'
  if (value < 10) return digits[value]
  for (const [unit, label] of [[100000000, '亿'], [10000, '万'], [1000, '千'], [100, '百'], [10, '十']] as const) {
    if (value >= unit) {
      const head = Math.floor(value / unit), tail = value % unit
      return (unit === 10 && head === 1 ? '' : numberToChinese(head)) + label + (tail && tail < unit / 10 ? '零' : '') + (tail ? (unit > 10 && tail >= 10 && tail < 20 ? '一' : '') + numberToChinese(tail) : '')
    }
  }
  return ''
}
export const referenceLabel = (index: number) => `参考图${numberToChinese(index + 1)}`
export const referencePattern = /参考图(?:[零一二三四五六七八九十百千万亿]+|\d+)/g
export function referenceError(value: string, count: number): string {
  if (value.includes('参考图X')) return '请先点击一键参考或替换参考图X占位符'
  if (value.includes('（已移除的参考图）')) return '请处理已移除的参考图引用'
  const names = new Map<string, number>()
  for (let i = 0; i < count; i++) { names.set(referenceLabel(i), i); names.set(`参考图${i + 1}`, i) }
  const selected = new Set<number>()
  for (const match of value.matchAll(referencePattern)) {
    const index = names.get(match[0])
    if (index === undefined) return `${match[0]}尚未上传或编号无效`
    selected.add(index)
  }
  return selected.size > 3 ? '本步骤最多引用 3 张参考图' : ''
}

export function expandReferencePrompts(template: string, count: number): string[] {
  return Array.from({ length: count }, (_, index) => {
    const prompt = template.replaceAll('参考图X', referenceLabel(index))
    const error = referenceError(prompt, count)
    if (error) throw new Error(`步骤 ${index + 1}：${error}`)
    return prompt
  })
}
