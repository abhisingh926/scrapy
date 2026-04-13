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
    """Scroll down gradually like a human reading the page."""
    total_height = driver.execute_script("return document.body.scrollHeight")
    steps = random.randint(4, 7)
    for i in range(1, steps + 1):
        y = int(total_height * i / steps)
        driver.execute_script(f"window.scrollTo({{top: {y}, behavior: 'smooth'}});")
        time.sleep(random.uniform(0.4, 1.0))

CSV_FILE = "scraped_serenaandlily_products.csv"
FIELDNAMES = ['product_name', 'url', 'colors', 'sizes', 'price', 'price_size', 'description', 'material', 'construction', 'dimension_and_care']

def load_already_scraped():
    """Return set of URLs already in the CSV so we can skip them on resume."""
    scraped = set()
    if os.path.exists(CSV_FILE):
        with open(CSV_FILE, newline='', encoding='utf-8') as f:
            for row in csv.DictReader(f):
                if row.get('url'):
                    scraped.add(row['url'])
        print(f"Resume mode: found {len(scraped)} already-scraped products in {CSV_FILE}.")
    return scraped

def append_row(row):
    """Append a single row to the CSV immediately (so progress is never lost)."""
    file_exists = os.path.exists(CSV_FILE) and os.path.getsize(CSV_FILE) > 0
    with open(CSV_FILE, 'a', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)

def load_all_product_urls(driver):
    """Scroll + click 'Show Me More' repeatedly until all products are on the page."""
    page_num = 1
    prev_count = 0

    while True:
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        human_sleep(2.5, 4.5)

        try:
            show_more = driver.find_element(By.XPATH, "//button[normalize-space()='Show Me More']")
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", show_more)
            human_sleep(0.8, 1.5)
            driver.execute_script("arguments[0].click();", show_more)
            page_num += 1
            print(f"  Clicked 'Show Me More' (batch {page_num})...")
            human_sleep(3.5, 6.0)
        except Exception:
            current_count = len(driver.find_elements(By.CSS_SELECTOR, "li[data-qa='clp-tile'] a[href*='/products/']"))
            if current_count == prev_count:
                print(f"  No more 'Show Me More' button — all products loaded ({page_num} batch(es)).")
                break
            prev_count = current_count

    elements = driver.find_elements(By.CSS_SELECTOR, "li[data-qa='clp-tile'] a[href*='/products/']")
    product_urls = []
    seen = set()
    for el in elements:
        try:
            href = el.get_attribute("href")
            if href and '/products/' in href:
                if href.startswith('/'):
                    href = "https://www.serenaandlily.com" + href
                if href not in seen:
                    seen.add(href)
                    product_urls.append(href)
        except:
            continue
    return product_urls

def scrape_product(driver, url):
    driver.get(url)

    HEADING_SELECTOR = (
        "h2[data-element='pdp-productname'], "
        "h1[data-element='pdp-productname'], "
        "h1.heading-title-pip, "
        "h1[data-test-id='product-title']"
    )
    try:
        heading = WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, HEADING_SELECTOR))
        )
    except Exception:
        print(f"    [debug] page title: {driver.title!r} | url: {driver.current_url!r}")
        raise
    human_sleep(1.5, 3.0)
    product_name = heading.text.strip() or heading.get_attribute("textContent").strip()
    if not product_name:
        raise ValueError("Could not extract product name")

    # Scroll naturally through the page before scraping
    human_scroll(driver)

    # Colors — label title has the proper display name (e.g. "Coastal Blue" vs value "CoastalBlue")
    colors = driver.execute_script("""
        var inputs = document.querySelectorAll('input[name="Color"]');
        var result = [];
        inputs.forEach(function(inp) {
            var label = document.querySelector('label[for="' + inp.id + '"]');
            var name = (label && label.title) ? label.title : inp.value;
            if (name && result.indexOf(name) === -1) result.push(name);
        });
        return result;
    """) or []

    # Sizes — input value attribute holds the display string e.g. "5' x 7'"
    sizes = driver.execute_script("""
        var inputs = document.querySelectorAll('input[name="dwvar_Size"]');
        var result = [];
        inputs.forEach(function(inp) {
            var val = inp.value;
            if (val && result.indexOf(val) === -1) result.push(val);
        });
        return result;
    """) or []

    # Price & size — read whatever is pre-selected on page load (no clicking needed)
    # The site defaults to 8' x 10' when available.
    price = ""
    price_size = ""
    try:
        result = driver.execute_script("""
            // Selected size: checked radio input
            var checked = document.querySelector('input[name="dwvar_Size"]:checked');
            var sizeName = checked ? checked.value.trim() : '';

            // Price: stable data-qa anchor -> h5 inside price container
            var priceEl = document.querySelector('[data-qa="product-price-container"] h5');
            var priceText = priceEl ? priceEl.textContent.trim() : '';

            // Fallback: parse the inline <script id="a-price"> JSON
            if (!priceText) {
                var script = document.getElementById('a-price');
                if (script) {
                    try {
                        var data = JSON.parse(script.textContent);
                        priceText = data.formattedListPrice || '';
                    } catch(e) {}
                }
            }

            return {size: sizeName, price: priceText};
        """)
        if result:
            price      = result.get("price", "")
            price_size = result.get("size", "")
    except Exception:
        pass

    # Scroll down gradually to trigger tab content lazy-load
    human_scroll(driver)
    human_sleep(1.5, 2.5)

    # Description — click tab-0 then read #tab-content-0
    driver.execute_script("""
        var btn = document.querySelector('#tab-0, [aria-controls="tab-content-0"], button[id^="tab-"]');
        if (btn) btn.click();
    """)
    human_sleep(0.8, 1.5)
    description = driver.execute_script("""
        var panel = document.querySelector('#tab-content-0');
        if (!panel) return '';
        return Array.from(panel.querySelectorAll('p'))
                    .map(p => p.textContent.trim())
                    .filter(t => t.length > 0)
                    .join(' ');
    """) or ""

    # Click the Dimensions & Care tab (#tab-1) to reveal its content
    driver.execute_script("""
        var btn = document.querySelector('#tab-1, [aria-controls="tab-content-1"]');
        if (btn) btn.click();
    """)
    human_sleep(0.8, 1.5)

    # Material — 2nd li from #tab-content-1 (e.g. "100% polypropylene.")
    # Construction — 3rd li from #tab-content-1 (e.g. "Hand-woven flatweave construction.")
    # Dimension & Care — all li items from #tab-content-1, skip items with links
    care_data = driver.execute_script("""
        var panel = document.querySelector('#tab-content-1');
        if (!panel) return {material: '', construction: '', dimension_and_care: ''};
        var items = Array.from(panel.querySelectorAll('li'));
        var material     = items[1] ? items[1].textContent.trim() : '';
        var construction = items[2] ? items[2].textContent.trim() : '';
        var dim_care = items.filter(li => li.querySelector('a') === null)
                            .map(li => li.textContent.trim())
                            .filter(t => t.length > 0)
                            .join(' | ');
        return {material: material, construction: construction, dimension_and_care: dim_care};
    """) or {"material": "", "construction": "", "dimension_and_care": ""}

    return {
        "url": url,
        "product_name": product_name,
        "colors": f"[{', '.join(colors)}]",
        "sizes": f"[{', '.join(sizes)}]",
        "price": price,
        "price_size": price_size,
        "description": description,
        "material": care_data.get("material", ""),
        "construction": care_data.get("construction", ""),
        "dimension_and_care": care_data.get("dimension_and_care", ""),
    }

def make_driver():
    options = uc.ChromeOptions()
    options.add_argument("--disable-popup-blocking")
    options.add_argument("--window-size=1440,900")
    options.add_argument("--lang=en-US,en;q=0.9")
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    driver = uc.Chrome(options=options)
    driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
        "source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    })
    return driver

def scrape_serenaandlily():
    print("Initializing undetected_chromedriver...")
    try:
        driver = make_driver()
    except Exception as e:
        print(f"Failed to initialize Chrome: {e}")
        sys.exit(1)

    scraped_this_run = 0
    failed = 0
    product_urls = []
    total = 0

    try:
        main_url = "https://www.serenaandlily.com/category/rugs-shop-all?"
        print(f"\nNavigating to category page: {main_url}")
        driver.get(main_url)

        print("Waiting for products to load...")
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "li[data-qa='clp-tile'] a[href*='/products/']"))
        )
        human_sleep(4, 7)

        print("Loading all products (clicking 'Show Me More' as needed)...")
        product_urls = load_all_product_urls(driver)
        total = len(product_urls)
        print(f"Found {total} distinct product URLs total.")

        for i, url in enumerate(product_urls, 1):
            # Re-check already scraped each iteration so resume works after restarts
            already_scraped = load_already_scraped()
            if url in already_scraped:
                continue

            done = len(already_scraped)
            print(f"\n[{done + 1}/{total}] {url}")
            try:
                row = scrape_product(driver, url)
                append_row(row)
                scraped_this_run += 1
                print(f"  ✓ {row['product_name']} | Colors: {len([c for c in row['colors'][1:-1].split(', ') if c])} | "
                      f"Sizes: {len([s for s in row['sizes'][1:-1].split(', ') if s])} | "
                      f"Price ({row['price_size']}): {row['price']} | "
                      f"Total saved so far: {done + 1}/{total}")
                human_sleep(3.0, 7.0)
            except Exception as e:
                err = str(e)
                failed += 1
                print(f"  ✗ Error: {err[:120]}")
                # Browser crashed — restart and continue
                if "invalid session id" in err or "session deleted" in err or "no such window" in err:
                    print("  [!] Browser session lost — restarting Chrome...")
                    try:
                        driver.quit()
                    except Exception:
                        pass
                    # Kill any lingering chromedriver processes before restarting
                    subprocess.run(["pkill", "-f", "chromedriver"], capture_output=True)
                    human_sleep(12, 20)
                    try:
                        driver = make_driver()
                        print("  [✓] Browser restarted.")
                    except Exception as re:
                        print(f"  [✗] Could not restart browser: {re}")
                        # One more attempt after a longer wait
                        subprocess.run(["pkill", "-f", "chromedriver"], capture_output=True)
                        human_sleep(20, 30)
                        try:
                            driver = make_driver()
                            print("  [✓] Browser restarted on second attempt.")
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
        print("Closing browser...")
        if 'driver' in locals():
            driver.quit()

if __name__ == "__main__":
    scrape_serenaandlily()
