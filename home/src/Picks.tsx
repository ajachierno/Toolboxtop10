import { useMemo } from 'react'
import { pageBySlug, money, fmtDate, rankUrl, fits, filtered, AMAZON_PRICE_NOTE, type Filters, type Page, type Product } from './data'
import { POPULAR, ALL_SORTED } from './Router'

const TIERS = ['Best Overall', 'Best Budget', 'Money No Object']

/** The ranking pages' price-history line, so "is this a good price?" has an answer on every card. */
function histLine(p: Product) {
  if (!p.hist) return null
  const [n, since, low] = p.hist
  return low ? `Lowest price in our ${n} checks since ${fmtDate(since)}` : `${n} price checks since ${fmtDate(since)}`
}

function ProductCell({ p, page }: { p: Product; page: Page }) {
  const rank = page.all.indexOf(p) + 1
  const h = histLine(p)
  return (
    <a className="tier" href={rankUrl(page.slug, p.asin)}>
      <span className="tier-rank">#{rank} of {page.all.length}</span>
      {p.award && <span className={`tier-award${p.award === 'Best Budget' ? ' budget' : ''}`}>{p.award}</span>}
      <span className="tier-img"><img src={p.image} alt={`${p.brand} ${p.model}`} loading="lazy" /></span>
      <b>{p.brand} {p.model}</b>
      {p.plat && <span className="compat">Runs on {p.plat}{p.kit === true ? ', battery and charger included' : p.kit === false ? ', tool only' : ''}</span>}
      <span className="proof"><span aria-hidden="true">★</span> {p.rating.toFixed(1)} from {p.reviews.toLocaleString()} Amazon reviews</span>
      {p.bought && <span className="bought">{p.bought.replace('/mo', ' bought last month')} on Amazon</span>}
      <span className="tier-score">Score {p.score} / 100</span>
      <strong className="tier-price">{money(p.price)}</strong>
      <span className="asof">Amazon price, {fmtDate(p.pdate)}</span>
      {h && <span className={p.hist![2] ? 'hist low' : 'hist'}>{h}</span>}
    </a>
  )
}

export function PicksByType({ f, type, setType }: { f: Filters; type: string; setType: (t: string) => void }) {
  const shown = type || POPULAR[0]
  const page = pageBySlug.get(shown)!
  const fit = useMemo(() => page.all.filter((x) => fits(x, page, f)), [page, f])
  // No filter: the award winners, in rank order. With a filter: every match when 3 or fewer fit, else the top 3.
  const cells = filtered(f) ? fit.slice(0, 3) : page.all.filter((x) => x.award && TIERS.includes(x.award))
  const hidden = filtered(f) ? fit.length - cells.length : 0

  return (
    <section id="picks" aria-labelledby="picks-h">
      <div className="sec-h"><h2 id="picks-h">Award picks</h2></div>
      <div className="picks-pick">
        <select aria-label="Tool" value={shown} onChange={(e) => e.target.value && setType(e.target.value)}>
          {ALL_SORTED.map((p) => <option key={p.slug} value={p.slug}>{p.type}</option>)}
        </select>
        <p className="chips-label" id="picks-common">Common categories</p>
        <div className="type-chips" role="tablist" aria-labelledby="picks-common">
          {POPULAR.map((s) => (
            <button key={s} role="tab" aria-selected={shown === s} className={shown === s ? 'chip sm on' : 'chip sm'} onClick={() => setType(s)}>{pageBySlug.get(s)!.type}</button>
          ))}
        </div>
      </div>
      <div className="type-blocks">
        <article className="type-block">
          <header>
            <h3>{page.type}</h3>
            <small>{filtered(f) ? `${fit.length} of ${page.all.length} fit your filters${cells.length ? `, best ${cells.length} shown` : ''}` : `Award winners out of ${page.all.length} ranked`}</small>
          </header>
          {cells.length === 0 ? (
            <p className="muted small">None of the {page.all.length} ranked {page.type.toLowerCase()} fit your filters.</p>
          ) : (
            <div className="tiers">
              {cells.map((p) => <ProductCell key={p.asin} p={p} page={page} />)}
            </div>
          )}
          <a className="link" href={rankUrl(page.slug)}>See all {page.all.length} ranked {page.type.toLowerCase()}{hidden > 0 ? ` (${hidden} more fit)` : ''} →</a>
        </article>
      </div>
      <p className="price-note">{AMAZON_PRICE_NOTE}</p>
    </section>
  )
}
