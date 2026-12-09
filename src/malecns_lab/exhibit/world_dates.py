"""Resolve a single forecast day against the venue's civil calendar, never the host's."""
from datetime import date, datetime, timedelta
import re
import time
from zoneinfo import ZoneInfo

ZONE = "Asia/Shanghai"
HORIZON = 16
_WEEK = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december")


def today(zone=ZONE):
    return datetime.fromtimestamp(time.time(), ZoneInfo(zone)).date()


def resolve(text, base=None):
    """Return ISO, None for unspecified, or 'invalid' for an impossible calendar date."""
    base = base or today()
    q = text.lower()
    def calendar_day(y, m, d):
        try:
            return date(int(y or base.year), int(m), int(d)).isoformat()
        except ValueError:
            return "invalid"
    match = re.search(r'(?<!\d)(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})(?!\d)', q)
    if match:
        return calendar_day(*match.groups())
    match = re.search(r'(\d{1,2})月(\d{1,2})(?:日|号)?', q)
    if match:
        m,d = map(int, match.groups())
        return calendar_day(base.year + (m == 1 and base.month == 12), m, d)
    match = re.search(r'\b('+'|'.join(_MONTHS)+r')\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b', q)
    if match:
        m = _MONTHS.index(match[1])+1
        return calendar_day(match[3] or base.year + (m == 1 and base.month == 12),m,match[2])
    relative=re.search(r'(?:(\d{1,3}|[一二两三四五六七八九十])\s*天(?:之|以)?后|\bin (\d{1,3}) days?\b)',q)
    if relative:
        n=relative[1] or relative[2]
        offset=int(n) if n.isascii() else (2 if n=="两" else "零一二三四五六七八九十".index(n))
        return (base+timedelta(days=offset)).isoformat()
    for pattern, offset in ((r'大后天',3),(r'后天|day after tomorrow',2),(r'明天|明日|\btomorrow\b',1),
                            (r'今天|今日|今晚|\btoday\b|\btonight\b',0),(r'昨天|昨日|\byesterday\b',-1)):
        if re.search(pattern, q):
            return (base + timedelta(days=offset)).isoformat()
    zh = re.search(r'(下下|下个?|本|这(?:个)?)?(?:周|星期|礼拜)([一二三四五六日天])', q)
    en = re.search(r'\b(next |this )?('+'|'.join(_WEEK)+r')\b', q)
    if zh or en:
        day = min("一二三四五六日天".index(zh[2]),6) if zh else _WEEK.index(en[2])
        prefix = (zh or en)[1] or ""
        delta = day-base.weekday()
        if prefix.startswith(('下','next')):
            delta += 14 if prefix == '下下' else 7
        elif not prefix:
            delta %= 7
        return (base+timedelta(days=delta)).isoformat()
    return None
