import raw from './data/tbt.json'
import live from './data/site-live.json'

export type Product = {
  asin: string
  brand: string
  model: string
  price: number
  score: number
  rating: number
  reviews: number
  bought: string | null
  award: string | null
  /** Battery platform (cordless rankings only), from build.py's battery_platform(). */
  plat: string | null
  /** Battery and charger in the box (cordless only); null when it doesn't apply. */
  kit: boolean | null
  image: string
  /** This listing's own price check date (build.py price_date()). */
  pdate: string
  /** [checks logged, first check date, current price is the strict lowest logged], or null under 3 checks. */
  hist: [number, string, boolean] | null
}

export type Page = {
  slug: string
  type: string
  blurb: string
  group: string
  title: string
  captured: string | null
  audited: string | null
  weights: Record<string, number>
  cordless: boolean
  change: { date: string; note: string } | null
  all: Product[]
}

/** held/days: days the usual price held out of the covered days in the window (day-weighted, see snapshot_tbt.py). */
export type Drop = { asin: string; page: string; was: number; now: number; pct: number; date: string; rank: number; of: number; held: number; days: number; lowest: boolean; since: string }
export type Hub = { slug: string; brand: string; button: string | null; ink: string | null; platforms: string[] }

type Packed = {
  row: string[]
  captured: string
  distinct: number
  groups: { id: string; label: string; sub: string }[]
  platforms: string[]
  pages: (Omit<Page, 'all'> & { all: unknown[][] })[]
  drops: Drop[]
  drop_window: { from: string; to: string }
  hubs: Hub[]
  major_brands: string[]
}

// Amazon image ids only; 300 px covers the largest thumbnail on a 2x screen.
const img = (v: string) => (v && !v.includes('/') ? `https://m.media-amazon.com/images/I/${v}._AC_SL300_.jpg` : v)

const src = raw as unknown as Packed
// snapshot_tbt.py packs each product as a short array in the order of src.row; plat is an index into platforms.
const pages: Page[] = src.pages.map((pg) => ({
  ...pg,
  all: pg.all.map((r) => {
    const o = Object.fromEntries(src.row.map((k, i) => [k, r[i]])) as Record<string, unknown>
    return { ...o, plat: (o.plat as number) >= 0 ? src.platforms[o.plat as number] : null, image: img(o.image as string) } as Product
  }),
}))

export const data = { ...src, pages }
export const SITE = 'https://toolboxtop10.com/'
export const GROUPS = src.groups
export const PLATFORMS = src.platforms
export const pageBySlug = new Map(pages.map((p) => [p.slug, p]))
export const productBy = new Map<string, { p: Product; page: Page }>()
for (const page of pages) for (const p of page.all) if (!productBy.has(p.asin)) productBy.set(p.asin, { p, page })

export const money = (n: number) => n.toLocaleString('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 2 })
export const fmtDate = (iso: string) => new Date(iso + 'T12:00:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
export const rankUrl = (slug: string, asin?: string) => `${SITE}${slug}.html${asin ? '#' + asin : ''}`

/** Filters a visitor can set. Platform and kit only apply to cordless rankings; everything else ignores them. */
export type Filters = { plat: string; kit: boolean; max: number }
export const NO_FILTERS: Filters = { plat: '', kit: false, max: 0 }
export function fits(p: Product, page: Page, f: Filters) {
  if (f.max && p.price > f.max) return false
  if (!page.cordless) return true
  if (f.plat && p.plat !== f.plat) return false
  if (f.kit && p.kit !== true) return false
  return true
}
export const filtered = (f: Filters) => !!(f.plat || f.kit || f.max)
/** Short brand name for a platform ("DEWALT 20V MAX" -> "DEWALT"). */
export const platBrand = (plat: string) => plat.split(' ')[0]

/** Site data written by snapshot_tbt.py: holiday windows, header themes, Best of reveal, request endpoint. */
type StripItem = { slug: string; label: string; holiday: boolean; from: string | null; until: string | null; theme: string | null; phase: { from: string; label: string; theme: string } | null }
type HolWindow = { from: string; until: string; theme: string; note: string }
type SiteLive = { built: string; updated: string; request_endpoint: string; tagline: string; description: string; storefront: string; email: string; socials?: { text: string; href: string }[]
  strip: StripItem[]; hol: HolWindow[]; hol_colors: Record<string, string[]>; best_of: { slug: string; reveal: string } }
export const siteLive = live as unknown as SiteLive

/** 'YYYY-MM-DD' or 'YYYY-MM-DDTHH:MM' as local time, the same rule build.py's REVEAL_JS uses. */
export function localDate(s: string) {
  const p = s.split(/[-T:]/).map(Number)
  return new Date(p[0], p[1] - 1, p[2], p[3] || 0, p[4] || 0)
}
export const inWindow = (now: Date, from: string | null, until: string | null) => (!from || now >= localDate(from)) && (!until || now < localDate(until))
/** Sales calendar: holidays that ended in the last 30 days, the live one, and those opening in the next 90.
    Only a live holiday is a link; the others show dates only, so no page is reachable outside its window. */
export function salesCalendar(now: Date) {
  const day = 864e5
  const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  return siteLive.strip
    .filter((x) => x.holiday && x.from && x.until)
    .map((x) => {
      const from = localDate(x.from!), until = localDate(x.until!)
      const status = now < from ? 'soon' : now < until ? 'live' : 'past'
      const ph = x.phase && now >= localDate(x.phase.from) ? x.phase : null
      return { slug: x.slug, label: (ph?.label ?? x.label).replace(/\s*Tool Deals.*$/i, ''), status, from: x.from!,
               lastDay: iso(new Date(until.getTime() - day)), theme: ph?.theme ?? x.theme, start: from, end: until }
    })
    .filter((c) => (c.status === 'past' ? now.getTime() - c.end.getTime() < 30 * day : c.status === 'live' || c.start.getTime() - now.getTime() < 90 * day))
    .sort((a, b) => a.start.getTime() - b.start.getTime())
}
/** Gift guides and holiday deal pages linked right now (holiday pages only inside their window). */
export function stripNow(now: Date) {
  return siteLive.strip.filter((x) => inWindow(now, x.from, x.until)).map((x) => {
    const ph = x.phase && now >= localDate(x.phase.from) ? x.phase : null
    return { ...x, label: ph?.label ?? x.label, theme: ph?.theme ?? x.theme }
  })
}
/** Holiday logo theme and note for the header, or null outside every window. Later-starting windows win. */
export function holNow(now: Date) {
  let a: HolWindow | null = null
  for (const w of siteLive.hol) if (inWindow(now, w.from, w.until)) a = w
  return a
}

/** Substantive change notes, newest first (routine price refreshes already filtered out by the snapshot). */
export const updates = pages.filter((p) => p.change).map((p) => ({ page: p, note: p.change!.note, date: p.change!.date })).sort((a, b) => b.date.localeCompare(a.date))

export const priceRange = (() => {
  const ds = pages.map((p) => p.captured).filter(Boolean).sort() as string[]
  return { from: ds[0], to: ds[ds.length - 1] }
})()

export const ASSOCIATE = 'As an Amazon Associate, ToolboxTop10 earns from qualifying purchases.'
export const AMAZON_PRICE_NOTE =
  'Product prices and availability are accurate as of the date/time indicated and are subject to change. Any price and availability information displayed on Amazon at the time of purchase will apply to the purchase of this product.'
export const REPORT = 'https://github.com/ajachierno/Toolboxtop10/issues/new'
