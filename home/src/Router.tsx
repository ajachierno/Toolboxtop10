import { useEffect, useMemo, useRef, useState } from 'react'
import { data, GROUPS, PLATFORMS, pageBySlug, fits, rankUrl, platBrand, type Filters } from './data'

/** Placeholder for the 8 most-visited rankings until analytics picks them (slugs). */
export const POPULAR = ['cordless-drills', 'cordless-impact-drivers', 'cordless-combo-kits', 'cordless-circular-saws', 'socket-sets', 'floor-jacks', 'rolling-tool-chests', 'tape-measures']
  .filter((s) => pageBySlug.has(s))
/** Platforms shown as chips; the rest sit in the "Other battery" menu. Most-ranked first. */
export const TOP_PLATS = PLATFORMS.slice(0, 4)
export const MAX_PRICES = [50, 100, 200]
export const ALL_SORTED = [...data.pages].sort((a, b) => a.type.localeCompare(b.type))

export function requestIt(text: string) {
  window.dispatchEvent(new CustomEvent('tbt:request', { detail: text }))
}

type Props = {
  f: Filters
  setF: (f: Filters) => void
  /** f.plat came from an earlier visit, not a tap on this one. */
  saved: boolean
  group: string
  setGroup: (g: string) => void
  type: string
  setType: (t: string) => void
  onSearch: () => void
}

/** Category first (the live home's groups), then the tool, and only then batteries, if that tool takes them.
    Most of the site isn't battery-powered (hand tools, storage, measuring, garage gear), so power is never assumed. */
export function RouterCard({ f, setF, saved, group, setGroup, type, setType, onSearch }: Props) {
  const [more, setMore] = useState(f.max > 0)
  const page = type ? pageBySlug.get(type) ?? null : null
  const list = group ? ALL_SORTED.filter((p) => p.group === group) : []
  const fit = useMemo(() => (page ? page.all.filter((p) => fits(p, page, f)) : []), [page, f])
  const lc = page ? page.type.toLowerCase() : ''
  const showBattery = !!page?.cordless
  const narrowed = !!page && fit.length > 0 && fit.length < page.all.length
  const bestRank = narrowed ? page!.all.indexOf(fit[0]) + 1 : 0
  // The ranking page always lists all 10, so a filtered button says where it lands instead of promising a filtered list.
  const label = !group
    ? 'Pick a category above'
    : !page
      ? 'Pick a tool above'
      : narrowed
        ? `See the ${lc} ranking at #${bestRank}, your best fit`
        : `See all ${page.all.length} ranked ${lc}`
  const active = [f.plat && `${f.plat} batteries`, f.kit && 'battery and charger included', f.max && `under $${f.max}`].filter(Boolean) as string[]
  const pickGroup = (g: string) => {
    setGroup(g)
    if (page && page.group !== g) setType('')
  }
  const jump = (slug: string) => {
    if (type === slug) return setType('')
    setGroup(pageBySlug.get(slug)!.group)
    setType(slug)
  }

  // On a phone the result lands below the fold; bring it up so the tap visibly does something.
  const live = useRef<HTMLDivElement>(null)
  const mounted = useRef(false)
  useEffect(() => {
    if (!mounted.current) { mounted.current = true; return }
    const el = live.current
    if (!type || !el || window.innerWidth >= 760) return
    const r = el.getBoundingClientRect()
    if (r.bottom > window.innerHeight - 16) window.scrollBy({ top: r.top - window.innerHeight * 0.4, behavior: 'smooth' })
  }, [type])

  const otherPlat = f.plat && !TOP_PLATS.includes(f.plat) ? f.plat : ''
  const groupLabel = GROUPS.find((g) => g.id === group)?.label ?? ''
  return (
    <div className="router">
      {active.length > 0 && (
        <p className="active-filters" role="status">
          <span>{saved ? 'Remembered from your last visit: ' : 'Filtering the page: '}<b>{active.join(', ')}</b>.{f.plat || f.kit ? ' Battery filters only apply to cordless tools.' : ''}</span>
          <button className="link" onClick={() => setF({ plat: '', kit: false, max: 0 })}>Clear</button>
        </p>
      )}
      <div className="steps">
        <label className="step">
          <span className="router-q"><i>1</i>Category</span>
          <select id="group-sel" value={group} onChange={(e) => pickGroup(e.target.value)}>
            <option value="">Choose a category…</option>
            {GROUPS.map((g) => <option key={g.id} value={g.id}>{g.label} ({data.pages.filter((p) => p.group === g.id).length})</option>)}
          </select>
        </label>
        <label className="step">
          <span className="router-q"><i>2</i>Tool</span>
          <select id="type-sel" value={type} disabled={!group} onChange={(e) => setType(e.target.value)}>
            <option value="">{group ? `Choose from ${list.length} ${groupLabel.toLowerCase()}…` : 'Pick a category first'}</option>
            {list.map((p) => <option key={p.slug} value={p.slug}>{p.type}</option>)}
          </select>
        </label>
      </div>
      {group && <p className="router-sub group-note">{GROUPS.find((g) => g.id === group)?.sub}</p>}

      {showBattery && (
        <div className="battery-step">
          <p className="router-q" id="plat-label"><i>3</i>My batteries <small>optional</small></p>
          <div className="sys-opts" role="radiogroup" aria-labelledby="plat-label">
            <button role="radio" aria-checked={!f.plat} className={!f.plat ? 'chip on' : 'chip'} onClick={() => setF({ ...f, plat: '' })}>Any brand</button>
            {TOP_PLATS.map((p) => (
              <button key={p} role="radio" aria-checked={f.plat === p} className={f.plat === p ? 'chip on' : 'chip'} onClick={() => setF({ ...f, plat: f.plat === p ? '' : p })}>{p}</button>
            ))}
            <select aria-label="Other battery platform" className={otherPlat ? 'plat-more on' : 'plat-more'} value={otherPlat} onChange={(e) => setF({ ...f, plat: e.target.value })}>
              <option value="">Other battery…</option>
              {PLATFORMS.slice(TOP_PLATS.length).map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
          </div>
          <div className="avoid" role="group" aria-label="Battery options">
            <button role="checkbox" aria-checked={f.kit} className={f.kit ? 'chip sm on' : 'chip sm'} onClick={() => setF({ ...f, kit: !f.kit })}>{f.kit ? '✓ ' : ''}Battery and charger included</button>
          </div>
          {f.plat && <p className="router-sub">Batteries only fit their own platform, so we'll point you to the best {lc} that run on {f.plat}.</p>}
          <p className="router-sub small muted">Third-party tools sold as "compatible with" a brand's batteries aren't counted; the battery brand doesn't warrant them.</p>
        </div>
      )}

      <div aria-live="polite" ref={live}>
        {page && fit.length === 0 ? (
          <div className="empty-route">
            <p><b>None of our {page.all.length} ranked {lc} fit all of that.</b></p>
            {f.plat && page.cordless && <button className="link" onClick={() => setF({ ...f, plat: '' })}>Show every battery brand</button>}
            {(f.kit || f.max > 0) && <button className="link" onClick={() => setF({ ...f, kit: false, max: 0 })}>Drop the extra filters</button>}
            {f.plat && data.hubs.some((h) => h.brand.toLowerCase() === platBrand(f.plat).toLowerCase()) && (
              <a className="link" href={`https://toolboxtop10.com/${data.hubs.find((h) => h.brand.toLowerCase() === platBrand(f.plat).toLowerCase())!.slug}.html`}>See our best {platBrand(f.plat)} pick in every category</a>
            )}
            <button className="link" onClick={() => requestIt(`${page.type}${f.plat ? ` on ${f.plat}` : ''}`)}>Ask us to rank more</button>
          </div>
        ) : page ? (
          <a className="btn wide" href={rankUrl(page.slug, narrowed ? fit[0].asin : undefined)}>{label} →</a>
        ) : (
          <button className="btn wide pending" disabled>{label}</button>
        )}
      </div>
      {narrowed && (
        <p className="router-sub">{fit.length} of {page!.all.length} fit. The ranking page lists all {page!.all.length}; this takes you straight to the best fit, <b>{fit[0].brand} {fit[0].model}</b>.</p>
      )}
      {page && <p className="router-sub">The best of them are in <a href="#picks" className="link">Award picks</a> below.</p>}

      <p className="chips-label" id="common-label">Or jump to a common one</p>
      <div className="type-chips" aria-labelledby="common-label">
        {POPULAR.map((s) => (
          <button key={s} className={type === s ? 'chip sm on' : 'chip sm'} aria-pressed={type === s} onClick={() => jump(s)}>{pageBySlug.get(s)!.type}</button>
        ))}
      </div>

      <button className="more-btn" aria-expanded={more} onClick={() => setMore(!more)}>{more ? 'Hide' : 'Set a'} budget{f.max ? ` (under $${f.max})` : ''}</button>
      {more && (
        <div className="avoid" role="radiogroup" aria-label="Budget">
          {MAX_PRICES.map((m) => (
            <button key={m} role="radio" aria-checked={f.max === m} className={f.max === m ? 'chip sm on' : 'chip sm'} onClick={() => setF({ ...f, max: f.max === m ? 0 : m })}>Under ${m}</button>
          ))}
        </div>
      )}

      <button className="link router-search" onClick={onSearch}>Or search by brand or model</button>
    </div>
  )
}
