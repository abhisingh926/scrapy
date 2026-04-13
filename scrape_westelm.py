import csv
import os
import re
import sys
import time
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

CSV_FILE = "scraped_products.csv"
FIELDNAMES = ['product_name', 'url', 'colors', 'sizes', 'price', 'price_size',
              'description', 'material', 'construction', 'country_of_origin', 'why_you_will_love_it']

# Matches size patterns like 3'X5', 2.5'X7', 10'X14', 6' Round, 8' Square, etc.
_SIZE_RE = re.compile(
    r"^\d+(\.\d+)?'([Xx]\d+(\.\d+)?')?(\s*(Round|Square|Oval|Runner))?$",
    re.IGNORECASE
)

def is_size_string(text):
    return bool(_SIZE_RE.match(text.strip()))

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
    file_exists = os.path.exists(CSV_FILE)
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
        # Scroll to bottom to trigger lazy-load / reveal the button
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(3)

        try:
            show_more = driver.find_element(By.XPATH, "//button[normalize-space()='Show Me More']")
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", show_more)
            time.sleep(1)
            driver.execute_script("arguments[0].click();", show_more)
            page_num += 1
            print(f"  Clicked 'Show Me More' (batch {page_num})...")
            time.sleep(4)  # wait for new products to render
        except Exception:
            # No button found — check if product count grew; if not, we're done
            current_count = len(driver.find_elements(By.CSS_SELECTOR, ".product-name a[href*='/products/']"))
            if current_count == prev_count:
                print(f"  No more 'Show Me More' button — all products loaded ({page_num} batch(es)).")
                break
            prev_count = current_count

    elements = driver.find_elements(By.CSS_SELECTOR, ".product-name a[href*='/products/']")
    product_urls = []
    seen = set()
    for el in elements:
        try:
            href = el.get_attribute("href")
            if href and '/products/' in href:
                if href.startswith('/'):
                    href = "https://www.westelm.com" + href
                if href not in seen:
                    seen.add(href)
                    product_urls.append(href)
        except:
            continue
    return product_urls

def scrape_product(driver, url):
    driver.get(url)

    heading = WebDriverWait(driver, 15).until(
        EC.presence_of_element_located((By.CSS_SELECTOR, "h1.heading-title-pip, h1[data-test-id='product-title']"))
    )
    time.sleep(2)
    product_name = heading.text.strip() or heading.get_attribute("textContent").strip()
    if not product_name:
        raise ValueError("Could not extract product name")

    # Colors
    _EXCLUDED = {"close", "color", "size", "select", ""}
    colors = []
    for el in driver.find_elements(By.CSS_SELECTOR, "img[data-test-id='swatch-image'], img[data-style='swatch'], [data-test-id*='swatch'], .swatch-tooltip-title"):
        c_text = el.get_attribute("alt") or el.get_attribute("title") or el.get_attribute("aria-label") or el.text.strip()
        if not c_text:
            continue
        c_text = c_text.replace('-', ' ').title().strip()
        if c_text.lower() in _EXCLUDED or is_size_string(c_text):
            continue
        if c_text not in colors:
            colors.append(c_text)
    if not colors:
        for el in driver.find_elements(By.CSS_SELECTOR, "legend[data-style*='prompt-for-product-attribute'] span"):
            text = el.text.strip()
            if text and text not in colors and not is_size_string(text):
                colors.append(text)

    # Sizes
    sizes = []
    for el in driver.find_elements(By.CSS_SELECTOR, "label.no-swatch-label"):
        text = el.text.strip() or el.get_attribute("textContent").strip()
        if text and text not in sizes and text not in colors:
            sizes.append(text)

    # Scroll to mid-page to trigger lazy render of details
    driver.execute_script("window.scrollTo(0, document.body.scrollHeight / 2);")
    time.sleep(2)

    # Description list via JS (works even inside collapsed accordions)
    description_list = driver.execute_script("""
        var el = document.querySelector(
            "[data-test-id='product-details-description'], [data-style='product-details-description']"
        );
        if (!el) return [];
        return Array.from(el.querySelectorAll('li'))
                   .map(li => li.textContent.trim())
                   .filter(t => t.length > 0);
    """) or []

    description = ", ".join(description_list)
    material = description_list[0] if description_list else ""

    construction = ""
    _CONSTRUCTION_KEYWORDS = {
        "handwoven", "machine woven", "hand-tufted", "flatweave", "hand knotted",
        "power loomed", "braided", "hooked", "hand loomed", "machine made", "tufted", "woven"
    }
    for item in description_list:
        if item.lower().rstrip(".") in _CONSTRUCTION_KEYWORDS:
            construction = item
            break
    if not construction and len(description_list) > 2:
        construction = description_list[2]

    country_of_origin = description_list[-1] if description_list else ""

    # Price — click target size (prefer 5'x8', else first available)
    price = ""
    price_size = ""
    TARGET_SIZE = "5'x8'"
    size_to_click = TARGET_SIZE if TARGET_SIZE in sizes else (sizes[0] if sizes else None)

    if size_to_click:
        try:
            driver.execute_script("window.scrollTo(0, 0);")
            time.sleep(1)
            clicked = driver.execute_script("""
                var labels = document.querySelectorAll('label.no-swatch-label');
                for (var l of labels) {
                    if (l.textContent.trim().toLowerCase() === arguments[0].toLowerCase()) {
                        l.click();
                        return true;
                    }
                }
                return false;
            """, size_to_click)
            if clicked:
                time.sleep(2)
                price_data = driver.execute_script("""
                    var currency = document.querySelector("[data-test-id='product-pricing-list-sale-range-currency']");
                    var amount   = document.querySelector("[data-test-id='product-pricing-list-sale-range-amount']");
                    if (!amount) return null;
                    return (currency ? currency.textContent.trim() : '') + amount.textContent.trim();
                """)
                if price_data:
                    price = price_data
                    price_size = size_to_click
        except Exception:
            pass

    # Why you'll love it
    why_points = driver.execute_script("""
        var points = [];
        var summaryDesc = document.querySelector("[data-test-id='product-summary-description']");
        if (summaryDesc) {
            summaryDesc.querySelectorAll('li').forEach(function(li) {
                var t = li.textContent.trim();
                if (t) points.push(t);
            });
        }
        var caption = document.querySelector("[data-test-id='product-image-block-caption']");
        if (caption) {
            var t = caption.textContent.trim().replace(/\\s+/g, ' ');
            if (t) points.push(t);
        }
        var boxes = document.querySelectorAll("[data-test-id='selling-point-box']");
        boxes.forEach(function(box) {
            var header = box.querySelector("[data-test-id^='selling-points-header']");
            var blurb  = box.querySelector("[data-test-id^='selling-points-blurb']");
            var h = header ? header.textContent.trim() : '';
            var b = blurb  ? blurb.textContent.trim().replace(/\\s+/g, ' ') : '';
            if (h && b) points.push(h + ' - ' + b);
            else if (h) points.push(h);
        });
        return points;
    """) or []
    why_you_will_love_it = " | ".join(why_points)

    return {
        "url": url,
        "product_name": product_name,
        "colors": f"[{', '.join(colors)}]",
        "sizes": f"[{', '.join(sizes)}]",
        "price": price,
        "price_size": price_size,
        "description": description,
        "material": material,
        "construction": construction,
        "country_of_origin": country_of_origin,
        "why_you_will_love_it": why_you_will_love_it
    }

def scrape_westelm():
    already_scraped = load_already_scraped()

    print("Initializing undetected_chromedriver...")
    options = uc.ChromeOptions()
    options.add_argument("--disable-popup-blocking")
    try:
        driver = uc.Chrome(options=options)
    except Exception as e:
        print(f"Failed to initialize Chrome: {e}")
        sys.exit(1)

    try:
        main_url = "https://www.westelm.com/shop/rugs/rugs+outdoor+all-rugs/productcategory-m-category-ff00041d-2/?isx=0.200.264"
        print(f"\nNavigating to category page: {main_url}")
        driver.get(main_url)

        print("Waiting for products to load...")
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "a[href*='/products/']"))
        )
        time.sleep(5)

        print("Loading all products (clicking 'Show Me More' as needed)...")
        product_urls = load_all_product_urls(driver)
        total = len(product_urls)
        print(f"Found {total} distinct product URLs total.")

        # Filter out already-scraped URLs
        remaining = [u for u in product_urls if u not in already_scraped]
        skipped = total - len(remaining)
        if skipped:
            print(f"Skipping {skipped} already-scraped products. {len(remaining)} remaining.")

        scraped_this_run = 0
        failed = 0

        for i, url in enumerate(remaining, 1):
            overall = skipped + i
            print(f"\n[{overall}/{total}] ({i}/{len(remaining)} this run) {url}")
            try:
                row = scrape_product(driver, url)
                append_row(row)
                scraped_this_run += 1
                print(f"  ✓ {row['product_name']} | Colors: {len([c for c in row['colors'][1:-1].split(', ') if c])} | "
                      f"Sizes: {len([s for s in row['sizes'][1:-1].split(', ') if s])} | "
                      f"Price ({row['price_size']}): {row['price']} | "
                      f"Total saved so far: {skipped + scraped_this_run}/{total}")
            except Exception as e:
                failed += 1
                print(f"  ✗ Error: {e}")
                time.sleep(5)

    except Exception as e:
        print(f"\nFatal error on category page: {e}")
    finally:
        total_saved = len(load_already_scraped())
        print(f"\n{'='*50}")
        print(f"DONE — {scraped_this_run} scraped this run, {failed} failed.")
        print(f"Total records in {CSV_FILE}: {total_saved}")
        print("Closing browser...")
        if 'driver' in locals():
            driver.quit()

if __name__ == "__main__":
    scrape_westelm()
