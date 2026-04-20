# cua_scraper.py
# CUA (Computer Use Agent) — Execution Layer
# Responsible for browser automation and product data extraction
#
# Sites:
#   eBay (lowest price)  — browser scraping, confirmed working
#   eBay (top rated)     — same scraper, different sort, adds variety
#   Best Buy             — browser scraping with category filter + country selector fix
#
# Note on Walmart: Walmart uses Incapsula enterprise bot protection
# ("Press & Hold" captcha) on both HTML pages and API endpoints when
# accessed from non-US IPs. This cannot be bypassed with Playwright.
# Recommended production fix: use Walmart's official Partner API
# (requires a partner account at developer.walmart.com).

import os
import asyncio
import random
from playwright.async_api import async_playwright


SUPPORTED_SITES = ["ebay", "bestbuy", "amazon", "walmart"]

CURRENCY_SITE_MAP = {
    "USD": ["ebay", "bestbuy", "amazon", "walmart"],
    "INR": ["amazon"],
    "EUR": ["ebay", "amazon"],
    "GBP": ["ebay", "amazon"],
}


def normalize_currency(currency: str | None) -> str:
    code = (currency or "USD").strip().upper()
    return code if code in CURRENCY_SITE_MAP else "USD"


def sites_for_currency(currency: str | None) -> list[str]:
    return CURRENCY_SITE_MAP[normalize_currency(currency)]

# ── Constants ──────────────────────────────────────────────────────────────────

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) "
    "Gecko/20100101 Firefox/125.0",
]

# Best Buy category IDs for common product types
# Using the category ID makes results far more relevant
BESTBUY_CATEGORIES = {
    "smartphone":  "cat09000",   # Cell Phones
    "phone":       "cat09000",
    "laptop":      "abcat0502000",  # Laptops & Computers
    "tablet":      "pcmcat1575399559049",  # Tablets
    "headphones":  "abcat0204000",
    "tv":          "abcat0101000",
    "camera":      "abcat0400000",
}


# ── Browser Setup ──────────────────────────────────────────────────────────────

async def get_stealth_page(playwright):
    """
    Launch Chromium with anti-bot-detection settings.
    headless=False: visible browser — easier to debug, harder to detect.
    """
    browser = await playwright.chromium.launch(
        headless=False,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
        ]
    )
    context = await browser.new_context(
        user_agent=random.choice(USER_AGENTS),
        viewport={"width": 1280, "height": 800},
        locale="en-US",
        timezone_id="America/New_York",
        extra_http_headers={
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
    )
    await context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
        Object.defineProperty(navigator, 'plugins',   { get: () => [1, 2, 3] });
        Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
        window.chrome = { runtime: {} };
    """)
    page = await context.new_page()
    return browser, page


# ── Helpers ────────────────────────────────────────────────────────────────────

async def human_delay(min_ms: int = 800, max_ms: int = 2000):
    """Random delay to mimic human browsing pace and avoid rate limiting."""
    await asyncio.sleep(random.uniform(min_ms / 1000, max_ms / 1000))


def build_products(raw_items: list, site: str, max_results: int) -> list:
    """
    Converts raw JS-extracted dicts into structured product records
    with consistent field names used across the whole pipeline.
    """
    products = []
    for item in raw_items[:max_results]:
        name = item.get("title", "").replace("\n", " ").strip()
        if not name:
            continue
        products.append({
            "site":      site,
            "name":      name,
            "price":     item.get("price"),
            "rating":    item.get("rating"),
            "condition": item.get("condition", "Not specified"),
            "specs":     "",
            "shipping":  item.get("shipping", "See listing"),
            "url":       item.get("url", "")
        })
    return products


# ── eBay Scraper ───────────────────────────────────────────────────────────────

async def scrape_ebay(
    query: str,
    max_results: int = 5,
    sort: str = "15",
    label: str = "eBay"
) -> list:
    """
    Scrapes eBay search results for a given product query.

    Args:
        query:       product search string
        max_results: max products to return
        sort:        eBay sort code — "15" = price+shipping low, "25" = best match
        label:       display name used in print statements

    Key decisions:
    - domcontentloaded avoids networkidle timeout on eBay lazy ad content.
    - Waits for .srp-river-results li (confirmed working selector).
    - Broad <li> scanner is resilient to eBay CSS class name changes.
    - JS evaluation runs inside the live browser DOM — most reliable approach.
    - Note: \\ inside JS strings passed via page.evaluate() requires double escaping.
    """
    products = []
    os.makedirs("data", exist_ok=True)

    async with async_playwright() as p:
        browser, page = await get_stealth_page(p)

        try:
            search_url = (
                f"https://www.ebay.com/sch/i.html"
                f"?_nkw={query.replace(' ', '+')}"
                f"&_sop={sort}"
                f"&LH_BIN=1"
            )

            print(f"   [{label}] Navigating...")
            await page.goto(search_url, timeout=30000, wait_until="domcontentloaded")
            await page.wait_for_selector(".srp-river-results li", timeout=15000)
            await page.evaluate("window.scrollBy(0, 600)")
            await human_delay(2000, 3000)
            await page.screenshot(path=f"data/debug_{label.lower().replace(' ', '_')}.png")

            # JS runs inside the live browser — no serialization issues
            # Note: regex special chars need \\\\ inside Python triple-quoted JS strings
            raw_items = await page.evaluate(r"""() => {
                const items = [];
                const allLis = document.querySelectorAll('li');

                allLis.forEach(li => {
                    const text = li.innerText || '';
                    if (!text.includes('$') || text.length < 20) return;
                    if (li.querySelectorAll('li').length > 0) return;

                    const titleEl = li.querySelector(
                        'h3, [class*="title"], [class*="Title"]'
                    );
                    const title = titleEl
                        ? titleEl.innerText.trim()
                        : li.innerText.split('\n')[0].trim();

                    if (!title || title.length < 5) return;
                    if (title.toLowerCase().includes('shop on ebay')) return;

                    const priceMatch = text.match(/\$([\d]+(?:\.[\d]+)?)/);
                    const price = priceMatch ? parseFloat(priceMatch[1]) : null;
                    if (!price) return;

                    const condMatch = text.match(
                        /(Pre-Owned|New|Refurbished|Open Box|Used)/i
                    );
                    const condition = condMatch ? condMatch[1] : 'Not specified';

                    const shipMatch = text.match(
                        /(Free shipping|\+?\$[\d.]+ shipping)/i
                    );
                    const shipping = shipMatch ? shipMatch[1] : 'See listing';

                    const linkEl = li.querySelector('a[href*="ebay.com/itm"]');
                    const url = linkEl ? linkEl.href : null;

                    const ratingEl = li.querySelector('.s-item__seller-info-text');
                    let rating = null;
                    if (ratingEl) {
                        const m = ratingEl.innerText.match(/([\d]+\.?[\d]*)\s*%/);
                        if (m) rating = parseFloat(m[1]);
                    }

                    items.push({ title, price, condition, shipping, url, rating });
                });

                return items;
            }""")

            print(f"   [{label}] Found {len(raw_items)} items")
            products = build_products(raw_items, label, max_results)

        except Exception as e:
            print(f"   [{label}] ⚠ Error: {e}")
            try:
                await page.screenshot(
                    path=f"data/error_{label.lower().replace(' ', '_')}.png"
                )
            except Exception:
                pass

        finally:
            await browser.close()

    return products


# ── Best Buy Scraper ───────────────────────────────────────────────────────────

async def scrape_bestbuy(query: str, max_results: int = 5) -> list:
    """
    Scrapes Best Buy search results.

    Challenges:
    1. 'Choose a country' popup on first visit (non-US IP detection).
    2. Search returns accessories unless we filter by category.

    Fix strategy:
    1. Navigate to bestbuy.com/site/searchpage.jsp with a category ID
       so results are scoped to the right product type.
    2. Detect the country popup and click 'United States' if present.
    3. Navigate to search if redirected away.
    4. Extract using li.sku-item (Best Buy's confirmed product card selector).
    """
    products = []
    os.makedirs("data", exist_ok=True)

    async with async_playwright() as p:
        browser, page = await get_stealth_page(p)

        try:
            # Look up category ID for this product type
            # Falls back to no category filter if product type not in map
            product_keyword = query.split()[0].lower()
            category_id = BESTBUY_CATEGORIES.get(product_keyword, "")
            cat_param = f"&cp={category_id}" if category_id else ""

            search_url = (
                f"https://www.bestbuy.com/site/searchpage.jsp"
                f"?st={query.replace(' ', '+')}"
                f"&sort=pricelow"
                f"{cat_param}"
            )

            print(f"   [Best Buy] Navigating...")
            if category_id:
                print(f"   [Best Buy] Category filter: {category_id} ({product_keyword})")

            await page.goto(search_url, timeout=30000, wait_until="domcontentloaded")
            await human_delay(2000, 3000)

            # Detect country popup
            current_url = page.url
            page_text = await page.evaluate("() => document.body.innerText")

            if "Choose a country" in page_text:
                print("   [Best Buy] Country popup — clicking United States...")
                try:
                    # The US flag is an <a> tag — click it directly
                    await page.get_by_text("United States", exact=False).first.click()
                    await human_delay(2000, 3000)
                    await page.wait_for_load_state("domcontentloaded")

                    # After clicking, we get redirected to bestbuy.com home
                    # Navigate back to our search URL
                    if "searchpage" not in page.url:
                        print("   [Best Buy] Redirected — going back to search...")
                        await page.goto(
                            search_url, timeout=30000, wait_until="domcontentloaded"
                        )
                        await human_delay(2000, 3000)

                except Exception as click_err:
                    print(f"   [Best Buy] Popup click failed: {click_err}")

            await page.evaluate("window.scrollBy(0, 600)")
            await human_delay(1500, 2000)
            await page.screenshot(path="data/debug_bestbuy.png")

            raw_items = await page.evaluate(r"""() => {
                const items = [];

                // li.sku-item is Best Buy's confirmed product card selector
                let cards = Array.from(
                    document.querySelectorAll('li.sku-item, [data-sku-id], li[class*="sku"]')
                );

                // Fallback: broad scan if selector returns nothing
                if (cards.length === 0) {
                    cards = Array.from(document.querySelectorAll('li, article'));
                }

                cards.forEach(el => {
                    const text = el.innerText || '';
                    if (!text.includes('$') || text.length < 20) return;
                    if (el.querySelectorAll('li').length > 2) return;

                    // Title — sku-header is the most reliable Best Buy selector
                    const titleEl = el.querySelector(
                        '.sku-header a, [class*="sku-title"] a, h4, h3'
                    );
                    const title = titleEl
                        ? titleEl.innerText.trim()
                        : el.innerText.split('\n')[0].trim();

                    if (!title || title.length < 5) return;

                    // Price: handle comma values like $1,499.00 and avoid monthly installment prices.
                    const collectPrices = (sourceText) => {
                        if (!sourceText) return [];
                        const out = [];
                        const regex = /\$\s*([\d,]+(?:\.[\d]{2})?)/g;
                        let match;
                        while ((match = regex.exec(sourceText)) !== null) {
                            const full = match[0];
                            const n = parseFloat(match[1].replace(/,/g, ''));
                            if (!Number.isFinite(n)) continue;

                            // Skip obvious monthly installment values like "$23.05/mo"
                            const around = sourceText.slice(
                                Math.max(0, match.index - 12),
                                Math.min(sourceText.length, match.index + full.length + 12)
                            ).toLowerCase();
                            if (around.includes('/mo') || around.includes('month')) continue;

                            out.push(n);
                        }
                        return out;
                    };

                    let priceCandidates = [];
                    const offscreenNodes = el.querySelectorAll('.priceView-customer-price .sr-only, .priceView-customer-price .visually-hidden');
                    offscreenNodes.forEach(node => {
                        priceCandidates.push(...collectPrices(node.innerText || node.textContent || ''));
                    });

                    if (priceCandidates.length === 0) {
                        const priceEl = el.querySelector(
                            '.priceView-customer-price span, ' +
                            '[aria-label*="price"], ' +
                            '[class*="priceView"] span'
                        );
                        if (priceEl) {
                            priceCandidates.push(...collectPrices(priceEl.innerText || ''));
                        }
                    }

                    if (priceCandidates.length === 0) {
                        priceCandidates = collectPrices(text);
                    }

                    if (priceCandidates.length === 0) return;
                    const price = Math.max(...priceCandidates);

                    // Rating
                    const ratingEl = el.querySelector(
                        '[class*="rating"], .c-ratings-reviews'
                    );
                    let rating = null;
                    if (ratingEl) {
                        const label = ratingEl.getAttribute('aria-label') || ratingEl.innerText;
                        const m = String(label).match(/([\d]+\.?[\d]*)/);
                        if (m) rating = parseFloat(m[1]);
                    }

                    // Shipping
                    const shipEl = el.querySelector(
                        '[class*="shipping"], [class*="fulfillment"]'
                    );
                    const shipping = shipEl ? shipEl.innerText.trim() : 'See listing';

                    // URL
                    const linkEl = el.querySelector('a[href*="/site/"]');
                    const url = linkEl
                        ? 'https://www.bestbuy.com' + linkEl.getAttribute('href')
                        : null;

                    items.push({
                        title, price, rating,
                        shipping, condition: 'New', url
                    });
                });

                // Deduplicate by title
                const seen = new Set();
                return items.filter(item => {
                    if (seen.has(item.title)) return false;
                    seen.add(item.title);
                    return true;
                });
            }""")

            print(f"   [Best Buy] Found {len(raw_items)} items")
            products = build_products(raw_items, "Best Buy", max_results)

        except Exception as e:
            print(f"   [Best Buy] ⚠ Error: {e}")
            try:
                await page.screenshot(path="data/error_bestbuy.png")
            except Exception:
                pass

        finally:
            await browser.close()

    return products


async def scrape_amazon(query: str, max_results: int = 5, currency: str = "USD") -> list:
    """Best-effort Amazon scraper. May return no data when bot-check is shown."""
    products = []
    os.makedirs("data", exist_ok=True)

    async with async_playwright() as p:
        browser, page = await get_stealth_page(p)

        try:
            currency_code = normalize_currency(currency)
            domains = ["www.amazon.com", "www.amazon.in"]
            if currency_code == "INR":
                domains = ["www.amazon.in", "www.amazon.com"]
            raw_items = []

            for domain in domains:
                search_url = f"https://{domain}/s?k={query.replace(' ', '+')}&s=price-asc-rank"
                print(f"   [Amazon] Navigating ({domain})...")
                await page.goto(search_url, timeout=35000, wait_until="domcontentloaded")
                await human_delay(1800, 2600)

                page_text = await page.evaluate("() => document.body.innerText")
                if "Robot Check" in page_text or "Enter the characters you see" in page_text:
                    print(f"   [Amazon] Bot challenge on {domain}; trying next domain...")
                    continue

                try:
                    await page.wait_for_selector("[data-component-type='s-search-result']", timeout=12000)
                except Exception:
                    print(f"   [Amazon] Search cards not found on {domain}; trying next domain...")
                    continue

                await page.evaluate("window.scrollBy(0, 700)")
                await human_delay(1200, 1800)
                await page.screenshot(path=f"data/debug_amazon_{domain.split('.')[-1]}.png")

                raw_items = await page.evaluate(r"""() => {
                    const items = [];
                    const cards = Array.from(document.querySelectorAll("[data-component-type='s-search-result']"));

                    cards.forEach(card => {
                        const titleEl = card.querySelector("h2 a span, h2 span, a.a-link-normal .a-text-normal");
                        const title = titleEl ? titleEl.innerText.trim() : "";
                        if (!title) return;

                        let price = null;

                        const offscreen = card.querySelector(".a-price .a-offscreen");
                        if (offscreen) {
                            const txt = (offscreen.textContent || "").replace(/,/g, "");
                            const m = txt.match(/([\d]+(?:\.[\d]+)?)/);
                            if (m) price = parseFloat(m[1]);
                        }

                        if (!price) {
                            const whole = card.querySelector(".a-price .a-price-whole");
                            const frac = card.querySelector(".a-price .a-price-fraction");
                            if (whole) {
                                const w = (whole.textContent || "").replace(/[^\d]/g, "").trim();
                                const f = frac ? (frac.textContent || "00").replace(/[^\d]/g, "").trim() : "00";
                                if (w) price = parseFloat(`${w}.${f || '00'}`);
                            }
                        }

                        if (!price) {
                            const text = card.innerText || "";
                            const m = text.replace(/,/g, "").match(/(?:\$|₹|Rs\.?\s?)([\d]+(?:\.[\d]+)?)/i);
                            if (m) price = parseFloat(m[1]);
                        }

                        if (!price) return;

                        const ratingEl = card.querySelector(".a-icon-star-small .a-icon-alt, .a-icon-star .a-icon-alt");
                        let rating = null;
                        if (ratingEl) {
                            const m = (ratingEl.textContent || "").match(/([\d]+\.?[\d]*)/);
                            if (m) rating = parseFloat(m[1]);
                        }

                        const linkEl = card.querySelector("h2 a, a.a-link-normal[href*='/dp/'], a.a-link-normal[href*='/gp/product/']");
                        const href = linkEl ? linkEl.getAttribute("href") : "";
                        const origin = window.location.origin;
                        const url = href ? (href.startsWith('http') ? href : origin + href) : null;

                        const shippingEl = card.querySelector("[class*='delivery'], [class*='shipping'], [data-cy='delivery-recipe']");
                        const shipping = shippingEl ? (shippingEl.textContent || "").trim() : "See listing";

                        items.push({
                            title,
                            price,
                            rating,
                            shipping,
                            condition: 'Not specified',
                            specs: '',
                            url
                        });
                    });

                    return items;
                }""")

                if len(raw_items) > 0:
                    break

            if len(raw_items) == 0:
                await page.screenshot(path="data/error_amazon_botcheck.png")

            print(f"   [Amazon] Found {len(raw_items)} items")
            products = build_products(raw_items, "Amazon", max_results)

        except Exception as e:
            print(f"   [Amazon] ⚠ Error: {e}")
            try:
                await page.screenshot(path="data/error_amazon.png")
            except Exception:
                pass

        finally:
            await browser.close()

    return products


async def scrape_walmart(query: str, max_results: int = 5) -> list:
    """Best-effort Walmart scraper with retry selectors/URLs."""
    products = []
    os.makedirs("data", exist_ok=True)

    async with async_playwright() as p:
        browser, page = await get_stealth_page(p)

        try:
            search_urls = [
                f"https://www.walmart.com/search?q={query.replace(' ', '+')}",
                f"https://www.walmart.com/search?query={query.replace(' ', '+')}",
            ]
            raw_items = []

            for idx, search_url in enumerate(search_urls):
                print(f"   [Walmart] Navigating... (attempt {idx + 1})")
                await page.goto(search_url, timeout=35000, wait_until="domcontentloaded")
                await human_delay(1800, 2600)

                page_text = await page.evaluate("() => document.body.innerText")
                if "Press & Hold" in page_text or "verify you are a human" in page_text.lower():
                    print("   [Walmart] Bot challenge detected; trying alternate route...")
                    continue

                selectors = [
                    "[data-item-id]",
                    "[data-testid='list-view']",
                    "[data-automation-id='product-title']",
                    "a[href*='/ip/']",
                ]
                found_selector = None
                for sel in selectors:
                    try:
                        await page.wait_for_selector(sel, timeout=5000)
                        found_selector = sel
                        break
                    except Exception:
                        continue

                if not found_selector:
                    continue

                await page.evaluate("window.scrollBy(0, 900)")
                await human_delay(1200, 1800)
                await page.screenshot(path=f"data/debug_walmart_{idx + 1}.png")

                raw_items = await page.evaluate(r"""() => {
                    const items = [];
                    const cards = Array.from(document.querySelectorAll(
                        "[data-item-id], [data-testid='list-view'] [data-type='items'] > div, [data-testid='list-view'] > div, article"
                    ));

                    cards.forEach(card => {
                        const titleEl = card.querySelector("[data-automation-id='product-title'], h3, h2, a span");
                        const title = titleEl ? titleEl.textContent.trim() : "";
                        if (!title || title.length < 3) return;

                        const text = card.innerText || '';
                        const priceMatch = text.match(/\$([\d,]+(?:\.[\d]{2})?)/);
                        const price = priceMatch ? parseFloat(priceMatch[1].replace(/,/g, '')) : null;
                        if (!price) return;

                        const ratingMatch = text.match(/([\d]+\.?[\d]*)\s*out of\s*5/i);
                        const rating = ratingMatch ? parseFloat(ratingMatch[1]) : null;

                        const shippingMatch = text.match(/(Free shipping|shipping.*|delivery.*)/i);
                        const shipping = shippingMatch ? shippingMatch[1] : 'See listing';

                        const linkEl = card.querySelector("a[href*='/ip/'], a[href*='/search'], a[href]");
                        const href = linkEl ? linkEl.getAttribute('href') : '';
                        const url = href
                            ? (href.startsWith('http') ? href : `https://www.walmart.com${href}`)
                            : null;

                        items.push({
                            title,
                            price,
                            rating,
                            shipping,
                            condition: 'Not specified',
                            specs: '',
                            url
                        });
                    });

                    const seen = new Set();
                    return items.filter(item => {
                        if (seen.has(item.title)) return false;
                        seen.add(item.title);
                        return true;
                    });
                }""")

                if len(raw_items) > 0:
                    break

            if len(raw_items) == 0:
                await page.screenshot(path="data/error_walmart.png")

            print(f"   [Walmart] Found {len(raw_items)} items")
            products = build_products(raw_items, "Walmart", max_results)

        except Exception as e:
            print(f"   [Walmart] ⚠ Error: {e}")
            try:
                await page.screenshot(path="data/error_walmart.png")
            except Exception:
                pass

        finally:
            await browser.close()

    return products


# ── Orchestrator ───────────────────────────────────────────────────────────────

async def scrape_all(
    query: str,
    max_per_site: int = 5,
    sites: list[str] | None = None,
    currency: str = "USD",
) -> list:
    all_products = []
    currency_code = normalize_currency(currency)
    allowed_sites = set(sites_for_currency(currency_code))
    selected_sites = [s.lower() for s in (sites or list(allowed_sites))]
    selected_sites = [s for s in selected_sites if s in allowed_sites]

    if "ebay" in selected_sites:
        print("   → Scraping eBay (lowest price)...")
        ebay_low = await scrape_ebay(
            query, max_per_site, sort="15", label="eBay (low price)"
        )
        all_products.extend(ebay_low)
        print(f"   → eBay (low price): {len(ebay_low)} products\n")

        print("   → Scraping eBay (top rated)...")
        ebay_top = await scrape_ebay(
            query, max_per_site, sort="25", label="eBay (top rated)"
        )
        all_products.extend(ebay_top)
        print(f"   → eBay (top rated): {len(ebay_top)} products\n")

    if "bestbuy" in selected_sites:
        print("   → Scraping Best Buy...")
        bestbuy = await scrape_bestbuy(query, max_per_site)
        all_products.extend(bestbuy)
        print(f"   → Best Buy: {len(bestbuy)} products\n")

    if "amazon" in selected_sites:
        print("   → Scraping Amazon...")
        amazon = await scrape_amazon(query, max_per_site, currency=currency_code)
        all_products.extend(amazon)
        print(f"   → Amazon: {len(amazon)} products\n")

    if "walmart" in selected_sites:
        print("   → Scraping Walmart...")
        walmart = await scrape_walmart(query, max_per_site)
        all_products.extend(walmart)
        print(f"   → Walmart: {len(walmart)} products\n")

    seen = set()
    unique = []
    for p in all_products:
        key = (p["site"], p["name"][:60])
        if key not in seen:
            seen.add(key)
            unique.append(p)

    print(f"   → Total (deduplicated): {len(unique)} products")
    return unique


# ── Public Entry Point ─────────────────────────────────────────────────────────

def run_scraper(
    query: str,
    max_per_site: int = 5,
    sites: list[str] | None = None,
    currency: str = "USD",
) -> list:
    """
    Synchronous wrapper so main.py stays clean.
    All async complexity is contained inside this module.
    """
    return asyncio.run(scrape_all(query, max_per_site, sites, currency))