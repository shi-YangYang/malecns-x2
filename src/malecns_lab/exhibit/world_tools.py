"""Allowlisted public observations. No visitor text, credentials or robot state goes on the wire."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from http.client import HTTPException
import json
import math
import re
from threading import Lock
import time
from urllib import request, parse
import xml.etree.ElementTree as ET

from .agent_policy import blocked, needs_staff

WEATHER = "venue_weather"
NEWS = "science_news"
DESCRIPTIONS = {
    WEATHER:"只读：查询已配置的展馆当前温度和降水，返回来源与时间。不是观众定位或未来预报，不接收城市、网址或指令。",
    NEWS:"只读：按界面语言取中国科学院或 NASA 在近两周发布的科学快讯，含标题、日期和来源。不能触发机器人。",
}


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url):
    req = request.Request(url, headers={"User-Agent": "MaleCNS-Exhibit/1.0", "Accept-Encoding": "identity"})
    with request.build_opener(NoRedirect()).open(req, timeout=4) as response:
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError("Oversized feed")
    return data


def intent(text):
    if re.search(r"天气|气温|下雨|带伞|外面冷不冷|\b(weather|temperature|forecast|raining|umbrella)\b", text, re.I):
        return WEATHER
    if re.search(r"新闻|新鲜事|科学快讯|科技快讯|\b(news|headlines?)\b", text, re.I):
        return NEWS
    return None


class WorldTools:
    def __init__(self, cfg, *, read=fetch):
        self.read = read
        self.venue = cfg.get("X2_VENUE_NAME") or "展馆"
        try:
            lat, lon = (float(cfg[k]) for k in ("X2_VENUE_LATITUDE","X2_VENUE_LONGITUDE"))
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
            self.coords = (round(lat, 4), round(lon, 4))
        except (ValueError, KeyError, TypeError):
            self.coords = None
        self.cache = {}
        self.lock = Lock()

    def lookup(self, name, lang="zh"):
        if name not in (WEATHER, NEWS):
            raise ValueError("Unknown public source")
        key = (name, lang if name == NEWS else "")
        with self.lock:
            now = time.monotonic()
            if key in self.cache and now < self.cache[key][0]:
                return dict(self.cache[key][1])
            try:
                item = self.weather() if name == WEATHER else self.news(lang)
                ttl = 600 if name == WEATHER else 1800
            except (ValueError, KeyError, TypeError, IndexError, OSError, OverflowError, ET.ParseError,
                    HTTPException):
                item = {"available": False, "kind": name}
                ttl = 30
            self.cache[key] = (now + ttl, item)
            return dict(item)

    def weather(self):
        if self.coords is None:
            raise ValueError("Venue coordinates not configured")
        params = parse.urlencode(dict(latitude=self.coords[0], longitude=self.coords[1],
                                      current="temperature_2m,precipitation", timezone="GMT"))
        record = json.loads(self.read("https://api.open-meteo.com/v1/forecast?" + params))["current"]
        stamp = datetime.fromisoformat(record["time"]).replace(tzinfo=timezone.utc)
        temp, precip = record["temperature_2m"], record["precipitation"]
        if not (-900 <= time.time()-stamp.timestamp() <= 7200 and
                all(type(v) in (float,int) and math.isfinite(v) for v in (temp, precip)) and -90 <= temp <= 65 and precip >= 0):
            raise ValueError("No current measurement")
        return dict(available=True, kind=WEATHER, venue=self.venue, celsius=temp, precip_mm=precip,
                    time=stamp.isoformat(), source="Open-Meteo", url="https://open-meteo.com/")

    def news(self, lang):
        if lang != "en":
            url = "https://www.cas.cn/syky/"
            page = self.read(url).decode("utf8")
            # Only entries in the dated research index, not navigation or arbitrary external links.
            rows = re.finditer(r'<li>\s*<a\s+href="(\./\d{6}/t\d{8}_\d+\.shtml)"[^>]*?title="([^"<>]+)"[^>]*>[^<]*</a>\s*<span>\s*(\d{4})年(\d{2})月(\d{2})日', page, re.I)
            for href, title, y, m, d in (r.groups() for r in rows):
                stamp = datetime.fromisoformat(f"{y}-{m}-{d}T00:00:00+08:00")
                title = unescape(title).strip()
                if (0 <= time.time()-stamp.timestamp() <= 14*86400 and 2 <= len(title) <= 180
                        and not blocked(title) and not needs_staff(title)):
                    return dict(available=True,kind=NEWS,title=title,url=parse.urljoin(url,href),source="中国科学院",time=stamp.isoformat())
            raise ValueError("No recent research update")
        data = self.read("https://www.nasa.gov/feed/")
        if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
            raise ValueError("Unsupported feed")
        for row in ET.fromstring(data).findall("./channel/item"):
            title = " ".join((row.findtext("title") or "").split())
            link = row.findtext("link") or ""
            try:
                stamp = parsedate_to_datetime(row.findtext("pubDate") or "")
            except (ValueError, TypeError):
                continue
            if (not 0 <= time.time()-stamp.timestamp() <= 14*86400 or not re.fullmatch(r"https://(?:www\.)?nasa\.gov/[^\s<>]+", link)
                    or not 2 <= len(title) <= 220 or blocked(title) or needs_staff(title)):
                continue
            return dict(available=True, kind=NEWS, title=title, url=link, source="NASA", time=stamp.isoformat())
        raise ValueError("No recent eligible story")

    @staticmethod
    def describe(item, lang):
        en = lang == "en"
        if not item["available"]:
            return (("There’s no verified weather reading for the venue right now." if en else "我现在查不到展馆的可靠天气数据。")
                    if item["kind"] == WEATHER else ("I couldn’t verify a recent science headline." if en else "我暂时没查到能核实日期的科学新闻。"))
        stamp = item["time"][:16].replace("T", " ")
        if item["kind"] == WEATHER:
            return (f"Open-Meteo, {stamp} UTC: {item['venue']}, {item['celsius']} °C; precipitation {item['precip_mm']} mm." if en else
                    f"Open-Meteo 在 {stamp} UTC 的数据：{item['venue']}气温 {item['celsius']}°C，降水量 {item['precip_mm']} 毫米。")
        return (f"NASA · {stamp[:10]}: {item['title']}" if en else f"{item['source']}，{stamp[:10]}：{item['title']}。")
