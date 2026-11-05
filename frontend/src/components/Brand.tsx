const logoUrl = new URL('../assets/qingyou_logo.png', import.meta.url).href
const titleUrl = new URL('../assets/qingyou_title.png', import.meta.url).href

export function Brand({ subtitle = '', responsive = false }: { subtitle?: string; responsive?: boolean }) {
  return <span className={`brand-identity${responsive ? ' brand-responsive' : ''}`}>
    <span className="brand-title-image"><img src={titleUrl} alt="青柚" /></span>
    {responsive && <img className="brand-mobile-icon" src={logoUrl} alt="青柚" width={36} height={36} />}
    <span className="brand-subtitle">{subtitle}</span>
  </span>
}

export function BrandIcon() {
  return <img className="brand-icon" src={logoUrl} alt="青柚" width={48} height={48} />
}

export function BrandLoading({ compact = false, label = '青柚 · 加载中…' }: { compact?: boolean; label?: string }) {
  return <div className={`brand-loading${compact ? ' brand-loading-compact' : ''}`} role="status" aria-live="polite"><span className="qingyou-loading-orbit"><BrandIcon /></span><span>{label}</span></div>
}

export function BrandProgress() {
  return <div className="brand-progress" role="status" aria-live="polite"><span className="brand-progress-icon"><BrandIcon /></span><span>青柚正在努力生成，请稍候…</span></div>
}
