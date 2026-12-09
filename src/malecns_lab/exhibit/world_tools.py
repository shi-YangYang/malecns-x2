"""Allowlisted public observations. Only city names, coordinates and dates go to the approved weather endpoints."""
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from http.client import HTTPException
import json
import math
import re
from threading import Lock
import time
from urllib import request, parse
from zoneinfo import ZoneInfoNotFoundError
import xml.etree.ElementTree as ET

from . import visitor_interactions as games
from . import world_dates as dates
from . import weather_city as cities
from .agent_policy import blocked, needs_staff

WEATHER = "venue_weather"
NEWS = "science_news"
FORECAST = "venue_forecast"
# City-level queries only; the default is the venue, never visitor geolocation.
CACHE_SECONDS = {WEATHER:600, NEWS:1800, FORECAST:3600, games.QUIZ:180, games.COMPARE:180}
DESCRIPTIONS = {
    WEATHER:"只读：查询指定城市当前温度和降水。没有城市才默认深圳，查不到不替换。",
    FORECAST:"只读：按城市和当地日期查天气预报。日期支持 YYYY-MM-DD 或明天/tomorrow 等当地日历表达。无城市时默认深圳，不猜相近城市。",
    NEWS:"只读：按界面语言取中科院或 NASA 近两周的科学快讯，含标题、日期和来源。",
    games.QUIZ:"玩猜脑区：按视觉、朝向或步态选线索，choice=ask 时出题不揭晓，观众选了脑区后才判题。",
    games.COMPARE:"比较展台图谱中两个细胞类型的样本数和编号，不推断全脑总数或功能差异。",
}
_PARAMS = {**games.PARAMS, WEATHER:{"city":cities.CITY_FIELD},
           FORECAST:{"date":{"type":"string","maxLength":40},"city":cities.CITY_FIELD}}


def read_schema(name, *, autonomous=False):
    props=dict(_PARAMS.get(name, {})); desc=DESCRIPTIONS[name]
    if name==FORECAST:
        start=dates.today()
        desc+=f" 所选城市当天起可查 {dates.HORIZON} 天；展馆今天是 {start}。"
    if autonomous and name==games.QUIZ:
        props["choice"]={"type":"string","enum":["ask"]}
    return {"type":"function","function":{"name":name,"description":desc,"parameters":{
        "type":"object","properties":props,"required":[k for k in props if k!="city"],"additionalProperties":False}}}


def valid_args(name, args, *, autonomous=False):
    schema=read_schema(name,autonomous=autonomous)["function"]["parameters"]
    props=schema["properties"]
    if not isinstance(args,dict) or not set(schema["required"])<=args.keys()<=props.keys(): return False
    for k,v in args.items():
        if not isinstance(v,str) or len(v)>props[k].get("maxLength",40):return False
        if k=="city" and not cities.parts(v):return False
        if "enum" in props[k] and v not in props[k]["enum"]:return False
        if "pattern" in props[k] and not re.fullmatch(props[k]["pattern"],v):return False
    return True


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
    weather = re.search(r"天气|气温|下雨|会.{0,2}雨|降雨|带伞|冷不冷|热不热|温度|预报|\b(weather|temperature|forecast|rain(?:ing)?|umbrella|cold|hot)\b", text, re.I)
    if weather and (dates.resolve(text) or re.search(r"预报|forecast|哪天|哪一天|周末|下周", text, re.I)):
        return FORECAST
    if weather:
        return WEATHER
    if re.search(r"新闻|新鲜事|科学快讯|科技快讯|\b(news|headlines?)\b", text, re.I):
        return NEWS
    return None


class WorldTools:
    def __init__(self, cfg, *, read=fetch):
        self.read = read
        self.venue, self.coords = cities.SHENZHEN.name, (cities.SHENZHEN.lat,cities.SHENZHEN.lon)
        self.cache = {}
        self.locations = {}
        self.lock = Lock()

    def lookup(self, name, lang="zh", **args):
        if name not in CACHE_SECONDS:
            raise ValueError("Unknown public source")
        if not valid_args(name,args):
            return {"available":False,"kind":name,"reason":"invalid_arguments"}
        if name in games.PARAMS:
            return games.activity(name,args,lang)
        city=cities.SHENZHEN
        try:
            if name in (FORECAST,WEATHER) and "city" in args:
                raw=args["city"]; key=raw.casefold()
                entry=self.cached(self.locations,key)
                if entry is None:
                    entry=cities.locate(raw,self.read)
                    self.remember(self.locations,key,entry,86400 if entry[0] else 120)
                city,error=entry
                if error:return {"available":False,"kind":name,**error,"guidance":"Report the lookup result or ask to disambiguate. Do not provide another city's weather."}
            day=None
            if name==FORECAST:
                start=dates.today() if city.zone==dates.ZONE else dates.today(city.zone)
                day=dates.resolve(args["date"],start)
                if day in (None,"invalid"):return dict(available=False,kind=name,reason="invalid_date",venue=city.name)
                if not start<=date.fromisoformat(day)<start+timedelta(days=dates.HORIZON):
                    return dict(available=False,kind=name,reason="outside_forecast_window",requested_date=day,
                                earliest=str(start),latest=str(start+timedelta(days=dates.HORIZON-1)),venue=city.name)
            key=(name,lang if name==NEWS else "",city,day)
            cached=self.cached(self.cache,key)
            if cached is not None:return dict(cached)
            try:
                item=self.news(lang) if name==NEWS else self.weather(city) if name==WEATHER else self.daily(day,city)
            except (ValueError,KeyError,TypeError,IndexError,OSError,OverflowError,ET.ParseError,HTTPException,ZoneInfoNotFoundError):
                item={"available":False,"kind":name,"reason":"source_unavailable"}
                if name!=NEWS:item.update(venue=city.name,requested_date=day)
            self.remember(self.cache,key,item,CACHE_SECONDS[name] if item["available"] else 30)
            return dict(item)
        except (ValueError,KeyError,TypeError,IndexError,OSError,OverflowError,HTTPException,ZoneInfoNotFoundError):
            return dict(available=False,kind=name,reason="city_lookup_unavailable",requested_city=args.get("city"))

    def cached(self, store, key):
        with self.lock:
            row=store.get(key)
            return row[1] if row and time.monotonic()<row[0] else None

    def remember(self, store, key, value, ttl):
        with self.lock:
            if len(store)>=256:store.pop(next(iter(store)))
            store[key]=(time.monotonic()+ttl,value)

    def weather(self, city):
        params = parse.urlencode(dict(latitude=city.lat, longitude=city.lon,
                                      current="temperature_2m,precipitation", timezone="GMT"))
        record = json.loads(self.read("https://api.open-meteo.com/v1/forecast?" + params))["current"]
        stamp = datetime.fromisoformat(record["time"]).replace(tzinfo=timezone.utc)
        temp, precip = record["temperature_2m"], record["precipitation"]
        if not (-900 <= time.time()-stamp.timestamp() <= 7200 and
                all(type(v) in (float,int) and math.isfinite(v) for v in (temp, precip)) and -90 <= temp <= 65 and precip >= 0):
            raise ValueError("No current measurement")
        return dict(available=True, kind=WEATHER, venue=city.name,city_en=city.en,country=city.country,celsius=temp, precip_mm=precip,
                    time=stamp.isoformat(), source="Open-Meteo", url="https://open-meteo.com/")

    def daily(self, day, city):
        fields=("temperature_2m_min","temperature_2m_max","precipitation_probability_max")
        query=parse.urlencode(dict(latitude=city.lat,longitude=city.lon,timezone=city.zone,
                                   start_date=day,end_date=day,daily=",".join(fields)))
        data=json.loads(self.read("https://api.open-meteo.com/v1/forecast?"+query))
        daily=data["daily"]
        if daily["time"]!=[day] or data["timezone"]!=city.zone:
            raise ValueError("Forecast date or timezone mismatch")
        low,high,chance=values=[daily[k][0] for k in fields]
        if (not all(type(v) in (int,float) and math.isfinite(v) for v in values)
                or not -90<=low<=high<=65 or not 0<=chance<=100):
            raise ValueError("Invalid forecast")
        return dict(available=True,kind=FORECAST,source="Open-Meteo",time=day,venue=city.name,city_en=city.en,country=city.country,
                    url="https://open-meteo.com/",min_c=low,max_c=high,rain_pct=chance)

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
            if item["kind"] in (WEATHER,FORECAST):
                place=item.get("requested_city") or item.get("venue") or ("the venue" if en else "展馆")
                if item.get("reason")=="ambiguous_city":
                    return (f"Which {place} did you mean? " if en else f"你指的是哪个{place}？")+ " / ".join(item["candidates"])
                return f"I couldn’t verify the weather for {place}." if en else f"我查不到{place}的可靠天气数据。"
            return "I couldn’t verify a recent science headline." if en else "我暂时没查到能核实日期的科学新闻。"
        if item["kind"] in games.PARAMS:
            return games.describe(item,en)
        stamp = item["time"][:16].replace("T", " ")
        place=item.get("city_en" if en else "venue") or item.get("venue")
        if item["kind"] == FORECAST:
            return (f"{place}, {stamp}: {item['min_c']} to {item['max_c']} °C, with a peak rain chance of {item['rain_pct']}% (Open-Meteo)." if en else
                    f"按 Open-Meteo 的预报，{place} {stamp} 预计 {item['min_c']} 到 {item['max_c']} 度，最高降雨概率 {item['rain_pct']}%。")
        if item["kind"] == WEATHER:
            return (f"Open-Meteo, {stamp} UTC: {place}, {item['celsius']} °C; precipitation {item['precip_mm']} mm." if en else
                    f"Open-Meteo 在 {stamp} UTC 的数据：{item['venue']}气温 {item['celsius']}°C，降水量 {item['precip_mm']} 毫米。")
        return (f"NASA · {stamp[:10]}: {item['title']}" if en else f"{item['source']}，{stamp[:10]}：{item['title']}。")
