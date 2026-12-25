"""Wording of the privacy policy and terms of use.

The same file lives in the ThemisReviews and ToolboxTop10 repos; keep them in sync.
Everything here has to match what the site really does. If you add a form, an analytics tool, an embed,
a font or a script from another company, or anything saved in the visitor's browser, update privacy()
and bump the date. Request retention (RETENTION_DAYS) is enforced by the site-requests Worker.
"""
import html

PRIVACY_UPDATED = "2026-12-25"
TERMS_UPDATED = "2026-12-21"
RETENTION_DAYS = 90


def privacy(brand, email, saved_choice, disclosure_html):
    """saved_choice: what the home page remembers, e.g. "the smart home system you picked"."""
    b, m = html.escape(brand), html.escape(email)
    return f"""
    <p>{b} has no accounts, no comments and no newsletter. The only personal information we ask for is
    the email address on the request form, and using that form is optional.</p>

    <h2 id="request-form">The request form</h2>
    <p>The form on the home page asks what you'd like us to add and for your email address. We use them to
    look at your request and to email you about it, for example when it's added. We don't put you on a
    mailing list.</p>
    <p>These services handle a request for us:</p>
    <ul>
      <li>Cloudflare receives the form and stores the request.</li>
      <li>Resend delivers the emails, both to us and to you.</li>
      <li>Google hosts the mailbox where we read them.</li>
      <li>Home Assistant sends an alert about the request to our phone.</li>
      <li>Anthropic's Claude, an AI tool, reads the text of the request to help us plan the work. We don't
      include your email address, so please don't put personal details in the request itself.</li>
    </ul>
    <p>The form also uses your IP address to limit how many requests one connection can send. That count
    is erased within about two hours of the last request or block. Cloudflare may keep its own short-term
    technical logs.</p>
    <p>Stored requests, including the email address, are deleted automatically {RETENTION_DAYS} days after the
    last activity on them. The notification email stays in our mailbox until we delete it. Ask us at any
    time and we'll delete both.</p>

    <h2 id="cookies">Cookies and browser storage</h2>
    <p>We don't set cookies, so there's no cookie banner. If you choose a filter on the home page, your
    browser remembers {html.escape(saved_choice)} so it's still set next time. That choice stays in your
    browser and is never sent to us. Clearing this site's data in your browser removes it.</p>

    <h2>Analytics</h2>
    <p>We use Cloudflare Web Analytics in some places to count page views. It doesn't set cookies. We see
    totals such as page views, referring sites, browsers and countries, not individual visitors. Where it
    runs, Cloudflare receives your IP address and details of the page you're viewing.</p>
    <p>We don't load it for visitors who appear to be in California, the European Economic Area, the UK or
    Switzerland, or when we can't tell where a visitor is. To check, each page asks a small Cloudflare
    service that works out your rough location from your IP address and answers yes or no. We don't store
    your IP address or location from that check. Location by IP address can be wrong, for example if you
    use a VPN.</p>

    <h2>Hosting</h2>
    <p>The site is hosted on GitHub Pages. Like any web host, GitHub records technical details of each
    request, including IP addresses, for security and operations. GitHub's privacy statement covers that
    data.</p>

    <h2>Amazon links and images</h2>
    <p>Product images load from Amazon's image servers, so Amazon receives your IP address and browser
    details when a page shows them. When you click a link to Amazon you leave this site, and Amazon may set
    its own cookies, including one that tells it the visit came from {b} so it can pay us a commission.
    Amazon's privacy notice covers that data. We see order totals and items, never who bought them.
    {disclosure_html}</p>

    <h2>If you email us</h2>
    <p>We use your address and message to reply. We don't add you to any list.</p>

    <h2>Selling or sharing data</h2>
    <p>We don't sell personal information or share it for advertising. Only the services listed on this
    page handle it for us. Because we don't track you across other sites, the site works the same way
    whether or not your browser sends a Do Not Track or Global Privacy Control signal.</p>

    <h2>Your choices</h2>
    <p>You can ask for a copy of what we hold about you, ask us to correct it, or ask us to delete it.
    Email <a href="mailto:{m}">{m}</a> from the address you used on the form.</p>
    <p>If you're in the UK or the European Economic Area: we use request form details because you asked us
    to act on your request, and IP addresses because we have a legitimate interest in stopping abuse of the
    form and in checking where analytics should stay off. The services above may process data in the United States. You can object to our use of your
    data, and you can complain to your local data protection authority.</p>

    <h2>Children</h2>
    <p>The site isn't aimed at children under 13 and we don't knowingly collect anything from them.</p>

    <h2>Changes and contact</h2>
    <p>If this policy changes, we'll post the new version here and update the date below. Questions go to
    <a href="mailto:{m}">{m}</a>.</p>"""


def terms(brand, email, method_url, safety):
    """safety: one plain sentence about the kind of products this site covers."""
    b, m = html.escape(brand), html.escape(email)
    return f"""
    <p>These terms cover your use of {b}. By using the site you agree to them. If you don't agree, please
    don't use the site.</p>

    <h2>What the site is</h2>
    <p>{b} ranks products using public listing data such as star ratings, review counts, prices and listed
    features. The rankings are our opinion, worked out with the method on
    <a href="{html.escape(method_url)}">How we rank</a>. They aren't professional advice.</p>

    <h2>Prices and availability</h2>
    <p>Prices, ratings and stock come from Amazon and change often. The price and terms shown on Amazon when
    you buy are the ones that apply. Check the listing before you order.</p>

    <h2>Buying a product</h2>
    <p>We don't sell anything. Your purchase is between you and the seller, including shipping, returns and
    warranties.</p>

    <h2>Affiliate links</h2>
    <p>As an Amazon Associate, {b} earns from qualifying purchases. Links to products on Amazon are
    affiliate links. You pay the same price either way.</p>

    <h2>Using products safely</h2>
    <p>{html.escape(safety)}</p>

    <h2>Our content and data</h2>
    <p>You can link to any page, quote short passages with credit, and use the CSV downloads for free.
    Please don't republish whole pages as your own. Product names, logos and images belong to their
    owners.</p>

    <h2>Requests you send us</h2>
    <p>If you use the request form, we may use your suggestion on the site without owing you anything. Don't
    send anything confidential, unlawful or automated. The <a href="privacy.html">privacy policy</a>
    explains how we handle your email address.</p>

    <h2>No guarantees</h2>
    <p>We work to keep the site accurate, but we provide it as is and can't promise that everything is
    complete, current or free of errors. As far as the law allows, we aren't responsible for losses that
    come from using the site or from products you buy after visiting it. Nothing here limits rights that
    the law doesn't let us limit.</p>

    <h2>Other sites</h2>
    <p>We link to sites we don't control and aren't responsible for what's on them.</p>

    <h2>Changes and contact</h2>
    <p>We may update these terms. The date below shows the latest version. Questions go to
    <a href="mailto:{m}">{m}</a>.</p>"""
