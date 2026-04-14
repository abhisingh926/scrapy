import csv
import os
import random
import subprocess
import sys
import time
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

def human_sleep(min_s=2.0, max_s=5.0):
    time.sleep(random.uniform(min_s, max_s))

def human_scroll(driver):
    total_height = driver.execute_script("return document.body.scrollHeight")
    steps = random.randint(3, 5)
    for i in range(1, steps + 1):
        y = int(total_height * i / steps)
        driver.execute_script(f"window.scrollTo({{top: {y}, behavior: 'smooth'}});")
        time.sleep(random.uniform(0.4, 0.9))

CSV_FILE     = "luluandgeorgia_products.csv"
FIELDNAMES   = [
    'product_name', 'product_url', 'colors', 'sizes',
    'price', 'description', 'material', 'construction', 'made_in',
    'overall_dimensions', 'care', 'best_seller',
]
CATEGORY_URL = "https://www.luluandgeorgia.com/collections/rugs"

# ── persistence ───────────────────────────────────────────────────────────────

def load_already_scraped():
    scraped = set()
    if os.path.exists(CSV_FILE) and os.path.getsize(CSV_FILE) > 0:
        with open(CSV_FILE, newline='', encoding='utf-8') as f:
            for row in csv.DictReader(f):
                if row.get('product_url'):
                    scraped.add(row['product_url'])
        print(f"Resume mode: found {len(scraped)} already-scraped products in {CSV_FILE}.")
    return scraped

def append_row(row):
    file_exists = os.path.exists(CSV_FILE) and os.path.getsize(CSV_FILE) > 0
    with open(CSV_FILE, 'a', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)

# ── category page — collect (name, url) pairs ─────────────────────────────────

def load_all_product_urls(driver):
    CARD_SEL = "li.ais-Hits-item.hit-product-card"
    no_change_streak = 0

    while True:
        # Scroll to bottom to trigger lazy loading
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        human_sleep(2.5, 4.0)

        # Click "Load More" / "Show More" button if visible
        clicked = driver.execute_script("""
            var btns = document.querySelectorAll('button');
            for (var b of btns) {
                var txt = b.textContent.trim().toUpperCase();
                if ((txt.includes('LOAD MORE') || txt.includes('SHOW MORE')) && b.offsetParent !== null) {
                    b.scrollIntoView({block: 'center'});
                    b.click();
                    return true;
                }
            }
            return false;
        """)
        if clicked:
            print("  Clicked 'Load More'...")
            human_sleep(3.5, 5.5)
            no_change_streak = 0
        else:
            no_change_streak += 1

        current_count = len(driver.find_elements(By.CSS_SELECTOR, CARD_SEL))
        print(f"  Products visible: {current_count}")

        # Stop only after 3 consecutive loops with no button and no count change
        if no_change_streak >= 3:
            print(f"  All products loaded ({current_count} total).")
            break

    # Extract name + url from each card
    products = driver.execute_script("""
        var cards = document.querySelectorAll('li.ais-Hits-item.hit-product-card');
        var result = [];
        var seen = {};
        cards.forEach(function(card) {
            var titleEl = card.querySelector('h3.TileTitle, h2.TileTitle, .TileTitle');
            var name = titleEl ? titleEl.textContent.trim() : '';

            // Prefer link with ?variant= (has the default variant id)
            var linkEl = card.querySelector('a.productCard__image[href*="/products/"]')
                      || card.querySelector('a[href*="/products/"]');
            var url = linkEl ? linkEl.getAttribute('href') : '';
            if (url && !url.startsWith('http')) {
                url = 'https://www.luluandgeorgia.com' + url;
            }

            if (name && url && !seen[url]) {
                seen[url] = true;
                result.push({name: name, url: url});
            }
        });
        return result;
    """) or []

    return products

# ── product page — scrape colors & sizes ──────────────────────────────────────

def scrape_product(driver, url):
    driver.get(url)

    # Wait for the product title
    WebDriverWait(driver, 20).until(
        EC.presence_of_element_located((By.CSS_SELECTOR,
            "h1.product-title, h1[class*='product'], h1"))
    )
    human_sleep(1.0, 2.0)
    human_scroll(driver)

    # ── Click 8' x 10' and capture price ─────────────────────────────────────
    price = ""
    try:
        clicked = driver.execute_script("""
            // Find the size option whose span text is exactly "8' x 10'"
            var spans = document.querySelectorAll('span[data-option]');
            for (var sp of spans) {
                if (sp.textContent.trim() === "8\\' x 10\\'") {
                    var lbl = sp.closest('label');
                    if (lbl) { lbl.click(); return true; }
                }
            }
            return false;
        """)
        if clicked:
            human_sleep(1.0, 2.0)
            price = driver.execute_script("""
                var el = document.querySelector('[data-product-price]');
                return el ? el.textContent.trim() : '';
            """) or ""
    except Exception:
        pass

    data = driver.execute_script("""
        // ── Colors ──────────────────────────────────────────────────────────
        var colorInputs = document.querySelectorAll(
            '.product-option-primary-container input[name="color"], input[name="color"]'
        );
        var colors = [];
        colorInputs.forEach(function(inp) {
            var val = inp.value.trim();
            if (val && colors.indexOf(val) === -1) colors.push(val);
        });

        // ── Sizes ────────────────────────────────────────────────────────────
        var sizeSpans = document.querySelectorAll(
            '.product-options-secondary-container span[data-option], [option-name="size"] span[data-option]'
        );
        var sizes = [];
        sizeSpans.forEach(function(sp) {
            var val = sp.textContent.trim();
            if (val && sizes.indexOf(val) === -1) sizes.push(val);
        });

        // ── Description (Designer's Notes only) ─────────────────────────────
        var descSection = document.querySelector('#middle_designers-notes');
        var description = '';
        if (descSection) {
            var descParas = descSection.querySelectorAll('p:not(.details-title)');
            description = Array.from(descParas).map(p => p.textContent.trim()).filter(t => t).join(' ');
        }

        // ── Details key-value pairs ──────────────────────────────────────────
        // Build a map from all .details-item-wrapper elements
        var details = {};
        document.querySelectorAll('.details-item-wrapper').forEach(function(row) {
            var keyEl = row.querySelector('.details-item-key');
            var valEl = row.querySelector('.details-item-value');
            if (keyEl && valEl) {
                var k = keyEl.textContent.trim().toLowerCase().replace(/\\s+/g, '_');
                details[k] = valEl.textContent.trim();
            }
        });

        // ── Dimensions ───────────────────────────────────────────────────────
        var overallDim = details['overall_dimensions'] || '';

        // ── Care ─────────────────────────────────────────────────────────────
        var careSection = document.querySelector('#middle_care');
        var care = '';
        if (careSection) {
            care = Array.from(careSection.querySelectorAll('li'))
                .map(li => li.textContent.trim().replace(/\\s+/g, ' '))
                .filter(t => t && !t.includes('Rug Guide'))
                .join(' | ');
        }

        // ── Best Seller ───────────────────────────────────────────────────────
        var bestSeller = 'No';
        document.querySelectorAll('.it-title').forEach(function(el) {
            if (el.textContent.trim().toLowerCase() === 'best seller') bestSeller = 'Yes';
        });

        return {
            colors: colors,
            sizes: sizes,
            description: description,
            material: details['content'] || details['pile_content'] || '',
            construction: (function() {
                var text = details['construction_details'] || '';
                if (!text) return '';
                // Extract the construction type from the first phrase before "rug"
                // e.g. "Hand-knotted rugs are..." → "Hand-knotted"
                // e.g. "Flatweave rugs are..." → "Flatweave"
                var m = text.match(/^([A-Za-z][A-Za-z\-\s]{1,30}?)(?:\s+rug|\s+are|\s+is\b)/i);
                return m ? m[1].trim() : text.split('.')[0].trim();
            })(),
            made_in: details['made_in'] || '',
            overall_dimensions: overallDim,
            care: care,
            best_seller: bestSeller,
        };
    """) or {}

    def clean(s):
        return " ".join(str(s).split())  # collapse all whitespace/newlines to single spaces

    return {
        "colors":             "[" + ", ".join(data.get("colors", [])) + "]",
        "sizes":              "[" + ", ".join(data.get("sizes",  [])) + "]",
        "price":              clean(price),
        "description":        clean(data.get("description", "")),
        "material":           clean(data.get("material", "")),
        "construction":       clean(data.get("construction", "")),
        "made_in":            clean(data.get("made_in", "")),
        "overall_dimensions": clean(data.get("overall_dimensions", "")),
        "care":               clean(data.get("care", "")),
        "best_seller":        data.get("best_seller", "No"),
    }

# ── driver ────────────────────────────────────────────────────────────────────

def make_driver():
    options = uc.ChromeOptions()
    options.add_argument("--disable-popup-blocking")
    options.add_argument("--window-size=1440,900")
    options.add_argument("--lang=en-US,en;q=0.9")
    options.add_argument("--no-first-run")
    options.add_argument("--no-default-browser-check")
    options.add_argument("--disable-background-networking")
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    driver = uc.Chrome(options=options)
    time.sleep(2)
    try:
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        })
    except Exception:
        pass
    return driver

# ── main ──────────────────────────────────────────────────────────────────────

def scrape_luluandgeorgia():
    print("Initializing undetected_chromedriver...")
    try:
        driver = make_driver()
    except Exception as e:
        print(f"Failed to initialize Chrome: {e}")
        sys.exit(1)

    scraped_this_run = 0
    failed = 0

    try:
        print(f"\nNavigating to category page: {CATEGORY_URL}")
        driver.get(CATEGORY_URL)

        print("Waiting for products to load...")
        WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "li.ais-Hits-item.hit-product-card"))
        )
        human_sleep(3.0, 5.0)

        print("Loading all products (scrolling)...")
        products = load_all_product_urls(driver)
        total = len(products)
        print(f"Found {total} distinct products.")

        for p in products:
            already_scraped = load_already_scraped()
            if p['url'] in already_scraped:
                continue

            done = len(already_scraped)
            print(f"\n[{done + 1}/{total}] {p['url']}")
            try:
                page_data = scrape_product(driver, p['url'])
                row = {
                    'product_name':        p['name'],
                    'product_url':         p['url'],
                    'colors':              page_data['colors'],
                    'sizes':               page_data['sizes'],
                    'price':               page_data['price'],
                    'description':         page_data['description'],
                    'material':            page_data['material'],
                    'construction':        page_data['construction'],
                    'made_in':             page_data['made_in'],
                    'overall_dimensions':  page_data['overall_dimensions'],
                    'care':                page_data['care'],
                    'best_seller':         page_data['best_seller'],
                }
                append_row(row)
                scraped_this_run += 1
                print(f"  ✓ {p['name']} | Material: {page_data['material']} | Made In: {page_data['made_in']} | Sizes: {page_data['sizes']}")
                human_sleep(3.0, 6.0)

            except Exception as e:
                err = str(e)
                failed += 1
                print(f"  ✗ Error: {err[:120]}")
                if ("invalid session id" in err or "session deleted" in err
                        or "no such window" in err or "Read timed out" in err
                        or "HTTPConnectionPool" in err or "Connection refused" in err):
                    print("  [!] Browser session lost — restarting Chrome...")
                    try:
                        driver.quit()
                    except Exception:
                        pass
                    subprocess.run(["pkill", "-f", "chromedriver"], capture_output=True)
                    human_sleep(12, 20)
                    try:
                        driver = make_driver()
                        print("  [✓] Browser restarted.")
                    except Exception as re2:
                        print(f"  [✗] Giving up: {re2}")
                        break
                else:
                    human_sleep(8, 15)

    except Exception as e:
        print(f"\nFatal error: {e}")
    finally:
        total_saved = len(load_already_scraped())
        print(f"\n{'='*50}")
        print(f"DONE — {scraped_this_run} scraped this run, {failed} failed.")
        print(f"Total records in {CSV_FILE}: {total_saved}")
        driver.quit()

if __name__ == "__main__":
    scrape_luluandgeorgia()
