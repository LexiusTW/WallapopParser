import asyncio
import re
import itertools
import sys
import threading
import time
from urllib.parse import urlparse, parse_qs

import os
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(os.path.dirname(__file__), "browsers")

from playwright.async_api import async_playwright

CATEGORY_API_PATTERN = re.compile(r"api/v3/search\?next_page=.*")
VIEW_COUNT_SELECTOR = 'span[aria-label="Views"]'

HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Cache-Control": "no-cache",
    "Origin": "https://es.wallapop.com",
    "Pragma": "no-cache",
    "Referer": "https://es.wallapop.com/",
    "accept-language": "es,ru;q=0.9,en;q=0.8,en-GB;q=0.7,en-US;q=0.6",
    "deviceos": "0",
    "mpid": "6466725151750007945",
    "sec-ch-ua": '"Not)A;Brand";v="8", "Chromium";v="138", "Microsoft Edge";v="138"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "x-appversion": "88430",
    "x-deviceid": "f97110ec-d07f-4a13-ae03-c51dd6a80e37",
    "x-deviceos": "0",
}


class Spinner:
    def __init__(self, message="Загрузка...", callback=None):
        self.spinner_generator = itertools.cycle(['-', '\\', '|', '/'])
        self.message = message
        self.stop_spinning = False
        self.spin_thread = None
        self.callback = callback

    def _spin(self):
        while not self.stop_spinning:
            status = f'{self.message} {next(self.spinner_generator)}'
            if self.callback:
                self.callback(status)
            else:
                sys.stdout.write('\r' + status)
                sys.stdout.flush()
            time.sleep(0.1)
        if not self.callback:
            sys.stdout.write('\r' + ' ' * (len(self.message) + 2) + '\r')
            sys.stdout.flush()

    def start(self):
        self.stop_spinning = False
        self.spin_thread = threading.Thread(target=self._spin)
        self.spin_thread.start()

    def stop(self):
        self.stop_spinning = True
        if self.spin_thread:
            self.spin_thread.join()


def is_direct_sort_url(url: str) -> bool:
    params = parse_qs(urlparse(url).query)
    return params.get("order_by", ["closest", "most_relevance"])[0] in {
        "price_high_to_low", "price_low_to_high", "newest"
    }

def convert_to_api_url(url: str) -> str:
    return url.replace("https://es.wallapop.com/search", "https://api.wallapop.com/api/v3/search")


async def get_last_search_api_request(page, user_url=None, timeout=3):
    requests_found = []
    handled_routes = set()

    async def handle_route(route):
        if route in handled_routes:
            return  # защита от двойной обработки

        handled_routes.add(route)
        try:
            request = route.request
            url = request.url
            if CATEGORY_API_PATTERN.search(url):
                requests_found.append(request)
        finally:
            try:
                await route.continue_()
            except Exception:
                pass  # если уже был обработан, просто молча игнорируем

    await page.route("**/*", handle_route)
    await asyncio.sleep(timeout)
    await page.unroute("**/*", handle_route)

    if requests_found:
        return requests_found[-1].url
    return None



async def fetch_items_from_api(context, api_url):
    response = await context.request.get(api_url, headers=HEADERS)
    try:
        json_data = await response.json()
        return json_data["data"]["section"]["payload"]["items"]
    except Exception:
        return []


async def get_view_count(context, item_url):
    page = await context.new_page()
    try:
        await page.goto(item_url, timeout=15000)
        await page.wait_for_selector(VIEW_COUNT_SELECTOR, timeout=5000)
        span = await page.query_selector(VIEW_COUNT_SELECTOR)
        if span:
            count_text = (await span.inner_text()).strip().upper()
            if count_text.endswith('K'):
                return int(float(count_text[:-1]) * 1000)
            else:
                return int(count_text)
    except Exception:
        return 0
    finally:
        await page.close()
    return 0


async def click_load_more(page):
    return await page.evaluate("""
        () => {
            const buttons = Array.from(document.querySelectorAll('walla-button'));
            for (const wb of buttons) {
                const btn = wb.shadowRoot?.querySelector('button');
                if (btn && btn.textContent.trim().toLowerCase().includes('cargar más')) {
                    btn.click();
                    return true;
                }
            }
            return false;
        }
    """)


async def scroll_to_bottom(page):
    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")


async def parse_wallapop(category_url, min_views, output_callback=None, spinner_update_callback=None, stop_event=None):
    printer = output_callback or print
    printer("<br><p>===========================Результат===========================</p>")

    browser = None
    try:
        spinner = Spinner("Запуск браузера", callback=spinner_update_callback)
        spinner.start()
        p = await async_playwright().start()
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        page = await context.new_page()
        spinner.stop()

        spinner = Spinner("Загрузка страницы", callback=spinner_update_callback)
        spinner.start()
        try:
            await page.goto(category_url)
        finally:
            spinner.stop()

        seen_items = set()
        filtered_idx = 1

        if is_direct_sort_url(category_url):
            api_url = convert_to_api_url(category_url)
        else:
            spinner = Spinner("Ожидание первого API запроса", callback=spinner_update_callback)
            spinner.start()
            try:
                api_url = await get_last_search_api_request(page, user_url=category_url, timeout=5)
            finally:
                spinner.stop()

        use_scroll = False  # Сначала нажимаем кнопку, потом скроллим

        while api_url:
            if stop_event and stop_event.is_set():
                return

            spinner = Spinner("Получение товаров из API", callback=spinner_update_callback)
            spinner.start()
            try:
                items = await fetch_items_from_api(context, api_url)
            finally:
                spinner.stop()

            if not items:
                printer("<br<p>[!] Не удалось получить товары.</p><br>")
                break
            else:
                for item in items:
                    if stop_event and stop_event.is_set():
                        return

                    item_id = item.get("id")
                    if item_id in seen_items:
                        continue
                    seen_items.add(item_id)

                    title = item.get("title")
                    slug = item.get("web_slug")
                    if not slug:
                        continue
                    link = f"https://es.wallapop.com/item/{slug}"

                    spinner = Spinner("Получение количества просмотров", callback=spinner_update_callback)
                    spinner.start()
                    try:
                        views = await get_view_count(context, link)
                    finally:
                        spinner.stop()

                    if views >= min_views:
                        printer(f"<br<p>💎 {filtered_idx}. {title}<br>👁️ {views} просмотров<br>🧷 <a href='{link}'>{link}</a></p><br>")
                        filtered_idx += 1

            printer("<br<p>[*] Поиск следующей страницы...</p><br>")

            request_task = asyncio.create_task(get_last_search_api_request(page, user_url=category_url, timeout=5))
            await asyncio.sleep(1)

            if not use_scroll:
                spinner = Spinner("Нажатие 'Загрузить ещё'", callback=spinner_update_callback)
                spinner.start()
                try:
                    clicked = await click_load_more(page)
                finally:
                    spinner.stop()

                if clicked:
                    use_scroll = True  # дальше переходим на скролл
                    spinner = Spinner("Ожидание запроса после кнопки", callback=spinner_update_callback)
                    spinner.start()
                    try:
                        api_url = await request_task
                    finally:
                        spinner.stop()
                    continue

            spinner = Spinner("Скроллим вниз", callback=spinner_update_callback)
            spinner.start()
            try:
                await scroll_to_bottom(page)
            finally:
                spinner.stop()

            spinner = Spinner("Ожидание API после скролла", callback=spinner_update_callback)
            spinner.start()
            try:
                api_url = await request_task
            finally:
                spinner.stop()

            if not api_url:
                printer("<br<p>[!] Новый API-запрос не был перехвачен. Завершаем работу.</p><br>")
                break

    except Exception as e:
        printer(f"<br<p>[!!!] Произошла ошибка: {e}</p><br>")
    finally:
        if 'spinner' in locals() and spinner.spin_thread and spinner.spin_thread.is_alive():
            spinner.stop()
        if browser:
            await browser.close()
        if 'p' in locals():
            await p.stop()


if __name__ == "__main__":
    url = input("Введите ссылку на категорию Wallapop: ").strip()
    try:
        min_views = int(input("Введите минимальное количество просмотров: ").strip())
    except ValueError:
        print("[!] Введите корректное число.")
        exit(1)

    asyncio.run(parse_wallapop(url, min_views))
