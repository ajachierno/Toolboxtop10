import { useEffect, useMemo, useRef, useState } from 'react'
import { data, rankUrl, money } from './data'
import { requestIt } from './Router'
import { useModal } from './useModal'

type Hit = { kind: 'page' | 'product'; title: string; sub: string; href: string; img?: string }

const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '')

// Built on first use, not on page load: most visitors never open search, and phones pay for every loop.
let built: (Hit & { key: string })[] | null = null
const getIndex = (): (Hit & { key: string })[] => (built ??= [
  ...data.pages.map((p) => ({
    kind: 'page' as const,
    title: p.type,
    sub: `${p.all.length} ranked`,
    href: rankUrl(p.slug),
    key: norm(`${p.type} ${p.title} ${p.blurb}`),
  })),
  ...data.pages.flatMap((p) =>
    p.all.map((t) => ({
      kind: 'product' as const,
      title: `${t.brand} ${t.model}`,
      sub: `${p.type} · ${money(t.price)}${t.plat ? ` · ${t.plat}` : ''}`,
      href: rankUrl(p.slug, t.asin),
      img: t.image,
      key: norm(`${t.brand} ${t.model} ${p.type} ${t.plat ?? ''}`),
    })),
  ),
])

export function SearchPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [q, setQ] = useState('')
  const [sel, setSel] = useState(0)
  const input = useRef<HTMLInputElement>(null)
  const box = useRef<HTMLDivElement>(null)
  useModal(open, onClose, box, '.search-btn')

  const hits = useMemo(() => {
    if (!open) return []
    const words = q.toLowerCase().split(/\s+/).map(norm).filter(Boolean)
    if (!words.length) return getIndex().filter((h) => h.kind === 'page').slice(0, 8)
    return getIndex().filter((h) => words.every((w) => h.key.includes(w))).slice(0, 12)
  }, [q, open])

  useEffect(() => {
    if (open) { setQ(''); setSel(0); setTimeout(() => input.current?.focus(), 10) }
  }, [open])

  if (!open) return null
  return (
    <div className="palette-bg" onClick={onClose}>
      <div ref={box} className="palette" role="dialog" aria-modal="true" aria-label="Search ToolboxTop10" onClick={(e) => e.stopPropagation()}>
        <div className="palette-in">
          <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
          <input
            ref={input}
            value={q}
            placeholder='Try "impact driver" or "Milwaukee M18"'
            aria-label="Search tools and rankings"
            onChange={(e) => { setQ(e.target.value); setSel(0) }}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') { e.preventDefault(); setSel((s) => Math.min(s + 1, hits.length - 1)) }
              if (e.key === 'ArrowUp') { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)) }
              if (e.key === 'Enter' && hits[sel]) location.href = hits[sel].href
            }}
          />
          <kbd>Esc</kbd>
        </div>
        <ul className="palette-list" role="listbox" aria-live="polite">
          {hits.length === 0 && <li className="empty">No matches for "{q}". Try a brand, a tool or a battery platform, or <button className="link" onClick={() => { onClose(); requestIt(q) }}>ask us to rank it</button>.</li>}
          {hits.map((h, i) => (
            <li key={h.href + i} role="option" aria-selected={i === sel}>
              <a href={h.href} className={i === sel ? 'on' : ''} onMouseEnter={() => setSel(i)}>
                {h.img ? <img src={h.img} alt="" loading="lazy" /> : <span className="pg-ico" aria-hidden="true">#</span>}
                <span><b>{h.title}</b><small>{h.kind === 'page' ? 'Ranking' : 'Product'} · {h.sub}</small></span>
              </a>
            </li>
          ))}
        </ul>
        <div className="palette-foot"><span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>Enter</kbd> open</span><span>{`${data.pages.length} rankings, ${data.pages.reduce((n, p) => n + p.all.length, 0)} products`}</span></div>
      </div>
    </div>
  )
}
