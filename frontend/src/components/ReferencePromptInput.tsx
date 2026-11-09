import { useLayoutEffect, useRef, useState } from 'react'
import { Popover } from 'antd'
import type { UploadedFile } from '../api/client'
import { thumbnailUrl } from './PreviewImage'

import { referenceLabel, referencePattern, referenceError } from '../services/references'
export { numberToChinese, referenceLabel, referenceError } from '../services/references'

// Replace all labels in one pass so renumbering cannot replace another label twice.
export function remapReferences(value: string, previous: UploadedFile[], next: UploadedFile[]) {
  return value.replace(referencePattern, label => {
    const file = previous.find((_, index) => referenceLabel(index) === label || `参考图${index + 1}` === label)
    if (!file) return label
    const index = next.findIndex(item => item.file_id === file.file_id)
    return index < 0 ? '（已移除的参考图）' : referenceLabel(index)
  })
}

export function ReferencePromptInput({ value, onChange, references, disabled = false }: {
  value: string; onChange: (value: string) => void; references: UploadedFile[]; disabled?: boolean;
}) {
  const input = useRef<HTMLTextAreaElement>(null)
  const mirror = useRef<HTMLDivElement>(null)
  const [mention, setMention] = useState<{ start: number; end: number; x: number; y: number } | null>(null)
  const [active, setActive] = useState(0)
  const composing = useRef(false)
  const syncScroll = () => {
    if (mirror.current && input.current) {
      mirror.current.scrollTop = input.current.scrollTop
      mirror.current.scrollLeft = input.current.scrollLeft
    }
  }
  useLayoutEffect(syncScroll, [value])

  const updateMention = () => {
    const element = input.current
    if (disabled || !element || composing.current || element.selectionStart !== element.selectionEnd) { setMention(null); return }
    const end = element.selectionStart
    const match = /@(?:参考图?(?:[零一二三四五六七八九十百千万亿]+|\d+)?)?$/.exec(element.value.slice(0, end))
    if (!match || !references.length) { setMention(null); return }
    // The mirror has exactly the textarea's wrapping and scroll position.
    const walker = document.createTreeWalker(mirror.current!, NodeFilter.SHOW_TEXT)
    let remaining = end
    let node = walker.nextNode()
    while (node && remaining > (node.textContent?.length ?? 0)) {
      remaining -= node.textContent?.length ?? 0
      node = walker.nextNode()
    }
    let x = 12, y = 32
    if (node) {
      const range = document.createRange()
      range.setStart(node, remaining)
      range.collapse(true)
      const rect = range.getBoundingClientRect()
      const bounds = element.getBoundingClientRect()
      if (rect.height) { x = rect.left - bounds.left; y = rect.bottom - bounds.top + 4 }
    }
    setMention({ start: end - match[0].length, end, x, y })
    setActive(0)
  }
  const choose = (index: number) => {
    if (!mention || !references[index]) return
    const label = referenceLabel(index)
    const next = value.slice(0, mention.start) + label + value.slice(mention.end)
    if (next.length > 32000) return
    onChange(next)
    const caret = mention.start + label.length
    setMention(null)
    requestAnimationFrame(() => { input.current?.focus(); input.current?.setSelectionRange(caret, caret) })
  }
  const parts = value.split(new RegExp(`(${referencePattern.source})`, 'g'))
  const error = referenceError(value, references.length)
  let offset = 0
  return <div className="reference-prompt">
    <div className="reference-prompt-field">
      <textarea disabled={disabled} ref={input} className="reference-prompt-textarea" aria-label="创作提示词" value={value}
        maxLength={32000} rows={6} placeholder="描述创作要求，输入 @ 选择参考图，悬浮在参考图名称上预览图片。"
        aria-expanded={!!mention} aria-controls={mention ? 'reference-mention-list' : undefined}
        onChange={event => { onChange(event.target.value); requestAnimationFrame(updateMention) }}
        onClick={updateMention} onScroll={() => { syncScroll(); setMention(null) }}
        onBlur={() => setMention(null)}
        onCompositionStart={() => { composing.current = true; setMention(null) }}
        onCompositionEnd={() => { composing.current = false; requestAnimationFrame(updateMention) }}
        onKeyUp={event => { if (!['ArrowDown', 'ArrowUp', 'Enter', 'Escape'].includes(event.key)) updateMention() }}
        onKeyDown={event => {
          if (!mention || composing.current || event.nativeEvent.isComposing) return
          if (event.key === 'Escape') { event.preventDefault(); setMention(null) }
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault(); setActive(index => (index + (event.key === 'ArrowDown' ? 1 : references.length - 1)) % references.length)
          }
          if (event.key === 'Enter') { event.preventDefault(); choose(active) }
        }} />
      <div ref={mirror} className="reference-prompt-mirror" aria-hidden="true">
        {parts.map((part, index) => {
          const start = offset
          offset += part.length
          const file = references.find((_, number) => referenceLabel(number) === part || `参考图${number + 1}` === part)
          return file ? <Popover key={index} mouseEnterDelay={0.15} content={<div className="reference-prompt-preview"><img src={thumbnailUrl(file.url)} alt={part} loading="lazy" /><div>{part} · {file.filename}</div></div>}>
            <span className="reference-prompt-token" onMouseDown={event => {
              event.preventDefault(); input.current?.focus(); input.current?.setSelectionRange(start + part.length, start + part.length)
            }}>{part}</span>
          </Popover> : <span key={index}>{part}</span>
        })}{'\u200b'}
      </div>
      {mention && <div id="reference-mention-list" role="listbox" aria-label="选择参考图" className="reference-mention-list"
        style={{ left: Math.max(0, Math.min(mention.x, (input.current?.clientWidth ?? 300) - 260)), top: mention.y }}>
        {references.map((file, index) => <button key={file.file_id} type="button" role="option" aria-selected={active === index}
          className={active === index ? 'active' : ''} onMouseDown={event => event.preventDefault()} onClick={() => choose(index)}>
          <img src={thumbnailUrl(file.url)} alt="" loading="lazy" /><span><strong>{referenceLabel(index)}</strong><small>{file.filename}</small></span>
        </button>)}
      </div>}
    </div>
    {error && <div role="alert" style={{ color: '#ff4d4f' }}>{error}</div>}
    <div className="reference-prompt-count">{value.length} / 32000</div>
  </div>
}
