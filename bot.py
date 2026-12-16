import html
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

RSS_URL = "https://galychyna.if.ua/feed/"
STATE_FILE = "sent_posts.json"
MAX_SENT_HISTORY = 2000

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()


def load_sent_ids() -> list[str]:
    if not os.path.exists(STATE_FILE):
        return []
    with open(STATE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
        return data if isinstance(data, list) else []


def save_sent_ids(sent_ids: list[str]) -> None:
    trimmed = sent_ids[-MAX_SENT_HISTORY:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(trimmed, f, ensure_ascii=False, indent=2)


def fetch_text(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        },
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", errors="replace")


def extract_first_image(item: ET.Element, article_url: str) -> str | None:
    # 1. Медіа-теги або enclosure у RSS
    for elem in item.iter():
        local_name = elem.tag.split("}")[-1].lower()
        if local_name in ("enclosure", "content", "thumbnail"):
            img_url = (elem.attrib.get("url") or "").strip()
            mime = (elem.attrib.get("type") or "").lower()
            if img_url and (not mime or mime.startswith("image/")):
                return urllib.parse.urljoin(article_url, img_url)

    # 2. Перший <img> у тексті/описі RSS
    for elem in item.iter():
        local_name = elem.tag.split("}")[-1].lower()
        if local_name in ("description", "encoded", "summary") and elem.text:
            match = re.search(r'<img[^>]+src=[\'"]([^\'"]+)[\'"]', elem.text, re.I)
            if match:
                return urllib.parse.urljoin(article_url, html.unescape(match.group(1).strip()))

    # 3. Запасний варіант: перший <img> на сторінці самої новини
    if article_url:
        try:
            page_html = fetch_text(article_url)
            for match in re.finditer(r'<img[^>]+src=[\'"]([^\'"]+)[\'"]', page_html, re.I):
                candidate = urllib.parse.urljoin(article_url, html.unescape(match.group(1).strip()))
                lower = candidate.lower()
                if any(bad in lower for bad in ("logo", "favicon", "avatar", "icon", ".svg", "data:image")):
                    continue
                return candidate
        except Exception as exc:
            print(f"Не вдалося завантажити сторінку для фото ({article_url}): {exc}")

    return None


def send_to_telegram(title: str, url: str, image_url: str | None) -> bool:
    clean_title = html.unescape(title).strip()
    safe_title = html.escape(clean_title, quote=True)
    safe_url = html.escape(url.strip(), quote=True)

    text_block = f'<b>{safe_title}</b>\n\n<a href="{safe_url}">Читати на сайті</a>'

    if image_url:
        api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
        payload = {
            "chat_id": CHAT_ID,
            "photo": image_url,
            "caption": text_block,
            "parse_mode": "HTML",
        }
    else:
        api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        payload = {
            "chat_id": CHAT_ID,
            "text": text_block,
            "parse_mode": "HTML",
            "disable_web_page_preview": "false",
        }

    encoded_data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(api_url, data=encoded_data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.status == 200
    except Exception as exc:
        print(f"Помилка відправки в Telegram ({url}): {exc}")
        return False


def run() -> None:
    if not BOT_TOKEN or not CHAT_ID:
        raise RuntimeError("Не задано BOT_TOKEN або CHAT_ID у змінних середовища.")

    sent_list = load_sent_ids()
    sent_set = set(sent_list)
    is_bootstrap = not os.path.exists(STATE_FILE)

    xml_content = fetch_text(RSS_URL)
    root = ET.fromstring(xml_content)
    items = root.findall(".//item")

    added_any = False

    # Від найстаріших елементів у поточній стрічці до найновіших
    for item in reversed(items):
        title_el = item.find("title")
        link_el = item.find("link")
        guid_el = item.find("guid")

        title = (title_el.text or "").strip() if title_el is not None else ""
        link = (link_el.text or "").strip() if link_el is not None else ""
        uid = ((guid_el.text or "").strip() if guid_el is not None else "") or link

        if not uid or not title or not link:
            continue

        # Якщо новина вже була зафіксована — ігноруємо (навіть якщо оновилася)
        if uid in sent_set or link in sent_set:
            continue

        if is_bootstrap:
            sent_list.append(uid)
            if link not in sent_set:
                sent_list.append(link)
            sent_set.add(uid)
            sent_set.add(link)
            added_any = True
            continue

        image_url = extract_first_image(item, link)
        if send_to_telegram(title, link, image_url):
            sent_list.append(uid)
            if link not in sent_set:
                sent_list.append(link)
            sent_set.add(uid)
            sent_set.add(link)
            added_any = True
            print(f"Опубліковано: {title}")

    if added_any:
        save_sent_ids(sent_list)
    else:
        print("Нових публікацій немає.")


if __name__ == "__main__":
    run()
