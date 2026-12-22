import { useEffect, useRef, useState } from 'react'
import { useModal } from './useModal'
import {
  data, GROUPS, PLATFORMS, SITE, siteLive, stripNow, salesCalendar, localDate, money, fmtDate, rankUrl, fits, filtered, platBrand,
  updates, ASSOCIATE, REPORT, pageBySlug, priceRange, type Filters, type Page, type Product,
} from './data'

const ext = { target: '_blank', rel: 'noreferrer' } as const
export const REQUEST_ENDPOINT = siteLive.request_endpoint

export function ReportLink({ what }: { what: string }) {
  return <a className="report" href={REPORT} {...ext}>See a wrong {what}? Report a mistake</a>
}

/* ---------------------------------------------------------------- page nav */
export function PageNav() {
  const items = [
    ['gifts', 'Gifts and deals'], ['picks', 'Top picks'], ['drops', 'Price drops'],
    ['brands', 'Shop by brand'], ['all-tools', 'All tools'], ['trust', 'How this site works'],
  ]
  return (
    <nav className="page-nav" aria-label="On this page">
      {items.map(([id, label]) => <a key={id} href={`#${id}`} className="chip">{label}</a>)}
    </nav>
  )
}

/* ------------------------------------------------ gifts by budget + holidays */
/** Price bands, so each toggle gives a different list (a cap alone kept returning the same cheap items). */
const BANDS: [number, number][] = [[25, 50], [50, 100], [100, 200]]
/** Award winners that are ready to use: no bare tools, and no cordless pick whose box contents we don't know. */
const giftPool = (() => {
  const out: { p: Product; page: Page }[] = []
  for (const page of data.pages) {
    for (const p of page.all) if (p.award && (!p.plat || p.kit === true)) out.push({ p, page })
  }
  return out.sort((a, b) => b.p.score - a.p.score || b.p.reviews - a.p.reviews)
})()
function giftPicks(f: Filters, [lo, hi]: [number, number]) {
  const used = new Set<string>()
  return giftPool.filter(({ p, page }) => {
    const ok = p.price >= lo && p.price <= hi && fits(p, page, { ...f, max: 0 }) && !used.has(page.slug)
    if (ok) used.add(page.slug)
    return ok
  }).slice(0, 6)
}
const md = (iso: string) => new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
/** Gift-buying season: the gift picks open by default and the delivery reminder shows. */
const giftSeason = (d: Date) => (d.getMonth() === 10 && d.getDate() >= 20) || (d.getMonth() === 11 && d.getDate() <= 20)

export function Gifts({ now, f, compact = false }: { now: Date; f: Filters; compact?: boolean }) {
  const strip = stripNow(now)
  const hols = strip.filter((x) => x.holiday), gifts = strip.filter((x) => !x.holiday)
  // Ended sales are history, not a reason to visit: only live and upcoming ones show here.
  const cal = salesCalendar(now).filter((c) => c.status !== 'past')
  const season = giftSeason(now)
  const [open, setOpen] = useState(false)
  // Open by default in season on desktop only: on phones the gifts box sits above the picker, and an open list
  // would push the picker's button two screens down.
  useEffect(() => { if (season && window.innerWidth >= 980) setOpen(true) }, [season])
  const [band, setBand] = useState(0)
  const picks = giftPicks(f, BANDS[band])
  const xmas = cal.find((c) => c.status === 'soon' && /christmas/i.test(c.label))
  return (
    <section id="gifts" className={compact ? 'gifts-compact' : ''} aria-labelledby="gifts-h">
      <div className="sec-h"><h2 id="gifts-h">Gifts and holiday deals</h2></div>
      <div className="gift-row">
        {hols.map((h) => <a key={h.slug} className={`chip budget hol hol-${h.theme}`} href={`${SITE}${h.slug}.html`}>{h.label}</a>)}
        {gifts.map((g) => (
          <a key={g.slug} className="chip budget" href={`${SITE}${g.slug}.html`}>{g.label.replace(/^Best Tool Gifts\s*/i, 'Gifts ').replace(/\s*Tool Gifts$/i, '')}</a>
        ))}
      </div>
      {cal.length > 0 && (
        <ul className="deal-row" aria-label="Holiday sales calendar">
          {cal.map((c) => {
            const body = <>
              <span className={`st ${c.status}`}>{c.status === 'live' ? 'Live now' : c.status === 'soon' ? 'Coming up' : 'Ended'}</span>
              <b>{c.label}</b>
              <small>{c.status === 'soon' ? `Deals open ${md(c.from)}` : c.status === 'live' ? `Through ${md(c.lastDay)}` : `Ended ${md(c.lastDay)}`}</small>
            </>
            return <li key={c.slug}>{c.status === 'live' ? <a className="deal live" href={`${SITE}${c.slug}.html`}>{body}</a> : <div className={`deal ${c.status}`}>{body}</div>}</li>
          })}
        </ul>
      )}
      {season && (
        <p className="small ship-note">Buying for Christmas? Check the delivery date on the Amazon listing before you order{xmas ? `, and don't hold out for the sale that opens ${md(xmas.from)} if it won't arrive in time` : ''}.</p>
      )}
      <div className="anywhere">
        <button className="more-btn" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide quick gift ideas' : 'Quick gift ideas by price'}</button>
        {open && (
          <>
            <p className="small">{f.plat
              ? <>Award winners that run on <b>{f.plat}</b> with the battery in the box, or need no battery at all. Best score first.</>
              : <>Award winners with everything in the box, so no battery to buy separately. Best score first.</>}</p>
            <div className="gift-budget" role="radiogroup" aria-label="Gift price range">
              {BANDS.map(([lo, hi], i) => <button key={lo} role="radio" aria-checked={band === i} className={band === i ? 'chip sm on' : 'chip sm'} onClick={() => setBand(i)}>${lo}–{hi}</button>)}
            </div>
            {picks.length === 0 ? <p className="small muted">None of our award winners fall in that range{f.plat ? ` on ${f.plat}` : ''}. Try another.</p> : (
              <ul className="anywhere-list">
                {picks.map(({ p, page }) => (
                  <li key={p.asin}>
                    <a href={rankUrl(page.slug, p.asin)}>
                      <img src={p.image} alt="" loading="lazy" />
                      <span><b>{p.brand} {p.model}</b><small>{p.award} {page.type.toLowerCase()} · {money(p.price)} on Amazon, {fmtDate(p.pdate)}</small></span>
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </section>
  )
}

/* ------------------------------------------------------------- best of 2026 */
export function BestOf({ now }: { now: Date }) {
  // Unlinked until its reveal date, the same rule build.py applies to the live home.
  if (now < localDate(siteLive.best_of.reveal)) return null
  const winners = data.pages.reduce((n, p) => n + p.all.filter((t) => t.award).length, 0)
  return (
    <a className="bestof" href={`${SITE}${siteLive.best_of.slug}.html`}>
      <span><small>Best of 2026</small><b>Every category's 2026 award winners in one table</b><em>{winners} award winners across {data.pages.length} rankings.</em></span>
      <span aria-hidden="true">→</span>
    </a>
  )
}

/* ------------------------------------------------------------ shop by brand */
export function Brands({ f, setF }: { f: Filters; setF: (f: Filters) => void }) {
  const mine = f.plat ? platBrand(f.plat).toLowerCase() : ''
  const hubs = [...data.hubs].sort((a, b) => Number(b.brand.toLowerCase() === mine) - Number(a.brand.toLowerCase() === mine))
  // How many cordless rankings have at least one pick on each platform.
  const reach = (plat: string) => data.pages.filter((p) => p.cordless && p.all.some((x) => x.plat === plat)).length
  const cordless = data.pages.filter((p) => p.cordless).length
  return (
    <section id="brands" aria-labelledby="brands-h">
      <div className="sec-h"><h2 id="brands-h">Shop by brand</h2></div>
      <p className="sec-sub">Staying on one battery platform? The top-ranked tool from each brand, in every category.</p>
      <ul className="hub-grid">
        {hubs.map((h) => (
          <li key={h.slug}>
            <a className={`hub${h.brand.toLowerCase() === mine ? ' mine' : ''}`} href={`${SITE}${h.slug}.html`}
              style={h.button ? { ['--hub' as string]: h.button, ['--hub-ink' as string]: h.ink ?? '#fff' } : undefined}>
              <b>Best {h.brand} tools</b>
              <small>{h.platforms.join(' · ')}</small>
              {h.brand.toLowerCase() === mine && <i>Your batteries</i>}
            </a>
          </li>
        ))}
      </ul>
      <details className="plat-table">
        <summary>Every battery platform we rank ({PLATFORMS.length})</summary>
        <p className="small muted">Number of our {cordless} cordless rankings with at least one pick on that platform. Pick one to filter the whole page. Tools sold as "compatible with" another brand's batteries aren't counted: third parties make them, and the battery brand doesn't warrant them.</p>
        <ul>
          {PLATFORMS.map((p) => (
            <li key={p}>
              <button className={f.plat === p ? 'chip sm on' : 'chip sm'} aria-pressed={f.plat === p} onClick={() => setF({ ...f, plat: f.plat === p ? '' : p })}>
                {p} <small>{reach(p)}</small>
              </button>
            </li>
          ))}
        </ul>
      </details>
      {data.major_brands.length > 0 && (
        <div className="major-deals">
          <h3>Deals on the major brands</h3>
          <p>The same names turn up across these lists: {oxford(data.major_brands)}. Those brands run their steepest Amazon markdowns around Prime Day and Black Friday, and cordless kits get bundled and discounted all year. The prices we show were captured {priceRange.from === priceRange.to ? `on ${fmtDate(priceRange.from)}` : `between ${fmtDate(priceRange.from)} and ${fmtDate(priceRange.to)}`} (each list shows its own date) and drift over time, so every price button goes straight to the live Amazon listing. Click through to see what a tool costs today before you buy.</p>
        </div>
      )}
    </section>
  )
}

const oxford = (xs: string[]) => (xs.length < 3 ? xs.join(' and ') : `${xs.slice(0, -1).join(', ')}, and ${xs[xs.length - 1]}`)

/* ------------------------------------------------------- every ranking, grouped */
export function AllTools({ f }: { f: Filters }) {
  const pick = (p: Page, award: string) => p.all.find((x) => x.award === award)
  return (
    <section id="all-tools" aria-labelledby="all-h">
      <div className="sec-h"><h2 id="all-h">All {data.pages.length} tools we rank</h2></div>
      <p className="sec-sub">Pick a group to see each top-10 list with its Best Overall and Best Budget.</p>
      {GROUPS.map((g) => {
        const on = filtered(f)
        // With a filter on, rankings with matches come first (most matches first) and the ones with none fold away.
        const rows = data.pages.filter((p) => p.group === g.id).map((p) => ({ p, n: on ? p.all.filter((x) => fits(x, p, f)).length : -1 }))
        if (on) rows.sort((a, b) => b.n - a.n)
        const hit = on ? rows.filter((r) => r.n > 0) : rows, miss = on ? rows.filter((r) => r.n === 0) : []
        const card = ({ p, n }: { p: Page; n: number }) => {
          const bo = pick(p, 'Best Overall'), bb = pick(p, 'Best Budget')
          return (
            <li key={p.slug}>
              <a className="cat-card" href={rankUrl(p.slug)}>
                <b>{p.type}</b>
                <span className="blurb">{p.blurb}</span>
                {bo && <span className="cp"><i>Best Overall</i> {bo.brand} {bo.model}</span>}
                {bb && <span className="cp budget"><i>Best Budget</i> {bb.brand} {bb.model}</span>}
                {n >= 0 && <span className={n ? 'fitn' : 'fitn none'}>{n} of {p.all.length} fit your filters</span>}
              </a>
            </li>
          )
        }
        return (
          <details key={g.id} className="cats" id={`group-${g.id}`}>
            <summary><h3>{g.label}</h3><span className="badge">{on ? `${hit.length} of ${rows.length}` : rows.length}</span></summary>
            <p className="group-sub">{g.sub}</p>
            <ul className="cat-grid">{hit.map(card)}</ul>
            {miss.length > 0 && (
              <details className="no-fit">
                <summary>{miss.length} {miss.length === 1 ? 'ranking has' : 'rankings have'} nothing that fits your filters</summary>
                <ul className="cat-grid">{miss.map(card)}</ul>
              </details>
            )}
          </details>
        )
      })}
    </section>
  )
}

/* ----------------------------------------------------- how this site works */
const W_LABEL: Record<string, string> = { rating: 'Rating', reviews: 'Review count', features: 'Features', value: 'Value' }
export function Trust() {
  const ex = pageBySlug.get('cordless-drills') ?? data.pages[0]
  const w = Object.entries(ex.weights)
  const since = new Date(Date.parse(data.captured) - 6 * 864e5).toISOString().slice(0, 10)
  const audited = data.pages.filter((p) => p.audited && p.audited >= since).length
  return (
    <section id="trust" aria-labelledby="trust-h">
      <div className="sec-h"><h2 id="trust-h">How this site works</h2></div>
      <div className="trust-grid">
        <div className="trust score-card">
          <h3>How we score</h3>
          <p>Every ranking publishes its weights. {ex.type}:</p>
          <div className="bar" role="img" aria-label={w.map(([k, v]) => `${W_LABEL[k] ?? k} ${Math.round(v * 100)}%`).join(', ')}>
            {w.map(([k, v], i) => <span key={k} style={{ width: `${v * 100}%` }} className={`w${i + 1}`}>{Math.round(v * 100)}%</span>)}
          </div>
          {/* Names sit under the bar: inside it they get cut off in a narrow card (ThemisReviews lesson). */}
          <p className="bar-key" aria-hidden="true">{w.map(([k], i) => <span key={k}><i className={`w${i + 1}`} />{W_LABEL[k] ?? k}</span>)}</p>
          <a className="link" href={`${SITE}about.html`}>Read the full method →</a>
        </div>
        <div className="trust">
          <h3>Just audited</h3>
          <p className="big">{audited}</p>
          <p>rankings fully re-checked between {fmtDate(since)} and {fmtDate(data.captured)}.</p>
          <ul className="updates mini">
            {updates.slice(0, 3).map((u, i) => (
              <li key={i}><a href={rankUrl(u.page.slug)}><span>{u.note}</span><small>{u.page.type} · {fmtDate(u.date)}</small></a></li>
            ))}
          </ul>
        </div>
        <div className="trust">
          <h3>Track prices</h3>
          <p>Every price we've logged, with monthly reports on what went up and down.</p>
          <a className="link" href={`${SITE}price-tracker.html`}>Open the price tracker →</a>
        </div>
        <div className="trust">
          <h3>All our data</h3>
          <p>Every ranking in one CSV: prices, ratings, review counts, scores and specs, with dates. Free to use.</p>
          <a className="link" href={`${SITE}toolboxtop10-data.csv`}>Download the CSV ⇩</a>
        </div>
      </div>
    </section>
  )
}

/* ---------------------------------------------------- request a missing tool */
export function RequestBox() {
  const [open, setOpen] = useState(false)
  const [text, setText] = useState('')
  const [email, setEmail] = useState('')
  const [sent, setSent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')
  const [bad, setBad] = useState<'' | 'request' | 'email'>('')
  const [hp, setHp] = useState('')
  const t0 = useRef(0)
  const ta = useRef<HTMLTextAreaElement>(null)
  const em$ = useRef<HTMLInputElement>(null)
  const box = useRef<HTMLDivElement>(null)
  const done = useRef<HTMLButtonElement>(null)
  useModal(open, () => setOpen(false), box, '.req-card button')
  useEffect(() => { if (sent) done.current?.focus() }, [sent])
  // Say what's wrong, mark the field and move focus to it.
  const fail = (field: 'request' | 'email', text: string) => { setMsg(text); setBad(field); (field === 'email' ? em$ : ta).current?.focus() }
  const start = (prefill?: string) => { if (prefill !== undefined) setText(prefill); setSent(false); setMsg(''); setBad(''); t0.current = Date.now(); setOpen(true); setTimeout(() => ta.current?.focus(), 20) }
  // Same endpoint, payload and checks as the live home page's request form.
  const submit = async () => {
    const r = text.trim(), em = email.trim()
    if (!r) return fail('request', 'Tell us what you’d like added.')
    if (r.length > 500) return fail('request', 'Keep it under 500 characters.')
    if (!/^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/.test(em)) return fail('email', 'Enter a valid email address, like you@example.com.')
    setBusy(true); setMsg(''); setBad('')
    try {
      const res = await fetch(REQUEST_ENDPOINT, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request: r, email: em, website: hp, elapsed: Date.now() - t0.current, page: location.pathname }) })
      const j = await res.json().catch(() => ({}))
      if (res.ok && j.ok) { setSent(true); setText(''); setEmail('') }
      else setMsg(j.error || 'Couldn’t send that. Try again in a few minutes.')
    } catch { setMsg('Couldn’t send that. Check your connection and try again.') }
    setBusy(false)
  }
  useEffect(() => {
    const h = (e: Event) => start((e as CustomEvent<string>).detail ?? '')
    window.addEventListener('tbt:request', h)
    return () => window.removeEventListener('tbt:request', h)
  }, [])
  return (
    <section className="request" aria-labelledby="req-h">
      <div className="req-card">
        <div>
          <h2 id="req-h">Missing a tool or a brand?</h2>
          <p>Tell us what you'd like ranked and we'll email you when it's added.</p>
        </div>
        <button className="btn ghost" onClick={() => start()}>Request it</button>
      </div>
      {open && (
        <div className="palette-bg" onClick={() => setOpen(false)}>
          <div ref={box} className="quiz-modal req-modal" role="dialog" aria-modal="true" aria-labelledby="req-dh" onClick={(e) => e.stopPropagation()}>
          <form className="req-form" noValidate onSubmit={(e) => { e.preventDefault(); if (!busy) submit() }}>
            <div className="qm-head"><h2 id="req-dh">What should we rank?</h2><button type="button" className="icon-btn" aria-label="Close" onClick={() => setOpen(false)}>✕</button></div>
            {sent ? (
              <p className="qm-body" role="status">Thanks, got it. We'll email you when it's added.</p>
            ) : (
              <div className="qm-body req-fields">
                <label>Your request<textarea ref={ta} required aria-invalid={bad === 'request'} aria-describedby={bad === 'request' ? 'req-msg' : undefined} maxLength={500} value={text} onChange={(e) => setText(e.target.value)} placeholder="A tool, brand or battery platform you couldn't find here" /></label>
                <small className="muted">{text.length}/500</small>
                <label>Your email, so we can tell you when it's added<input ref={em$} type="email" required aria-invalid={bad === 'email'} aria-describedby={bad === 'email' ? 'req-use req-msg' : 'req-use'} autoComplete="email" maxLength={254} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" /></label>
                <small className="muted" id="req-use">We only use it to email you about this request. No newsletter. See our <a className="inline-link" href={`${SITE}privacy.html#request-form`}>privacy policy</a>.</small>
                <input type="text" name="website" tabIndex={-1} autoComplete="off" className="hp" aria-hidden="true" value={hp} onChange={(e) => setHp(e.target.value)} />
                <p className="req-msg" id="req-msg" role="status" aria-live="polite">{msg}</p>
              </div>
            )}
            <div className="qm-foot">
              <button ref={done} type="button" className="btn ghost" onClick={() => setOpen(false)}>{sent ? 'Close' : 'Cancel'}</button>
              {!sent && <button className="btn" disabled={busy}>{busy ? 'Sending…' : 'Send request'}</button>}
            </div>
          </form>
          </div>
        </div>
      )}
    </section>
  )
}

/* ------------------------------------------------------------------ footer */
export function Footer() {
  const links: [string, string][] = [
    ['about.html', 'About & how we rank'], ['disclosure.html', 'Affiliate disclosure'], ['privacy.html', 'Privacy'], ['terms.html', 'Terms'],
    ['price-tracker.html', 'Price tracker'], [`mailto:${siteLive.email}`, 'Contact'],
  ]
  return (
    <footer className="foot">
      <div className="foot-grid">
        <div>
          <b className="foot-brand">ToolboxTop10</b>
          <p>{siteLive.tagline}</p>
        </div>
        <nav aria-label="Footer">
          {links.map(([href, t]) => <a key={href} href={href.startsWith('mailto:') ? href : SITE + href}>{t}</a>)}
          {siteLive.storefront && <a href={siteLive.storefront} {...ext}>Our Amazon storefront</a>}
          {(siteLive.socials ?? []).map((s) => <a key={s.href} href={s.href} {...ext}>{s.text}</a>)}
        </nav>
        <div className="csv">
          <b>Run your own analysis</b>
          <p>Every ranking in one file: prices, ratings, review counts, scores and specs as of the date shown. Free to use.</p>
          <a className="link" href={`${SITE}toolboxtop10-data.csv`}>Download the CSV ⇩</a>
        </div>
      </div>
      <p><b>Affiliate disclosure.</b> {ASSOCIATE} ToolboxTop10 is reader-supported: when you buy through links on this site we may earn an Amazon Associates commission, at no extra cost to you. Prices and ratings come from Amazon and change over time.</p>
      <p className="muted small">Last updated on {fmtDate(siteLive.updated)}. Rankings and prices are updated several times a week and can change as new data comes in. Not affiliated with Amazon or any manufacturer.</p>
    </footer>
  )
}
