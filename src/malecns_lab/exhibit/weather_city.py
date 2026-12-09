"""City-level weather lookup; never geocode coordinates, addresses or whole chat messages."""
from dataclasses import dataclass
import json
import math
import re
import unicodedata
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

@dataclass(frozen=True)
class City:
    name: str
    en: str
    lat: float
    lon: float
    zone: str
    country: str

SHENZHEN = City("深圳","Shenzhen",22.54,114.06,"Asia/Shanghai","CN")
CITY_FIELD = {"type":"string","minLength":1,"maxLength":48,
              "description":"只填城市名；同名时可以加国家代码，如 London, GB。没指定城市才省略（默认深圳）。"}


def parts(raw):
    if not isinstance(raw,str) or not 1<=len(raw)<=48:
        return None
    s=unicodedata.normalize("NFKC",raw).strip()
    m=re.fullmatch(r"([^,]+?)(?:,\s*([a-zA-Z]{2}))?",s)
    if not m:return None
    name=" ".join(m[1].split())
    if (not name or len(name.split())>5 or not name[0].isalpha() or
            any(not (c.isalpha() or c in " -'’·.") for c in name) or
            re.search(r"街道|大道|小区|门牌|楼|住址|详细地址|手机号|身份证|我的|我住|\b(?:street|avenue|apartment|password)\b",name,re.I)):
        return None
    return name,(m[2] or "").upper()


def norm(name):
    return unicodedata.normalize("NFC",name).casefold().removesuffix("市").strip()


def locate(raw,read):
    if raw is None: return SHENZHEN,None
    fields=parts(raw)
    if not fields:return None,{"reason":"specify_city_only"}
    name,country=fields
    if norm(name) in ("深圳","shenzhen") and country in ("","CN"): return SHENZHEN,None
    lang="zh" if re.search(r"[\u3400-\u9fff]",name) else "en"
    query={"name":name.removesuffix("市") or name,"language":lang,"count":20}
    if country:query["countryCode"]=country
    data=json.loads(read("https://geocoding-api.open-meteo.com/v1/search?"+urlencode(query)))
    if not isinstance(data,dict) or data.get("error"): raise ValueError("Invalid geocoder response")
    matches=[]
    for row in data.get("results",[]):
        if not isinstance(row,dict):continue
        code=row.get("country_code","")
        if (not str(row.get("feature_code","")).startswith("PPL") or (country and code!=country)
                or norm(str(row.get("name","")))!=norm(name)):continue
        lat,lon=row.get("latitude"),row.get("longitude")
        if not all(type(x) in (float,int) and math.isfinite(x) for x in (lat,lon)) or not (-90<=lat<=90 and -180<=lon<=180):continue
        zone=row.get("timezone")
        if not isinstance(zone,str):continue
        ZoneInfo(zone)
        matches.append((row,City(row["name"],row["name"],lat,lon,zone,code)))
    if not matches:return None,{"reason":"city_not_found","requested_city":raw}
    # No fuzzy substitution or silent cross-country guesses. Distinguish actual same-name towns.
    capitals=[pair for pair in matches if pair[0]["feature_code"]=="PPLC"]
    if len(capitals)==1 and not (len(matches)>1 and country==""):return capitals[0][1],None
    matches.sort(key=lambda pair:pair[0].get("population") or 0, reverse=True)
    top,city=matches[0]
    known={v.country for _,v in matches}
    if len(known)>1 and not country and len(capitals)==1 and (capitals[0][0].get("population") or 0)>1000000:
        return capitals[0][1],None
    if len(matches)>1 and (top.get("population") or 0)>=max(1_000_000,10*(matches[1][0].get("population") or 0)):
        return city,None
    if len(matches)>1 and (len(known)>1 or (top.get("population") or 0)<max(1,5*(matches[1][0].get("population") or 0))):
        return None,{"reason":"ambiguous_city","requested_city":raw,"candidates":
                     list(dict.fromkeys(f"{v.name}, {r.get('admin1','')} ({v.country})" for r,v in matches))[:5]}
    return city,None
