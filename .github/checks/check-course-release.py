"""Verify AR and US releases with two isolated Chrome contexts.

Run python tools/check-course-release.py (local build and temporary SQLite), or
add --live to create disposable device profiles on the published Pages release.
Requires Node.js, Chrome and the Python playwright package.
"""
import argparse
from contextlib import contextmanager, nullcontext
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from shutil import copy2
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

TOOLS = Path(__file__).resolve().parent
PACKAGED = (TOOLS / "progress_server.py").is_file()
ROOT = TOOLS.parent.parent if PACKAGED else TOOLS.parent
PUBLIC = "https://kadkinroman.github.io/pasaporte/"
DRIVER = (TOOLS / "lesson-driver.js").read_text(encoding="utf-8")
# Read only our temporary browser profile. Stored state keeps AR at the root.
PROGRESS = """trip => {
  const root = JSON.parse(localStorage.getItem('castellano-porteno-v1') || '{}');
  const s = (trip === 'ar' ? root : root.trips?.us) || {};
  const id = trip === 'ar' ? 'l1' : 'u1';
  return {trip:root.trip, xp:s.xp || 0, lesson:s.lessons?.[id] || null,
          parts:Object.keys(s.parts?.[id] || {}).sort(),
          errors:Object.keys(s.practice || {}).filter(k=>s.practice[k].wrong).sort(),
          practice:s.practice || {}};
}"""


class StaticSite(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def stage_published_page(site, endpoint):
    # Expose only public assets needed by the game. Keep the SQLite file outside
    # the document root and redirect the single device API to this run's server.
    site.mkdir()
    html = (ROOT / "index.html").read_bytes()
    page, replaced = re.subn(rb'(<script data-progress-api=")[^"]+(">)',
                             rb'\g<1>' + endpoint.encode("ascii") + rb'\g<2>', html)
    if replaced != 1:
        raise ValueError("В опубликованной странице нужен один адрес API сохранений")
    (site / "index.html").write_bytes(page)
    for name in ("sw.js", "manifest.webmanifest", "icon-192.png", "icon-512.png",
                 "apple-touch-icon.png", "voz.mp3", "voz-us.mp3"):
        copy2(ROOT / name, site / name)


@contextmanager
def local_release():
    sys.path.insert(0, str(TOOLS if PACKAGED else ROOT / "hosting"))
    import progress_server
    with TemporaryDirectory(prefix="pasaporte-acceptance-") as work:
        data = Path(work)
        site = data / "site"
        with ThreadingHTTPServer(("127.0.0.1", 0), partial(StaticSite, directory=site)) as web:
            origin = f"http://127.0.0.1:{web.server_port}"
            progress_server.ORIGIN = origin
            with progress_server.create_server(data / "progress.sqlite", 0) as api:
                endpoint = f"http://127.0.0.1:{api.server_port}/pasaporte-api/progress"
                if PACKAGED:
                    stage_published_page(site, endpoint)
                else:
                    subprocess.run(["node", "tools/site-icons.mjs", site], cwd=ROOT, check=True)
                    subprocess.run(["node", "tools/site-build.mjs", site, endpoint], cwd=ROOT, check=True)
                for server in (web, api):
                    Thread(target=server.serve_forever, daemon=True).start()
                try:
                    yield origin + "/"
                finally:
                    web.shutdown()
                    api.shutdown()


def devices(page):
    link = page.locator("[data-link-devices]:visible")
    if not link.count():
        page.locator("#tab-stats").click()
    link.click()
    expect(page.locator("#device-link")).to_be_visible()


def create_code(page):
    devices(page)
    with page.expect_navigation(wait_until="domcontentloaded"):
        page.locator("[data-device-create]").click()
    devices(page)
    page.locator("[data-device-reveal]").click()
    code = page.locator("[data-device-code]").input_value()
    assert re.fullmatch("[a-fA-F0-9]{64}", code), "Некорректный формат временного кода"
    page.locator("[data-device-close]").click()
    return code


def join(page, code):
    devices(page)
    page.locator("[data-device-input]").fill(code)
    page.locator("[data-device-join]").click()
    with page.expect_navigation(wait_until="domcontentloaded"):
        page.locator("[data-device-confirm]").click()


def start_lesson(page):
    page.locator("#tab-ruta").click()
    page.locator('[data-lesson="0"]').first.click()
    page.evaluate(DRIVER)


def drive_until(page, selector):
    target = page.locator(selector).first
    for _ in range(180):
        if target.is_visible():
            return
        report = page.evaluate("()=>__drive({lesson:0,max:1})")
        assert not report["issues"], report["issues"]
        assert report["steps"], f"Урок остановился до {selector}"
    raise AssertionError(f"Урок не дошёл до {selector}")


def reading(locator):
    expect(locator).to_be_visible()
    text = locator.inner_text().strip()
    assert re.fullmatch(r"\[[^\[\]]+\]", text) and re.search("[а-яё]", text, re.I), text
    return text


def finish(page):
    report = page.evaluate("()=>__drive({lesson:0})")
    assert not report["issues"], report["issues"]
    close = page.locator('#lsf [data-act="close"]')
    expect(close).to_be_visible()
    close.click()


def phone_lesson(page, words):
    start_lesson(page)
    drive_until(page, "#lsb .match")
    left = page.locator('#lsb [data-side="es"]')
    by_key = {}
    for button in left.all():
        es = button.locator("span").inner_text()
        assert reading(button.locator(".trx")) == f"[{words[es]['tr']}]"
        by_key[button.get_attribute("data-m")] = es
    assert len(by_key) == 5
    wrong_a, wrong_b = list(by_key)[:2]

    def tile(side, key):
        return page.locator(f'#lsb [data-side="{side}"][data-m="{key}"]')

    tile("es", wrong_a).tap()
    tile("ru", wrong_b).tap()
    expect(tile("es", wrong_a)).to_be_enabled()
    expect(tile("ru", wrong_b)).to_be_enabled()
    for key, word in by_key.items():
        assert tile("ru", key).inner_text() == words[word]["ru"]
        tile("es", key).tap()
        tile("ru", key).tap()
        expect(tile("es", key)).to_be_disabled()
        expect(tile("ru", key)).to_be_disabled()
    expect(page.locator("#lsf")).to_contain_text("ошибок: 1")

    drive_until(page, "#bbank .tile")
    bank = page.locator("#bbank .tile")
    for button in bank.all():
        reading(button.locator(".ls-tile-reading"))
    first = bank.first
    before = first.inner_text()
    first.tap()
    selected = page.locator("#bline .tile").first
    assert selected.inner_text() == before
    reading(selected.locator(".ls-tile-reading"))
    selected.tap()
    finish(page)
    return {wrong_a: by_key[wrong_a], wrong_b: by_key[wrong_b]}


def answer_option(page, text):
    for button in page.locator("#lsb .opt").all():
        label = button.locator("span").evaluate("el=>el.firstChild.textContent.trim()")
        if label == text:
            button.click()
            expect(page.locator("#lsf .sheet.ok")).to_be_visible()
            return
    raise AssertionError(f"Вариант отсутствует: {text}")


def repeat_on_pc(page, wrong, words):
    start_lesson(page)
    drive_until(page, "#lsb .q-es")
    prompt = page.locator("#lsb .q-es")
    first = prompt.evaluate("el=>el.firstChild.textContent.trim()")
    assert first in wrong.values(), f"Первое слово повтора {first}"
    assert reading(prompt.locator(".trx")) == f"[{words[first]['tr']}]"

    answer_option(page, words[first]["ru"])
    assert reading(page.locator("#lsf .sh-ans .tr")) == f"[{words[first]['tr']}]"
    page.locator("#cont").click()
    other = next(word for word in wrong.values() if word != first)
    expect(page.locator("#lsb .q-ru")).to_have_text(words[other]["ru"])
    for button in page.locator("#lsb .opt").all():
        reading(button.locator(".trx"))
    answer_option(page, other)
    assert reading(page.locator("#lsf .sh-ans .tr")) == f"[{words[other]['tr']}]"
    finish(page)


def confirm_normal_repeat(phone, trip, words):
    # Equal timestamps can appear in any order. Compare the visible first two
    # prompts with all eligible words, including ones never practiced.
    rankings = phone.evaluate(r'''([trip, words]) => {
      const root = JSON.parse(localStorage.getItem('castellano-porteno-v1'));
      const practice = (trip === 'ar' ? root : root.trips.us).practice;
      return Object.fromEntries(words.map(word => {
        const key = word.toLowerCase().replace(/[¿?¡!.,;:…"«»()]/g,' ').trim()
          .normalize('NFD').replace(/[̀-ͯ]/g,'').replace(/\s+/g,'-');
        const seen = practice[key];
        if (seen?.wrong) throw Error('При повторе осталась ошибка: ' + word);
        return [word, seen?.at || 0];
      }));
    }''', [trip, list(words)])
    start_lesson(phone)
    drive_until(phone, "#lsb .q-es")
    first = phone.locator("#lsb .q-es").evaluate("el=>el.firstChild.textContent.trim()")
    assert rankings[first] == min(rankings.values()), first
    del rankings[first]
    answer_option(phone, words[first]["ru"])
    phone.locator("#cont").click()
    russian = phone.locator("#lsb .q-ru").inner_text()
    oldest = min(rankings.values())
    assert russian in {words[w]['ru'] for w, at in rankings.items() if at == oldest}, russian


@contextmanager
def devices_for_test(browser, url):
    with browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                             has_touch=True, locale="ru-RU") as mobile, browser.new_context(
            viewport={"width": 1280, "height": 900}, locale="ru-RU") as desktop:
        phone = mobile.new_page()
        pc = desktop.new_page()
        for page in (phone, pc):
            page.set_default_timeout(20000)
            reward = page.locator('#modal [data-act="md-close"]').first
            page.add_locator_handler(reward, lambda button: button.click())
            page.goto(url, wait_until="domcontentloaded")
        yield phone, pc


def course(browser, url, trip):
    with devices_for_test(browser, url) as (phone, pc):
        phone.locator(f'[data-trip="{trip}"]').tap()
        lessons = phone.locator("#lessons" if trip == "ar" else "#lessons-us")
        words = {w["es"]: w for w in lessons.evaluate("el=>JSON.parse(el.textContent)[0].words")}
        code = create_code(phone)
        wrong = phone_lesson(phone, words)
        source = phone.evaluate(PROGRESS, trip)
        assert source["errors"] == sorted(wrong), source
        assert source["lesson"] and len(source["parts"]) == 3 and source["xp"] > 0
        assert not pc.evaluate(PROGRESS, trip)["lesson"]
        phone.locator("#tab-stats").click()
        expect(phone.locator("#sync-text")).to_contain_text("Прогресс сохранён на сервере", timeout=50000)
        join(pc, code)
        # An onboarding choice can remain unselected in the fresh device's local settings.
        if pc.locator(f'[data-trip="{trip}"]').is_visible():
            pc.locator(f'[data-trip="{trip}"]').click()
        assert pc.evaluate(PROGRESS, trip) == source
        repeat_on_pc(pc, wrong, words)
        corrected = pc.evaluate(PROGRESS, trip)
        assert not corrected["errors"] and corrected["xp"] > source["xp"]
        for key in wrong:
            assert corrected["practice"][key]["wrong"] is False
            assert corrected["practice"][key]["at"] > source["practice"][key]["at"]
        # Wait for the PC's normal sync before checking a fresh fetch on the phone.
        pc.locator("#tab-stats").click()
        expect(pc.locator("#sync-text")).to_contain_text("Прогресс сохранён на сервере", timeout=50000)
        phone.reload(wait_until="domcontentloaded")
        phone.wait_for_function(
            "([trip, xp])=>(" + PROGRESS + ")(trip).xp===xp",
            arg=[trip, corrected["xp"]], timeout=50000)
        assert phone.evaluate(PROGRESS, trip) == corrected
        phone.reload(wait_until="domcontentloaded")
        assert phone.evaluate(PROGRESS, trip) == corrected
        confirm_normal_repeat(phone, trip, words)
        print(f"{trip.upper()} OK: 3/3 части, чтение пар и плиток, две ошибки первыми на ПК, "
              "оба исправления вернулись на телефон.", flush=True)


def cafe_stars(browser, url, trip):
    lesson = "l6" if trip == "ar" else "u6"
    order = "Un cortado, por favor." if trip == "ar" else "A latte, please."
    mistake = "Dos cortados" if trip == "ar" else "Two lattes"
    args = [trip, lesson]
    rating = """([trip, id]) => {
      const root = JSON.parse(localStorage.getItem('castellano-porteno-v1') || '{}');
      return (trip === 'ar' ? root : root.trips?.us)?.parts?.[id]?.frases?.stars || 0;
    }"""
    with devices_for_test(browser, url) as (phone, pc):
        # Unlock the cafe in the fresh offline profile. Leave its phrases unplayed.
        phone.evaluate("""([trip, id]) => {
          const progress = {tramo:3, xp:10000, lessons:{}, parts:{}, hints:{map:true}};
          for (let n = 1; n < 6; n++) {
            const key = id[0] + n;
            progress.lessons[key] = {stars:3, at:1};
            progress.parts[key] = Object.fromEntries(['palabras','frases','charla'].map(
              part => [part, {stars:3, at:1}]));
          }
          progress.parts[id] = {palabras:{stars:2, at:1}, charla:{stars:3, at:1}};
          const root = {v:6, trip, trips:{}, mangos:100, energy:90, mood:90,
                        settings:{nivel:'facil', sound:false}};
          if (trip === 'ar') Object.assign(root, progress);
          else root.trips.us = progress;
          localStorage.setItem('castellano-porteno-v1', JSON.stringify(root));
          localStorage.setItem('pp-trip-menu','chosen');
        }""", args)
        phone.reload(wait_until="domcontentloaded")
        code = create_code(phone)
        assert phone.evaluate(rating, args) == pc.evaluate(rating, args) == 0
        for page, expected in ((phone, 2), (pc, 3)):
            if page == pc:
                join(pc, code)
                ticket = pc.locator(f'[data-trip="{trip}"]')
                if ticket.is_visible():
                    ticket.click()
                assert pc.evaluate(rating, args) == 2, f"{trip}: ПК не получил две звезды"
            page.locator("#tab-ruta").click()
            page.locator('[data-lesson="5"]').first.click()
            if page == pc:
                page.locator('[data-act="repeat-part"][data-part="frases"]').click()
            page.evaluate(DRIVER)
            answers = [(mistake, "bad"), (order, "ok")] if page == phone else [(order, "ok")]
            for text, result in answers:
                report = page.evaluate("()=>__drive({lesson:5,stopAt:'Заказ в кафе'})")
                assert not report["issues"], report["issues"]
                page.locator("#cafe-order").fill(text)
                page.locator("#lsf button").click()
                expect(page.locator("#lsf .sheet." + result)).to_be_visible()
            report = page.evaluate("()=>__drive({lesson:5})")
            assert not report["issues"], report["issues"]
            expect(page.locator(".big-stars svg.on")).to_have_count(expected)
            assert page.evaluate(rating, args) == expected
            page.locator('#lsf [data-act="close"]').click()
            page.locator("#tab-stats").click()
            expect(page.locator("#sync-text")).to_contain_text("Прогресс сохранён на сервере", timeout=50000)
        phone.reload(wait_until="domcontentloaded")
        phone.wait_for_function("args => (" + rating + ")(args) === 3", arg=args, timeout=50000)
        phone.locator("#tab-ruta").click()
        stars = phone.locator('.mstop:has([data-lesson="5"]) .stars')
        expect(stars).to_be_visible()
        expect(stars).to_have_attribute("aria-label", "3 из 3 звёзд")
        print(f"{trip.upper()} OK: кафе — 2 звезды с телефона на ПК, 3 после повтора вернулись на телефон.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="проверить публичный релиз с новыми профилями")
    parser.add_argument("--cafe-only", action="store_true", help="проверить только перенос звёзд за кафе в обеих поездках")
    args = parser.parse_args()
    with (nullcontext(PUBLIC) if args.live else local_release()) as url, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", args=["--mute-audio"])
        try:
            for trip in ("ar", "us"):
                if not args.cafe_only:
                    course(browser, url, trip)
                cafe_stars(browser, url, trip)
        finally:
            browser.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        main()
    except Exception as error:
        print(re.sub(r"[a-fA-F0-9]{32,}", "[скрыто]", str(error)), file=sys.stderr)
        sys.exit(1)
