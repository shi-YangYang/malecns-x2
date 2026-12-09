"""Bind short weather requests to a city and day. Unrecognized qualifiers are not a venue default."""
import re
from .weather_city import parts
from . import world_dates as dates

_DATE=re.compile(r'\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日号]?|\d{1,2}月\d{1,2}[日号]?|(?:下下|下个?|本|这个?)?(?:周|星期|礼拜)[一二三四五六日天]|(?:\d{1,3}|[一二两三四五六七八九十])天(?:之|以)?后|大后天|后天|明天|明日|今天|今日|今晚|昨天|昨日|\bday after tomorrow\b|\b(?:today|tonight|tomorrow|yesterday)\b|\bin \d{1,3} days?\b|\b(?:(?:next|this) )?(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|\b(?:'+'|'.join(dates._MONTHS)+r')\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?',re.I)
_WORDS=re.compile(r'天气(?:预报|如何|情况)?|天[气氣]|气温|会不会下雨|会下雨|有没有雨|会.{0,1}雨|下雨|降雨(?:概率)?|温度|要不要带伞|需要带伞|带伞|外面冷不冷|冷不冷|热不热|预报|\b(?:weather(?: forecast)?|forecast|temperature|rain(?:ing)?|umbrella|cold|hot)\b',re.I)
_PREFIX=re.compile(r"^(?:(?:目前|现在|我想(?:问问|知道|查)|能不能|能否|可以|请问|请|帮我|查(?:一?下|一查|查)?|看看|告诉我|那(?:么)?|至于|在)|(?:how(?:'s| is)|what(?:'s| is)|will it|is it|tell me|please|check|the|like|about|what about|how about|and|for|in|on)\b)[\s，,]*",re.I)
_SUFFIX=re.compile(r"(?:怎么样|如何|是什么|是多少|现在|目前|有没有|大概多少度|多少度|好不好|能不能|会不会|呢|吗|么|吧|的|有|会|[\s,，。.!！?？]+)$")
_HERE={"当地","这里","这儿","展馆","展台","现在","附近","室外","外面","本地","here","outside","locally","now","at the venue"}


def _parse(q):
    phrase=_DATE.search(q)
    day=phrase[0] if phrase else None
    q=_DATE.sub(' ',q)
    q=_WORDS.sub(' ',q).strip()
    # After removing the weather and calendar expressions, what remains must be a city,
    # not an entire utterance sent to a geocoder.
    for _ in range(12):
        prev=q
        q=_SUFFIX.sub('',_PREFIX.sub('',q)).strip()
        if q==prev:break
    if not q or q.casefold() in _HERE:return None,day
    return (q if parts(q) and not re.search(r'怎么|什么|想知道|我|请|帮|能否|\b(?:should|would|could|my|is|will|like)\b',q,re.I) else False),day


def bind(q, recent, intent, current, forecast):
    prior=None
    for turn in recent:
        if turn["role"]!="user":continue
        prior=_bind_one(turn["content"].casefold().strip(" ?？。!！"),prior,intent,current,forecast)
    return _bind_one(q,prior,intent,current,forecast)


def _bind_one(q, prior, intent, current, forecast):
    kind=intent(q)
    if kind not in (current,forecast):
        if re.search(r"移动|前进|倒退|右转|左转|转向|机器人|脑区|细胞|你是谁|\b(?:move|turn|dance)\b",q,re.I):return None
        if not prior or not re.fullmatch(r"(?:那.{1,48}呢|[\u3400-\u9fff]{2,8}呢|(?:what|how) about [^?]{1,48}|(?:那|and )?(?:"+_DATE.pattern+r")(?:呢)?)",q,re.I):return None
    city,day=_parse(q)
    old=prior[1] if prior and isinstance(prior[1],dict) else {}
    if not kind:
        if day is None:day=old.get("date")
        kind=forecast if day else current
    elif day:kind=forecast
    if city is None and prior and (not intent(q) or re.match(r'那|and |what about',q,re.I)):
        city=old.get("city")
    if city is False or (not city and old.get("reason") and not intent(q)):
        return kind,{"reason":"specify_city_only"}
    args={"city":city} if city else {}
    if kind==forecast:
        if not day or dates.resolve(day) in (None,"invalid"):
            return kind,{**args,"reason":"specify_one_valid_date"}
        args["date"]=day if city else dates.resolve(day)
    return kind,args
