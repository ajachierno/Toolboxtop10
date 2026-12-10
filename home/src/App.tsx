import { useEffect, useMemo, useState, type CSSProperties } from 'react'
import { data, SITE, siteLive, localDate, holNow, priceRange, fmtDate, money, rankUrl, fits, productBy, AMAZON_PRICE_NOTE, NO_FILTERS, PLATFORMS, type Filters } from './data'
import { SearchPalette } from './Search'
import { RouterCard } from './Router'
import { PicksByType } from './Picks'
import { PageNav, Gifts, BestOf, Brands, AllTools, Trust, RequestBox, Footer, ReportLink } from './Sections'

const Icon = {
  search: <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>,
  home: <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 11 12 4l9 7v9h-6v-6H9v6H3z" /></svg>,
  grid: <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="4" width="7" height="7" rx="1.5" /><rect x="13" y="4" width="7" height="7" rx="1.5" /><rect x="4" y="13" width="7" height="7" rx="1.5" /><rect x="13" y="13" width="7" height="7" rx="1.5" /></svg>,
  tag: <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 12 12 20 4 12V4h8z" /><circle cx="8.5" cy="8.5" r="1.5" /></svg>,
}

/** Holiday logo colors from build.py's HOLIDAY_LOGO: background, border, ring, logo text, note text, stripe band. */
function holStyle(theme: string) {
  const c = siteLive.hol_colors[theme]
  if (!c) return undefined
  return { '--hol-bg': c[0], '--hol-bd': c[1], '--hol-ring': c[2], '--hol-ink': c[3], '--hol-note': c[4], '--hol-band': c[5] } as CSSProperties
}

/** Deals sit above the picks only in the Black Friday to Christmas window. */
function dealSeason(d: Date) {
  const m = d.getMonth() + 1, day = d.getDate()
  return (m === 11 && day >= 20) || (m === 12 && day <= 25)
}

function Drops({ f }: { f: Filters }) {
  const drops = useMemo(() => data.drops.filter((d) => { const x = productBy.get(d.asin); return !x || fits(x.p, x.page, f) }).slice(0, 8), [f])
  return (
    <section id="drops" aria-labelledby="drops-h">
      <div className="sec-h">
        <h2 id="drops-h">Ranked picks that dropped in price</h2>
        <a href={`${SITE}price-tracker.html`}>Price tracker →</a>
      </div>
      <p className="sec-sub">Price on {fmtDate(data.drop_window.to)} vs its usual price: the price it sat at on most days since {fmtDate(data.drop_window.from)}, held for at least 60% of the days we have and right up until this drop. Listings with under two weeks of history, or already at this price on our last two checks, are left out. Only products in the top half of their ranking, at most two per brand.{f.plat ? ` Cordless picks are limited to ${f.plat}; corded, air and hand tools always show.` : ''}</p>
      {drops.length === 0 ? (
        <p className="empty-state">None of this week's drops fit your filters.</p>
      ) : (
        <ul className="hscroll" aria-label="Price drops">
          {drops.map((d) => {
            const x = productBy.get(d.asin)!
            return (
              <li key={d.asin}>
                <a className="drop" href={rankUrl(d.page, d.asin)}>
                  <span className="drop-img"><img src={x.p.image} alt={`${x.p.brand} ${x.p.model}`} loading="lazy" /></span>
                  <span className="drop-b">
                    <small>{x.p.award ?? `#${d.rank} of ${d.of}`} · {x.page.type}</small>
                    <b>{x.p.brand} {x.p.model}</b>
                    <span className="price"><strong>{money(d.now)}</strong></span>
                    <span className="vs">{d.pct}% below the {money(d.was)} it sat at on {d.held} of {d.days} days{d.lowest ? `. Lowest since we started tracking it on ${fmtDate(d.since)}.` : ''}</span>
                    <span className="asof">Amazon price, {fmtDate(d.date)}</span>
                  </span>
                </a>
              </li>
            )
          })}
        </ul>
      )}
      <p className="price-note">{AMAZON_PRICE_NOTE}</p>
      <ReportLink what="price" />
    </section>
  )
}

export default function App() {
  // First render matches the prerendered HTML; saved choices are applied right after hydration.
  const [f, setFState] = useState<Filters>(NO_FILTERS)
  const [mac, setMac] = useState(false)
  // A platform remembered from an earlier visit; the router shows it with a Clear button so it's never hidden state.
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    const s = localStorage.getItem('tbt.platform')
    if (s && PLATFORMS.includes(s)) { setFState((x) => ({ ...x, plat: s })); setSaved(true) }
    setMac(/Mac|iP(hone|ad)/.test(navigator.platform))
  }, [])
  const setF = (n: Filters) => {
    setFState(n); setSaved(false)
    if (n.plat) localStorage.setItem('tbt.platform', n.plat); else localStorage.removeItem('tbt.platform')
  }
  const [group, setGroup] = useState('')
  const [type, setType] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  // Build date first (matches the prerendered HTML), then the visitor's clock, so holiday links switch on the right day.
  const [now, setNow] = useState(() => localDate(siteLive.built))
  useEffect(() => setNow(new Date()), [])
  const dealsFirst = dealSeason(now)
  const hol = holNow(now)

  const [pastHero, setPastHero] = useState(false)
  useEffect(() => {
    const h = document.querySelector('.hero')
    if (!h) return
    const io = new IntersectionObserver(([e]) => setPastHero(!e.isIntersecting), { threshold: 0 })
    io.observe(h)
    return () => io.disconnect()
  }, [])

  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName
      const typing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT'
      if ((e.key === 'k' && (e.metaKey || e.ctrlKey)) || (e.key === '/' && !typing)) { e.preventDefault(); setSearchOpen(true) }
      if (e.key === 'Escape') setSearchOpen(false)
    }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [])

  return (
    <>
      <a className="skip" href="#main">Skip to content</a>

      <header className={hol ? `hdr hol-head hol-${hol.theme}` : 'hdr'} style={hol ? holStyle(hol.theme) : undefined}>
        <div className="wrap hdr-in">
          <a className="brand" href={SITE} aria-label="ToolboxTop10 home">
            <img src={`${SITE}assets/logo.webp`} alt="ToolboxTop10" width={102} height={34} />
          </a>
          {hol && hol.note && <p className="hol-note">{hol.note}</p>}
          <nav className="top-nav" aria-label="Main">
            <a href="#picks">Top picks</a>
            <a href="#gifts">Gifts and deals</a>
            <a href="#brands">Brands</a>
            <a href="#all-tools">All tools</a>
            <a href="#trust">How we score</a>
          </nav>
          <button className="search-btn" onClick={() => setSearchOpen(true)} aria-label="Search">
            {Icon.search}<span>Search</span><kbd className="kbd-hint">{mac ? '⌘K' : 'Ctrl K'}</kbd>
          </button>
        </div>
      </header>

      <main id="main">
        <section className="hero">
          <div className="wrap hero-in">
            <div className="hero-copy">
              <p className="kicker"><i aria-hidden="true" />Prices checked {fmtDate(priceRange.from)} to {fmtDate(priceRange.to)}. Each price shows its own date.</p>
              <h1>Tools ranked on real data. <em>No fluff.</em></h1>
              <p className="proof-line">{data.pages.length} top-10 lists, {data.distinct.toLocaleString()} different tools scored from real Amazon ratings, reviews and prices.</p>
              <p className="lede">Pick a category and the tool you need, and we'll take you to its top 10. For battery tools, tell us whose batteries you already own.</p>
            </div>
            <div className="hero-side">
              <Gifts now={now} f={f} compact />
            </div>
            <div className="hero-router">
              <RouterCard f={f} setF={setF} saved={saved} group={group} setGroup={setGroup} type={type} setType={setType} onSearch={() => setSearchOpen(true)} />
            </div>
          </div>
        </section>

        <div className="wrap">
          <PageNav />
          {dealsFirst && <Drops f={f} />}
          <PicksByType f={f} type={type} setType={setType} />
          <BestOf now={now} />
          {!dealsFirst && <Drops f={f} />}
          <Brands f={f} setF={setF} />
          <AllTools f={f} />
          <Trust />
          <RequestBox />
          <Footer />
        </div>
      </main>

      <nav className={pastHero ? 'tabbar show' : 'tabbar'} aria-label="Quick">
        <a href="#main" className="on">{Icon.home}<span>Home</span></a>
        <a href="#picks">{Icon.grid}<span>Picks</span></a>
        <a href="#gifts">{Icon.tag}<span>Deals</span></a>
        <button onClick={() => setSearchOpen(true)}>{Icon.search}<span>Search</span></button>
      </nav>

      <SearchPalette open={searchOpen} onClose={() => setSearchOpen(false)} />
    </>
  )
}
