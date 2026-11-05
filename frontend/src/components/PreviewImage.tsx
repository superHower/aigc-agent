import { Image } from 'antd'
import { useEffect, useRef, useState } from 'react'
import { BrandLoading } from './Brand'

export const thumbnailUrl = (url: string) => url.startsWith('/api/files/') ? `${url}/thumbnail` : url

export function PreviewImage({ src, alt = '图片', width, preview = true }: {
  src: string; alt?: string; width?: number; preview?: boolean;
}) {
  const [version, setVersion] = useState(0)
  const host = useRef<HTMLSpanElement>(null)
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) { setVisible(true); observer.disconnect() }
    }, { rootMargin: '160px' })
    if (host.current) observer.observe(host.current)
    return () => observer.disconnect()
  }, [])
  return <span ref={host} className="preview-image-host" style={{ width: width ?? '100%' }}>
    {visible ? <Image key={`${src}:${version}`} width={width} src={thumbnailUrl(src)} alt={alt} loading="lazy" decoding="async"
    preview={preview ? { src } : false}
    placeholder={<BrandLoading compact label="图片加载中" />}
    fallback="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='140' height='100'%3E%3Crect width='140' height='100' fill='%23222620'/%3E%3Ctext x='70' y='54' text-anchor='middle' fill='%23acb89d' font-size='12'%3E加载失败%3C/text%3E%3C/svg%3E"
    onClick={event => {
      if ((event.target as HTMLImageElement).src?.startsWith('data:')) { event.preventDefault(); event.stopPropagation(); setVersion(value => value + 1) }
    }} /> : <span className="preview-image-deferred" aria-label={alt} />} </span>
}
