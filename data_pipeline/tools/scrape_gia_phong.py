"""Đọc lại các nguồn giá đã ghép với danh mục Travelana. Chạy python scrape_gia_phong.py --help."""
import argparse
import csv
import re
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from lxml import html

ROOT = Path(__file__).resolve().parent
INPUT = ROOT.parent / 'data' / 'enrichment' / '20261203'
HOSTS = {
    "Vietnam Booking": "www.vietnambooking.com",
    "Hotelmix": "hotelmix.vn",
    "StayNow": "staynow.vn",
    "Everland": "www.everlandhotel.com.vn",
    "Dalat.vn": "dalat.vn",
}


def clean(text):
    return unicodedata.normalize("NFC", " ".join(text.split()))


def content(element, xpath):
    return clean(" ".join(element.xpath(xpath)))


def positive_amount(text):
    if not re.fullmatch(r"(?:[0-9]{1,3}(?:[., ]\d{3})+|\d+)", text):
        raise ValueError("Định dạng giá đã thay đổi")
    value = int(re.sub(r"\D", "", text))
    if value <= 0:
        raise ValueError("Trang hiển thị 0 hoặc thiếu giá")
    return value


def checked_match(pattern, text):
    match = re.fullmatch(pattern, clean(text), re.I)
    if not match:
        raise ValueError("Chưa đọc được đúng đơn vị VND mỗi đêm")
    return positive_amount(match[1].strip())


def check_name(actual, expected):
    if not actual or clean(actual).casefold() != clean(expected).casefold():
        raise ValueError("Tên trên nguồn đã đổi hoặc thiếu, cần đối chiếu")


def read_rate(tree, row):
    source = row["source"]
    target = row["source_name"]
    if source == "Vietnam Booking":
        heads = tree.xpath('//h1/ancestor::tr[1][.//*[contains(@class,"price-room-from")]]')
        if len(heads) != 1:
            raise ValueError("Thiếu khối giá chính của khách sạn")
        header = heads[0]
        check_name(content(header, ".//h1//text()"), target)
        label = content(header, './/*[contains(@class,"price-room-from")]//text()')
        if "giá phòng từ" not in label.casefold():
            raise ValueError("Nhãn loại giá đã đổi")
        shown = content(header, './/*[contains(@class,"price-medium")]//text()')
        return checked_match(r"([\d., ]+)\s*(?:VND|VNĐ|₫|đ)\s*/\s*đêm", shown)
    if source == "Hotelmix":
        cards = tree.xpath('//*[@id=$key]', key="hotel-" + row["source_key"])
        if len(cards) != 1:
            raise ValueError("Khách sạn đã chuyển trang hoặc thiếu mã trên trang")
        card = cards[0]
        check_name(content(card, './/*[contains(@class,"hotel-card__title")]//text()'), target)
        shown = content(card, './/*[contains(@class,"price-content")]//text()')
        return checked_match(r"Từ\s*VND\s*([\d., ]+)\s*/\s*đêm", shown)
    if source == "StayNow":
        check_name(content(tree, "//h1//text()"), target)
        title = content(tree, "//title/text()")
        price = re.search(r"giá từ\s*:?\s*([\d., ]+)\s*đ\s*/\s*đêm", title, re.I)
        if not price:
            raise ValueError("Tiêu đề thiếu giá từ theo đêm")
        return positive_amount(price[1].strip())
    if source == "Everland":
        if "Everland Hotel" not in content(tree, "//title/text()"):
            raise ValueError("Tên cơ sở đã đổi")
        for group in tree.xpath("//fieldset"):
            if "per room / night" not in clean(group.text_content()):
                continue
            for label in group.xpath(".//label"):
                parts = [clean(t) for t in label.itertext() if clean(t)]
                if parts and parts[0] == row["room_type"]:
                    return checked_match(r"([\d., ]+)\s*₫", parts[-1])
        raise ValueError("Thiếu hạng phòng hoặc nhãn giá theo đêm")
    if source == "Dalat.vn":
        title = content(tree, "//title/text()") + " " + content(tree, "//h1//text()")
        if target.casefold() not in title.casefold():
            raise ValueError("Tên trên cổng du lịch cần kiểm tra")
        for header in tree.xpath("//h4"):
            line = clean(header.text_content())
            m = re.fullmatch(r"([\d., ]+)\s*đ\s*/\s*1\s*(?:đêm|night)\s*(.+)", line, re.I)
            if m and clean(m[2]) == row["room_type"]:
                return positive_amount(m[1].strip())
        raise ValueError("Thiếu giá hoặc hạng phòng trên cổng du lịch")
    raise ValueError("Nguồn cần đọc và đối chiếu thủ công")


def load_csv(name):
    with (INPUT / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def get_page(url, source):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != HOSTS.get(source):
        raise ValueError("Tên miền cần được kiểm tra thủ công")
    headers = {"User-Agent": "TravelanaDataStudy/1.0", "Accept-Language": "vi-VN,vi;q=0.9"}
    with urlopen(Request(url, headers=headers), timeout=25) as response:
        if urlsplit(response.url).hostname != parsed.hostname:
            raise ValueError("Trang đã chuyển tên miền")
        return html.fromstring(response.read(), parser=html.HTMLParser(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description="Đọc lại giá phòng theo danh sách nguồn đã đối chiếu.")
    parser.add_argument("--hotel", help="Lọc theo mã cũ, ví dụ H0363")
    parser.add_argument("--source", choices=sorted(HOSTS), help="Chỉ đọc một nguồn")
    args = parser.parse_args()
    hotels = {r["place_id"]: r["external_id"] for r in load_csv("Travelana_1188.csv") if r["kind"] == "hotel"}
    rows = [r for r in load_csv("gia_phong.csv") if
            (not args.hotel or args.hotel == r["external_id"]) and
            (not args.source or args.source == r["source"])]
    if not rows:
        parser.error("Chưa có nguồn giá phù hợp với bộ lọc. Xem Travelana_1188.csv.")
    if any(hotels.get(r["place_id"]) != r["external_id"] for r in rows):
        parser.error("Mã khách sạn nằm ngoài danh mục hoặc cặp mã không khớp.")
    rows.sort(key=lambda r: (r["source_url"], r["place_id"]))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = ROOT / f"gia_doc_lai_{stamp}.csv"
    previous = None
    success = 0
    with output.open("x", encoding="utf-8-sig", newline="") as stream:
        columns = ["place_id","external_id","name","room_type","source","source_url",
                   "old_vnd","new_vnd","unit","checked_at_utc","status","reason"]
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            url = row["source_url"]
            if previous != url:
                if previous is not None:
                    time.sleep(1)
                previous = url
                try:
                    page = get_page(url, row["source"])
                    error = ""
                except Exception as exc:
                    page, error = None, str(exc)
            try:
                if page is None:
                    raise ValueError(error)
                price = read_rate(page, row)
                status, reason = "candidate", ""
                success += 1
            except (ValueError, TypeError, IndexError) as exc:
                price, status, reason = "", "review", str(exc)
            result = {k: row.get(k, "") for k in columns}
            result.update(old_vnd=row["amount_vnd"], new_vnd=price, status=status,
                          reason=reason, checked_at_utc=datetime.now(timezone.utc).isoformat())
            writer.writerow(result)
            stream.flush()
    print(f"Đọc được {success}/{len(rows)} mức giá. Kết quả tại {output}")


if __name__ == "__main__":
    main()
