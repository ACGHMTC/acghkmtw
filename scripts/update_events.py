import html as html_lib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

CF_ACCOUNT_ID = os.environ.get("CF_ACCOUNT_ID", "").strip()
CF_API_TOKEN = os.environ.get("CF_API_TOKEN", "").strip()

DATA_PATH = "data/events.json"
HKT = timezone(timedelta(hours=8))

# 1. 每年固定舉辦的官方網站直連清單（最高優先順序）
# 格式：(地區, 主辦/活動名稱, 官網網址, 預設分類, 是否直接抓取HTML)
OFFICIAL_SITES = [
    ("澳門", "LvUp ACG 澳門同人動漫節", "https://lvup-acg.com/", "大型漫展", True),
    ("澳門", "澳門同人節 MCF", "https://www.facebook.com/inMCF/", "同人即賣會", False),
    ("香港", "Rainbow Gala", "https://www.rainbow-gala.com/", "同人即賣會", True),
    ("香港", "動漫領域 AniTerritory", "https://aniterritory.weebly.com/", "同人即賣會", True),
    ("香港", "香港動漫電玩節 ACGHK", "https://ani-com.hk/", "大型漫展", True),
    ("香港", "Palette Ring 創繪祭", "https://palette-ring.com/", "同人即賣會", True),
    ("香港", "香港國際動漫展 Hong Kong Comic Con", "https://www.hkcomiccon.com/", "大型漫展", True),
    ("香港", "CON-CON Hong Kong", "https://www.con-con.asia/tc/index.aspx", "大型漫展", True),
    ("香港", "香港復古遊戲展覽", "https://videogame.org.hk/", "遊戲展覽", True),
    ("台灣", "台北國際動漫節 TICA", "https://www.ccpa.org.tw/tica/data.php?id=2403655&tpl=11", "大型漫展", True),
    ("台灣", "開拓動漫祭 Fancy Frontier", "https://www.f-2.com.tw/", "同人即賣會", True),
    ("台灣", "CWT 台灣同人誌販售會", "https://www.comicworld.com.tw/", "同人即賣會", True),
]

# 2. 專業 ACG 媒體與活動平台 RSS
DIRECT_RSS_FEEDS = [
    ("台灣", "巴哈姆特GNN", "https://gnn.gamer.com.tw/rss.xml?k=16"),
    ("台灣", "4Gamers", "https://www.4gamers.com.tw/rss/latest-news"),
    ("香港", "HK01 動漫/遊戲", "https://www.hk01.com/rss/zone/11"),
    ("香港", "Unwire.hk", "https://unwire.hk/feed/"),
    ("香港", "timable", "https://timable.com/hk/zh/event"),
    ("香港", "驚青網", "https://www.kchkd.com/news?category=%E5%B1%95%E8%A6%BD"),
]

# 3. 保留少量高精準備援關鍵字（預設不啟用）
ENABLE_GOOGLE_NEWS_FALLBACK = False
RSS_QUERIES = [
    ("香港", "香港 (同人 OR Rainbow Gala OR CON-CON OR 動漫節 OR 快閃店) (動漫 OR 遊戲) -股價 -財報"),
    ("澳門", "澳門 (動漫 OR 遊戲 OR 同人 OR 漫展 OR MCF OR LvUp ACG) -股價 -財報"),
    ("台灣", "台灣 (CWT OR FF OR 開拓動漫祭 OR 台北國際動漫節) -股價 -財報"),
    ("深圳", "深圳 (漫展 OR 動漫展 OR 遊戲展 OR 同人展) -股價 -財報"),
]

ACG_CORE_KEYWORDS = (
    "動漫", "acg", "同人", "cosplay", "cos", "遊戲", "電玩", "電競",
    "漫畫", "小說", "vtuber", "聲優", "二次元", "模型",
    "手辦", "玩具", "扭蛋", "一番賞", "快閃", "only", "cwt", "ff",
    "rg", "tica", "acghk", "g-eight", "mcf", "lvup", "palette ring", "con-con",
)

NON_EVENT_ARTICLE_KEYWORDS = (
    "番表", "試玩影片", "實機試玩", "影片公開", "影片亮相",
    "開箱影片", "介紹影片", "故事探討", "角色介紹", "版本更新",
)

COMMUNITY_FESTIVAL_NOISE = (
    "國際復康日", "社福", "暖冬市集", "過聖誕", "歡樂過聖誕",
    "新街坊", "母親節", "父親節", "中秋燈會", "年宵",
)

OVERSEAS_NOISE = (
    "馬來西亞", "吉隆坡", "kuala lumpur", "malaysia", "comic fiesta",
    "新加坡", "singapore", "afa", "日本", "東京", "大阪", "名古屋",
    "tokyo", "osaka", "韓國", "首爾", "釜山", "seoul", "泰國", "曼谷", "bangkok",
    "印尼", "雅加達", "jakarta", "菲律賓", "馬尼拉", "manila",
)

# --- 相關性閘門 + 評分 ---
# 閘門只睇標題同標籤，唔計自己 assign 嘅 category（否則誤分類會循環放行），
# 亦唔計 deadline_note / venue（周邊文字容易有鄰近活動嘅詞）。
STRONG_ACG_KEYWORDS = (
    "動漫", "漫展", "同人誌", "同人即賣會", "同人展", "cosplay", "coser",
    "電玩", "遊戲展", "聲優", "vtuber", "角色扮演", "模型展",
    "動漫節", "遊戲節", "comic con", "anime", "doujin",
)

# 已知主辦方：標題冇強詞都可以過閘門（例如 Palette Ring、CWT）
KNOWN_ORGANIZER_KEYWORDS = (
    "rainbow gala", "aniterritory", "動漫領域", "acghk", "palette ring",
    "創繪祭", "comic con", "con-con", "lvup", "澳門同人節", "tica",
    "台北國際動漫節", "fancy frontier", "開拓動漫祭", "cwt",
    "台灣同人誌販售會", "復古遊戲",
)

# 冇強詞但可能係 IP 特展／快閃：唔直接拒絕，入待審清單
REVIEW_SIGNAL_KEYWORDS = (
    "特展", "快閃", "期間限定", "合作店", "主題展", "only場", "only 場",
)

NEGATIVE_KEYWORDS = (
    "社區", "長者", "復康", "社福", "環保", "減碳", "手工市集",
    "親子嘉年華", "美食節", "聖誕市集", "倒數演唱會", "年宵", "燈會",
)

# 一般旅遊／活動日曆：來源本身可信，但收錄範圍太闊，相關性要扣分
GENERAL_CALENDAR_SOURCES = ("HappyMacao", "澳門旅遊局", "timable")
# 媒體 RSS：多數係新聞而唔係活動公告，扣少少分
MEDIA_RSS_SOURCES = ("巴哈姆特GNN", "4Gamers", "HK01 動漫/遊戲", "Unwire.hk", "驚青網", "GoogleNews")

REVIEW_QUEUE_PATH = "data/review_queue.json"
REJECTED_LOG_PATH = "data/rejected_log.json"


def now_hkt_str() -> str:
    return datetime.now(HKT).strftime("%Y-%m-%d %H:%M HKT")


def today_hkt_str() -> str:
    return datetime.now(HKT).strftime("%Y-%m-%d")


def one_year_later_hkt_str() -> str:
    return (datetime.now(HKT) + timedelta(days=365)).strftime("%Y-%m-%d")


def is_valid_iso_date(d: str) -> bool:
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}$", (d or "").strip()))


def normalize_category(cat: str) -> str:
    c = to_clean_str(cat)
    if c in ("同人即賣會", "同人即賣會/ONLY"):
        return "同人即賣會"
    if c in ("大型漫展", "綜合漫展"):
        return "大型漫展"
    if c in ("主題快閃", "遊戲與快閃", "動漫快閃／合作店"):
        return "動漫快閃／合作店"
    return c or "動漫快閃／合作店"


def ensure_cosplay_tag(tags: list, category: str, title: str = "", note: str = "") -> list:
    cleaned_tags = [to_clean_str(t) for t in (tags or []) if to_clean_str(t)]
    has_cos = any(t.lower() in ("cosplay", "cos", "coser") for t in cleaned_tags)
    combined = f"{title} {note}".lower()
    is_cos_event = (
        normalize_category(category) in ("同人即賣會", "大型漫展")
        or any(k in combined for k in ("cosplay", "coser", "角色扮演"))
    )
    if is_cos_event and not has_cos and len(cleaned_tags) < 6:
        cleaned_tags.append("Cosplay")
    return cleaned_tags[:6]


def normalize_event_dates(start_date: str, end_date: str) -> tuple[str, str]:
    """正規化起訖日期：處理單日活動或僅其中一邊有日期的情況，避免出現『近期公布 ～ YYYY-MM-DD』"""
    s = to_clean_str(start_date)
    e = to_clean_str(end_date)
    s_valid = is_valid_iso_date(s)
    e_valid = is_valid_iso_date(e)

    if s_valid and not e_valid:
        e = s
    elif e_valid and not s_valid:
        s = e
    elif not s_valid and not e_valid:
        s = "近期公布"
        e = "近期公布"

    if is_valid_iso_date(s) and is_valid_iso_date(e) and e < s:
        s, e = e, s

    return s, e


def is_noise_or_non_event(title: str, deadline_note: str = "", tags: list | None = None, venue: str = "") -> bool:
    """排除純番表/試玩影片報導、海外非四地活動，以及缺乏 ACG/遊戲/Cosplay 關聯的節慶、社福與社區活動"""
    t = to_clean_str(title).lower()
    n = to_clean_str(deadline_note).lower()
    v = to_clean_str(venue).lower()
    tag_str = " ".join(to_clean_str(x) for x in (tags or [])).lower()
    combined = f"{t} {v} {n} {tag_str}"

    if any(k in t for k in NON_EVENT_ARTICLE_KEYWORDS):
        return True

    if any(k in combined for k in OVERSEAS_NOISE):
        return True

    has_acg_keyword = any(k in combined for k in ACG_CORE_KEYWORDS)
    if any(k in combined for k in COMMUNITY_FESTIVAL_NOISE) and not has_acg_keyword:
        return True

    return False


def assess_relevance(
    title: str,
    tags: list | None = None,
    deadline_note: str = "",
    venue: str = "",
    source_name: str = "",
    is_official: bool = False,
    official_url: str = "",
    start_date: str = "",
    region: str = "",
) -> tuple[str, int, list]:
    """
    先強詞閘門、再評分。
    回傳 (decision, score, reasons)，decision 為 "publish" / "review" / "reject"。
    - 閘門：標題或標籤有強 ACG 詞，或已知主辦方，或官方來源，先入評分；
      冇強詞但有特展／快閃等訊號入待審；兩樣都冇直接拒絕。
    - 評分：決定自動刊登定待審，唔再決定「係唔係 ACG 活動」。
    """
    t = to_clean_str(title).lower()
    tag_str = " ".join(to_clean_str(x) for x in (tags or [])).lower()
    note = to_clean_str(deadline_note).lower()
    reasons = []
    score = 0

    strong_in_title = [k for k in STRONG_ACG_KEYWORDS if k in t]
    strong_in_tags = [k for k in STRONG_ACG_KEYWORDS if k in tag_str]
    known_organizer = [k for k in KNOWN_ORGANIZER_KEYWORDS if k in t]
    review_signals = [k for k in REVIEW_SIGNAL_KEYWORDS if k in t or k in tag_str]

    gate_pass = bool(strong_in_title or strong_in_tags or known_organizer or is_official)
    if not gate_pass:
        if review_signals:
            return "review", 20, [f"無強ACG詞，但有待審訊號：{','.join(review_signals)}"]
        return "reject", 0, ["標題與標籤均無強ACG詞，亦非已知主辦方／官方來源"]

    if strong_in_title:
        score += 40
        reasons.append(f"標題強詞：{','.join(strong_in_title)}")
    elif strong_in_tags:
        score += 30
        reasons.append(f"標籤強詞：{','.join(strong_in_tags)}")
    if known_organizer:
        score += 30
        reasons.append(f"已知主辦方：{','.join(known_organizer)}")
    if is_official:
        score += 30
        reasons.append("官方來源")
    if official_url:
        score += 10
        reasons.append("有官方連結")
    if is_valid_iso_date(to_clean_str(start_date)):
        score += 10
        reasons.append("有明確日期")
    venue_clean = to_clean_str(venue)
    if venue_clean and venue_clean != to_clean_str(region):
        score += 5
        reasons.append("有具體場地")

    negative_hits = [k for k in NEGATIVE_KEYWORDS if k in t or k in tag_str or k in note]
    if negative_hits:
        penalty = min(50, 25 * len(negative_hits))
        score -= penalty
        reasons.append(f"負面詞 -{penalty}：{','.join(negative_hits)}")
    if source_name in GENERAL_CALENDAR_SOURCES:
        score -= 20
        reasons.append("一般活動日曆來源 -20")
    elif source_name in MEDIA_RSS_SOURCES:
        score -= 10
        reasons.append("媒體RSS來源 -10")
    if not official_url and not is_official:
        score -= 5
        reasons.append("無官方連結 -5")

    if score >= 40:
        return "publish", score, reasons
    if score >= 20:
        return "review", score, reasons
    return "reject", score, reasons


def is_eligible_future_event(start_date: str, end_date: str) -> bool:
    """新活動收錄過濾：只抓今天起計一年內的未來活動，以及待定檔期（近期公布）"""
    s, e = normalize_event_dates(start_date, end_date)
    if s == "近期公布" or not is_valid_iso_date(s):
        return True

    today_str = today_hkt_str()
    max_str = one_year_later_hkt_str()
    effective_end = e if is_valid_iso_date(e) else s

    if effective_end < today_str:
        return False
    if s > max_str:
        return False
    return True


def to_clean_str(val) -> str:
    if val is None:
        return ""
    if isinstance(val, dict):
        parts = [to_clean_str(v) for v in val.values() if v is not None]
        return " ".join(p for p in parts if p).strip()
    if isinstance(val, list):
        parts = [to_clean_str(x) for x in val if x is not None]
        return " ".join(p for p in parts if p).strip()
    return str(val).strip()


def clean_deadline_note(note: str, max_len: int = 55) -> str:
    """清理制式免責聲明、移除冗長時段與重複句子，保護網址不被切斷，並控制在約50字以內"""
    text = to_clean_str(note)
    if not text or text in ("無", "None", "null"):
        return ""

    boilerplate_patterns = [
        r"活動場次[、,，]?內容規劃及攝影[、,，]?拍照等相關事宜[，,、]?以各家出版社公告為準[，,！!。]*",
        r"不便之處[，,、]?敬請見諒[！!。]*",
        r"售票資訊[、,，]?",
        r"以主辦單位(?:最新|官方)?公告為準[，,！!。]*",
    ]
    for pat in boilerplate_patterns:
        text = re.sub(pat, "", text)

    text = re.sub(r"\d{1,2}/\d{1,2}\s*[\(（][一二三四五六日][\)）]\s*\d{1,2}[:：]\d{2}\s*[~～-]\s*\d{1,2}[:：]\d{2}\s*", "", text)
    text = re.sub(r"\d{1,2}[:：]\d{2}\s*[~～-]\s*\d{1,2}[:：]\d{2}\s*", "", text)

    # 先保護 http:// 或 https:// 內的雙斜線，避免被 / 分割成 https: ； domain
    protected = re.sub(r"(https?:)//", r"\1__DBLSLASH__", text)
    parts = [p.strip(" /、，,；;。") for p in re.split(r"\s+/\s+|\n+|；", protected) if p.strip(" /、，,；;。")]

    unique_parts = []
    for p in parts:
        restored = p.replace("__DBLSLASH__", "//").strip()
        if len(restored) < 2:
            continue
        if any(restored in existing or existing in restored for existing in unique_parts):
            continue
        unique_parts.append(restored)

    merged = "；".join(unique_parts)
    merged = re.sub(r"\s+", " ", merged).strip(" ；;、，,")
    if len(merged) > max_len:
        merged = merged[: max_len - 1].rstrip(" ；;、，,") + "…"
    return merged


def get_web_sources():
    now = datetime.now(HKT)
    ym_curr = now.strftime("%Y%m")
    next_month_date = now.replace(day=28) + timedelta(days=4)
    ym_next = next_month_date.strftime("%Y%m")

    sources = [
        ("香港", "DoujinArk", "https://doujinark.hk/event"),
        ("香港", "AniHK", "https://anihk.com/events/region/hk"),
        ("台灣", "AniHK", "https://anihk.com/events/region/tw"),
        ("澳門", "AniHK", "https://anihk.com/events/region/mo"),
        ("澳門", "HappyMacao", "https://event.happymacao.com/cms62/e/action/ListInfo/?classid=76"),
        ("澳門", "澳門旅遊局", f"https://www.macaotourism.gov.mo/zh-hant/events/whatson?month={ym_curr}"),
    ]
    if ym_next != ym_curr:
        sources.append(
            ("澳門", "澳門旅遊局", f"https://www.macaotourism.gov.mo/zh-hant/events/whatson?month={ym_next}")
        )
    return sources


class EventLinkParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.in_script_or_style = False
        self.current_href = None
        self.current_link_text = []
        self.recent_texts = []
        self.candidates = []

    def handle_starttag(self, tag, attrs):
        tag_l = tag.lower()
        if tag_l in ("script", "style", "noscript", "svg"):
            self.in_script_or_style = True
            return
        if tag_l == "a":
            attr_dict = dict(attrs)
            href = (attr_dict.get("href") or "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")):
                self.current_href = urllib.parse.urljoin(self.base_url, href)
                self.current_link_text = []

    def handle_endtag(self, tag):
        tag_l = tag.lower()
        if tag_l in ("script", "style", "noscript", "svg"):
            self.in_script_or_style = False
            return
        if tag_l == "a" and self.current_href:
            raw_text = " ".join(self.current_link_text)
            clean_text = re.sub(r"\s+", " ", html_lib.unescape(raw_text)).strip()
            context_snippet = " | ".join(self.recent_texts[-6:])
            if len(clean_text) >= 2:
                self.candidates.append((self.current_href, clean_text, context_snippet))
            self.current_href = None
            self.current_link_text = []

    def handle_data(self, data):
        if self.in_script_or_style:
            return
        cleaned = re.sub(r"\s+", " ", html_lib.unescape(data)).strip()
        if cleaned:
            self.recent_texts.append(cleaned)
            if len(self.recent_texts) > 40:
                self.recent_texts.pop(0)
        if self.current_href is not None:
            self.current_link_text.append(data)


class PageTextExtractor(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.skip = False
        self.texts = []
        self.ext_links = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg"):
            self.skip = True
            return
        if t == "a":
            href = dict(attrs).get("href", "").strip()
            if href.startswith("http") and urllib.parse.urlparse(href).netloc != urllib.parse.urlparse(self.base_url).netloc:
                if not any(s in href.lower() for s in ("facebook.com/sharer", "twitter.com/intent", "line.me", "google.com/maps")):
                    self.ext_links.append(href)

    def handle_endtag(self, tag):
        if tag.lower() in ("script", "style", "noscript", "svg"):
            self.skip = False

    def handle_data(self, data):
        if not self.skip:
            txt = re.sub(r"\s+", " ", html_lib.unescape(data)).strip()
            if len(txt) >= 2:
                self.texts.append(txt)


def fetch_url_bytes(url: str, timeout: int = 18) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
            "Accept-Language": "zh-TW,zh-HK;q=0.9,zh;q=0.8,en;q=0.7",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def decode_html_bytes(raw: bytes) -> str:
    for enc in ("utf-8", "big5", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def fetch_detail_snippet(detail_url: str) -> str:
    if not detail_url or not detail_url.startswith("http"):
        return ""
    if "news.google.com" in detail_url or "facebook.com" in detail_url:
        return ""
    try:
        html_text = decode_html_bytes(fetch_url_bytes(detail_url, timeout=14))
        ext = PageTextExtractor(detail_url)
        ext.feed(html_text)
        body_text = " ".join(ext.texts)[:1400]
        unique_ext = list(dict.fromkeys(ext.ext_links))[:4]
        links_info = f"頁面外部連結：{', '.join(unique_ext)}" if unique_ext else ""
        return f"{body_text}\n{links_info}".strip()
    except Exception:
        return ""


def parse_official_site(region_hint: str, org_name: str, site_url: str, default_cat: str, fetch_html: bool = True):
    if not fetch_html:
        return []

    items = []
    try:
        html_text = decode_html_bytes(fetch_url_bytes(site_url, timeout=20))
        ext = PageTextExtractor(site_url)
        ext.feed(html_text)
        home_text = " ".join(ext.texts)[:1500]

        parser = EventLinkParser(site_url)
        parser.feed(html_text)
        sub_pages = []
        base_netloc = urllib.parse.urlparse(site_url).netloc

        sub_keywords = (
            "act", "event", "main", "info", "news", "schedule", "ticket", "data.php",
            "台北", "台中", "高雄", "香港", "澳門", "rg", "cwt", "ff", "tica", "場次", "活動", "最新", "參展"
        )
        for link, text, _ in parser.candidates:
            parsed_link = urllib.parse.urlparse(link)
            if parsed_link.netloc == base_netloc and link != site_url:
                if any(k in text.lower() or k in link.lower() for k in sub_keywords):
                    if link not in sub_pages:
                        sub_pages.append(link)
            if len(sub_pages) >= 8:
                break

        items.append(
            {
                "region_hint": region_hint,
                "source": f"{org_name}官網",
                "title": f"{org_name} 官方最新場次公告",
                "link": site_url,
                "pub_date": today_hkt_str(),
                "desc": f"此為【{org_name}】官方網站直接抓取內容（請依此官網公告為最高準則）：{home_text}",
                "fetch_detail": False,
                "force_official_url": site_url,
                "default_category": default_cat,
                "is_official": True,
            }
        )

        for sub_url in sub_pages:
            items.append(
                {
                    "region_hint": region_hint,
                    "source": f"{org_name}官網",
                    "title": f"{org_name} 場次詳情頁",
                    "link": sub_url,
                    "pub_date": today_hkt_str(),
                    "desc": f"此為【{org_name}】官方網站場次子頁面",
                    "fetch_detail": True,
                    "force_official_url": sub_url,
                    "default_category": default_cat,
                    "is_official": True,
                }
            )
        print(f"[Official OK] {org_name}: 擷取主頁 + {len(sub_pages)} 個場次子頁面")
    except Exception as e:
        print(f"[Official Warn] {org_name} ({site_url}): {e}")
    return items


def parse_web_events(region_hint: str, source_name: str, url: str, limit: int = 25):
    items = []
    try:
        html_text = decode_html_bytes(fetch_url_bytes(url))
        parser = EventLinkParser(url)
        parser.feed(html_text)

        ignore_words = (
            "登入", "註冊", "私隱", "隱私", "條款", "聯絡我們", "關於我們",
            "首頁", "下一頁", "上一頁", "更多", "語言", "繁體", "简体", "English",
            "Facebook", "Instagram", "Twitter", "YouTube", "Cookie", "全部活動",
            "動漫活動日曆", "了解 ANIHK App", "Português", "ภาษาไทย", "Bahasa Indonesia",
            "無障礙旅遊指南", "智能行程規劃"
        )
        blocked_anihk_regions = (
            "/events/region/my", "/events/region/sg", "/events/region/jp",
            "/events/region/kr", "/events/region/th", "/events/region/id",
        )
        seen_local = set()
        for link, text, context in parser.candidates:
            if link == url or link in seen_local or len(text) < 4:
                continue
            if "anihk.com" in link.lower() and any(b in link.lower() for b in blocked_anihk_regions):
                continue
            if any(w.lower() == text.lower() for w in ignore_words) or len(text) > 160:
                continue
            if "暫未取得當屆官方圖片" in text:
                continue
            seen_local.add(link)
            items.append(
                {
                    "region_hint": region_hint,
                    "source": source_name,
                    "title": text[:100],
                    "link": link,
                    "pub_date": today_hkt_str(),
                    "desc": f"來源網站：{source_name}｜連結文字：{text}｜周邊資訊：{context[:250]}",
                    "fetch_detail": True,
                    "is_official": False,
                }
            )
            if len(items) >= limit:
                break
        print(f"[Web OK] {source_name}: 擷取到 {len(items)} 個候選項目")
    except Exception as e:
        print(f"[Web Warn] {source_name} ({url}): {e}")
    return items


def parse_rss_url(url: str, region_hint: str, source_name: str = "RSS", limit: int = 12):
    items = []
    try:
        xml_data = fetch_url_bytes(url, timeout=15)
        root = ET.fromstring(xml_data)
        for item in root.findall(".//item")[:limit]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()
            desc = (item.findtext("description") or "").strip()
            clean_desc = re.sub(r"<[^>]+>", " ", html_lib.unescape(desc))
            clean_desc = re.sub(r"\s+", " ", clean_desc).strip()[:300]
            if title and link:
                items.append(
                    {
                        "region_hint": region_hint,
                        "source": source_name,
                        "title": title,
                        "link": link,
                        "pub_date": pub_date,
                        "desc": clean_desc,
                        "fetch_detail": source_name != "GoogleNews",
                        "is_official": False,
                    }
                )
        print(f"[RSS OK] {source_name}: 擷取到 {len(items)} 筆項目")
    except Exception as e:
        print(f"[RSS Warn] {source_name} ({url}): {e}")
    return items


def fetch_rss_items(region_hint: str, query: str, limit: int = 6):
    encoded_q = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={encoded_q}&hl=zh-TW&gl=HK&ceid=HK:zh-Hant"
    return parse_rss_url(url, region_hint, source_name="GoogleNews", limit=limit)


def call_cloudflare_ai(prompt: str) -> str:
    if not CF_ACCOUNT_ID or not CF_API_TOKEN:
        raise RuntimeError("缺少 CF_ACCOUNT_ID 或 CF_API_TOKEN 環境變數")

    today_str = today_hkt_str()
    max_str = one_year_later_hkt_str()

    model = "@cf/meta/llama-3.1-8b-instruct"
    endpoint = f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT_ID}/ai/run/{model}"

    payload = {
        "messages": [
            {
                "role": "system",
                "content": (
                    f"你是香港、澳門、台灣、深圳動漫、電玩遊戲、同人與COSPLAY文化活動情報整理助手。今天日期是 {today_str}，目標抓取範圍為 {today_str} 至 {max_str}（一年內）的活動。"
                    "請嚴格根據提供的『實際網頁內容』整理活動資訊，絕對不可憑空猜測或捏造年份與場館；若內文沒有寫明日期，start_date 與 end_date 請都留空字串。"
                    "若是單日活動，請讓 start_date 與 end_date 填入同一天 YYYY-MM-DD（不可一邊留空、一邊填日期）。"
                    f"若新活動已明確結束（結束日期早於 {today_str}），或活動日期超過 {max_str}，或為馬來西亞/新加坡/日本/韓國/歐美等非四地活動、純網站導覽按鈕、番表/試玩影片公開或亮相/純遊戲或動畫介紹新聞、聖誕節慶/社福公益/社區市集等與動漫/Cosplay/電玩遊戲無關的活動，請只回覆 null。"
                    "若是明確的四地線下ACG/Cosplay/電玩遊戲活動，請只輸出一個合法 JSON 物件（所有欄位的值都必須是純字串，tags 為字串陣列）："
                    '{"region":"香港|澳門|台灣|深圳",'
                    '"category":"同人即賣會|大型漫展|動漫快閃／合作店",'
                    '"title":"活動名稱（含屆數與場次，繁體中文）",'
                    '"start_date":"YYYY-MM-DD（單日活動請與 end_date 相同，無則留空）",'
                    '"end_date":"YYYY-MM-DD（單日活動請與 start_date 相同，無則留空）",'
                    '"venue":"完整場館名稱與詳細地址（盡量保留樓層與街號）",'
                    '"official_url":"若內文有出現主辦單位官方網址（非新聞網站/非AniHK/非DoujinArk）請填入，否則留空字串",'
                    '"deadline_note":"極簡重點摘要（嚴格限制在50字以內！優先寫出席嘉賓/聲優/漫畫家與亮點，省略具體日期時段、冗長作品全名與官方免責聲明）",'
                    '"tags":["標籤1","標籤2"]}'
                ),
            },
            {"role": "user", "content": str(prompt)[:1800]},
        ],
        "max_tokens": 450,
        "temperature": 0.1,
    }

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {CF_API_TOKEN}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"HTTP {e.code}: {err_body[:250]}")

    if not result.get("success"):
        raise RuntimeError(f"Cloudflare AI API 失敗: {result}")

    ai_out = result.get("result", {})
    if isinstance(ai_out, dict):
        return to_clean_str(ai_out.get("response"))
    return to_clean_str(ai_out)


def extract_json_object(text: str):
    cleaned = to_clean_str(text)
    if not cleaned or cleaned.lower() == "null":
        return None
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if not match:
        return None
    try:
        obj = json.loads(match.group(0))
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def normalize_title_key(title: str) -> str:
    t = to_clean_str(title).lower()
    t = re.sub(r"[\(（\[【].*?[\)）\]】]", "", t)
    for word in ("同人誌即賣會", "同人即賣會", "同人展", "動漫節", "快閃店", "期間限定店", "香港站", "台灣站", "澳門站"):
        t = t.replace(word, "")
    return re.sub(r"[^\w\u4e00-\u9fff]+", "", t)


def find_matching_event(existing_events: list, region: str, title: str, start_date: str):
    new_key = normalize_title_key(title)
    if not new_key:
        return None

    for ev in existing_events:
        if ev.get("region") != region:
            continue
        old_key = normalize_title_key(ev.get("title", ""))
        if not old_key:
            continue

        if new_key == old_key:
            return ev
        if len(new_key) >= 4 and len(old_key) >= 4 and (new_key in old_key or old_key in new_key):
            return ev

        if (
            start_date
            and start_date != "近期公布"
            and ev.get("start_date") == start_date
            and len(new_key) >= 3
            and len(old_key) >= 3
        ):
            for i in range(len(new_key) - 2):
                if new_key[i : i + 3] in old_key:
                    return ev
    return None


def is_valid_official_url(url: str, source_link: str) -> bool:
    u = to_clean_str(url)
    if not u.startswith("http"):
        return False
    aggregator_domains = ("hk01.com", "anihk.com", "doujinark.hk", "happymacao.com", "news.google.com", "gnn.gamer.com.tw", "4gamers.com.tw", "unwire.hk")
    if any(d in u.lower() for d in aggregator_domains):
        return False
    return u != source_link


def infer_official_from_known_sites(region: str, title: str) -> str:
    t = to_clean_str(title).lower()
    mapping = [
        ("澳門", ("mcf", "澳門同人節"), "https://www.facebook.com/inMCF/"),
        ("澳門", ("lvup",), "https://lvup-acg.com/"),
        ("香港", ("rainbow gala", "rg3"), "https://www.rainbow-gala.com/"),
        ("香港", ("動漫領域", "aniterritory"), "https://aniterritory.weebly.com/"),
        ("香港", ("動漫電玩節", "acghk"), "https://ani-com.hk/"),
        ("香港", ("palette ring", "創繪祭"), "https://palette-ring.com/"),
        ("香港", ("comic con", "香港國際動漫展"), "https://www.hkcomiccon.com/"),
        ("香港", ("con-con",), "https://www.con-con.asia/tc/index.aspx"),
        ("台灣", ("台北國際動漫節", "tica"), "https://www.ccpa.org.tw/tica/data.php?id=2403655&tpl=11"),
        ("台灣", ("開拓動漫祭", "fancy frontier", "ff4"), "https://www.f-2.com.tw/"),
        ("台灣", ("cwt", "台灣同人誌販售會"), "https://www.comicworld.com.tw/"),
    ]
    for r, keywords, url in mapping:
        if region == r and any(k in t for k in keywords):
            return url
    return ""


def merge_event_details(
    existing_ev: dict,
    parsed: dict,
    source_name: str,
    link: str,
    timestamp_str: str,
    is_official: bool = False,
    forced_official: str = "",
):
    updated = False

    new_start, new_end = normalize_event_dates(parsed.get("start_date"), parsed.get("end_date"))
    if new_start != "近期公布" and is_eligible_future_event(new_start, new_end):
        if is_official or existing_ev.get("start_date") in ("", "近期公布"):
            if existing_ev.get("start_date") != new_start or existing_ev.get("end_date") != new_end:
                existing_ev["start_date"] = new_start
                existing_ev["end_date"] = new_end
                updated = True

    new_venue = to_clean_str(parsed.get("venue"))
    old_venue = to_clean_str(existing_ev.get("venue"))
    if new_venue and (is_official or old_venue in ("", existing_ev.get("region")) or len(new_venue) > len(old_venue) + 4):
        if existing_ev.get("venue") != new_venue:
            existing_ev["venue"] = new_venue
            updated = True

    candidate_official = forced_official or to_clean_str(parsed.get("official_url"))
    if candidate_official and (is_official or (is_valid_official_url(candidate_official, link) and not existing_ev.get("official_url"))):
        if existing_ev.get("official_url") != candidate_official:
            existing_ev["official_url"] = candidate_official
            updated = True

    new_note = clean_deadline_note(parsed.get("deadline_note"), max_len=55)
    old_note = clean_deadline_note(existing_ev.get("deadline_note"), max_len=55)
    if new_note:
        combined_note = clean_deadline_note(f"{old_note}；{new_note}" if old_note else new_note, max_len=55)
    else:
        combined_note = old_note

    if combined_note != to_clean_str(existing_ev.get("deadline_note")):
        existing_ev["deadline_note"] = combined_note
        updated = True

    raw_tags = parsed.get("tags")
    new_tags = [to_clean_str(t) for t in raw_tags] if isinstance(raw_tags, list) else []
    old_tags = existing_ev.get("tags") if isinstance(existing_ev.get("tags"), list) else []
    for tag in new_tags:
        if tag and tag not in old_tags and len(old_tags) < 6:
            old_tags.append(tag)
            updated = True
    merged_tags = ensure_cosplay_tag(
        old_tags,
        existing_ev.get("category", ""),
        existing_ev.get("title", ""),
        existing_ev.get("deadline_note", ""),
    )
    if merged_tags != old_tags:
        updated = True
    existing_ev["tags"] = merged_tags

    sources = existing_ev.get("verified_sources", [])
    if source_name and source_name not in sources:
        sources.append(source_name)
        existing_ev["verified_sources"] = sources
        updated = True

    if updated:
        existing_ev["updated_at"] = timestamp_str

    return updated


def refresh_existing_events(existing_events: list, timestamp_str: str, max_refresh: int = 15):
    """每日更新時，針對尚未完結或待定檔期的既有活動回查來源頁（已完結活動保留不動）"""
    today_str = today_hkt_str()
    refreshed_count = 0
    checked = 0

    for ev in existing_events:
        if checked >= max_refresh:
            break

        _, end_d = normalize_event_dates(ev.get("start_date"), ev.get("end_date"))
        if is_valid_iso_date(end_d) and end_d < today_str:
            continue

        checked += 1
        title = to_clean_str(ev.get("title"))
        region = to_clean_str(ev.get("region")) or "香港"
        src_url = to_clean_str(ev.get("official_url") or ev.get("url"))

        detail_text = fetch_detail_snippet(src_url)
        if not detail_text:
            continue

        prompt = (
            f"請比對並更新以下『已收錄活動』的最新日期、場地、官方網址或嘉賓/亮點摘要（50字以內，省略時段與免責聲明）。\n"
            f"現有活動名稱：{title}\n"
            f"現有地區：{region}\n"
            f"現有日期：{ev.get('start_date')} ~ {ev.get('end_date')}\n"
            f"現有場地：{ev.get('venue')}\n"
            f"現有提醒：{ev.get('deadline_note')}\n"
            f"來源頁面最新內文：\n{detail_text}"
        )

        try:
            raw_ai = call_cloudflare_ai(prompt)
            parsed = extract_json_object(raw_ai)
        except Exception as e:
            print(f"[Refresh Warn] {title[:25]}: {e}")
            time.sleep(1.0)
            continue

        if parsed and merge_event_details(
            ev,
            parsed,
            source_name="每日回查",
            link=src_url,
            timestamp_str=timestamp_str,
            is_official=bool(ev.get("official_url")),
        ):
            refreshed_count += 1
            print(f"[Refreshed] [{region}] {ev.get('title')} ← 偵測到最新資訊更新")

        time.sleep(1.0)

    return refreshed_count


def _load_json_list(path: str) -> list:
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (json.JSONDecodeError, OSError):
            return []
    return []


def _save_json_list(path: str, items: list):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def main():
    run_ts = now_hkt_str()

    if os.path.exists(DATA_PATH):
        try:
            with open(DATA_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            print(f"[Warn] {DATA_PATH} JSON 格式異常（{e}），將備份為 .broken 並初始化空白資料")
            os.replace(DATA_PATH, f"{DATA_PATH}.broken")
            data = {"last_updated": "", "events": []}
    else:
        data = {"last_updated": "", "events": []}

    existing_events = data.get("events", [])
    review_queue = _load_json_list(REVIEW_QUEUE_PATH)
    rejected_log = _load_json_list(REJECTED_LOG_PATH)
    review_seen_urls = {item.get("url", "") for item in review_queue if isinstance(item, dict)}
    rejected_count = 0
    review_count = 0
    approved_count = 0

    for ev in existing_events:
        if not ev.get("created_at"):
            ev["created_at"] = data.get("last_updated") or run_ts
        if not ev.get("updated_at"):
            ev["updated_at"] = ev.get("created_at") or run_ts
        ev["category"] = normalize_category(ev.get("category", ""))
        s, e = normalize_event_dates(ev.get("start_date"), ev.get("end_date"))
        ev["start_date"] = s
        ev["end_date"] = e
        if ev.get("deadline_note"):
            ev["deadline_note"] = clean_deadline_note(ev["deadline_note"], max_len=55)
        ev["tags"] = ensure_cosplay_tag(
            ev.get("tags", []),
            ev["category"],
            ev.get("title", ""),
            ev.get("deadline_note", ""),
        )

    # 清理既有活動：只有閘門判定 reject 先移除並記錄，review 保留原刊登狀態
    kept_events = []
    for ev in existing_events:
        ev_sources = ev.get("verified_sources") or []
        ev_source = ev_sources[0] if ev_sources else ""
        decision, score, reasons = assess_relevance(
            ev.get("title", ""),
            ev.get("tags", []),
            ev.get("deadline_note", ""),
            venue=ev.get("venue", ""),
            source_name=ev_source,
            is_official=bool(ev.get("official_url")) or ev_source.endswith("官網"),
            official_url=ev.get("official_url", ""),
            start_date=ev.get("start_date", ""),
            region=ev.get("region", ""),
        )
        if decision == "reject":
            rejected_count += 1
            rejected_log.append({
                "title": ev.get("title", ""),
                "region": ev.get("region", ""),
                "url": ev.get("url", ""),
                "source": ev_source,
                "score": score,
                "reasons": reasons,
                "stage": "existing_prune",
                "rejected_at": run_ts,
            })
            print(f"[Rejected-Existing] [{ev.get('region')}] {ev.get('title')}（{score}分：{'; '.join(reasons)}）")
        else:
            kept_events.append(ev)
    existing_events = kept_events

    # 人手審核：喺 data/review_queue.json 將 status 改做 approved / rejected，
    # 下次運行會自動刊登批准嘅、移除拒絕嘅並記錄，pending 嘅保留。
    remaining_queue = []
    for item in review_queue:
        if not isinstance(item, dict):
            continue
        status = to_clean_str(item.get("status") or "pending").lower()
        if status == "approved":
            region = to_clean_str(item.get("region")) or "香港"
            title = to_clean_str(item.get("title"))
            start_date, end_date = normalize_event_dates(item.get("start_date"), item.get("end_date"))
            if title and not find_matching_event(existing_events, region, title, start_date):
                category = normalize_category(item.get("category"))
                tags = [to_clean_str(t) for t in item.get("tags", []) if to_clean_str(t)] if isinstance(item.get("tags"), list) else []
                existing_events.append({
                    "id": f"auto-review-{int(time.time())}-{approved_count}",
                    "region": region,
                    "category": category,
                    "title": title,
                    "start_date": start_date,
                    "end_date": end_date,
                    "venue": to_clean_str(item.get("venue")) or region,
                    "deadline_note": clean_deadline_note(item.get("deadline_note"), max_len=55),
                    "tags": ensure_cosplay_tag(tags or [region], category, title, item.get("deadline_note", ""))[:6],
                    "verified_sources": [item.get("source", "Web"), "人手審核批准"],
                    "official_url": to_clean_str(item.get("official_url")),
                    "url": to_clean_str(item.get("url")),
                    "created_at": run_ts,
                    "updated_at": run_ts,
                })
                approved_count += 1
                print(f"[Approved] [{region}] {title} ← 人手審核批准刊登")
            # 已批准嘅唔再留喺待審清單
        elif status == "rejected":
            rejected_count += 1
            rejected_log.append({
                "title": item.get("title", ""),
                "region": item.get("region", ""),
                "url": item.get("url", ""),
                "source": item.get("source", ""),
                "score": item.get("score", 0),
                "reasons": item.get("reasons", []) + ["人手審核拒絕"],
                "stage": "review_rejected",
                "rejected_at": run_ts,
            })
            print(f"[Review-Rejected] [{item.get('region')}] {item.get('title')} ← 人手審核拒絕")
        else:
            item["status"] = "pending"
            remaining_queue.append(item)
    review_queue = remaining_queue
    review_seen_urls = {item.get("url", "") for item in review_queue}
    rejected_seen_urls = {item.get("url", "") for item in rejected_log if isinstance(item, dict) and item.get("url")}

    seen_urls = {e.get("url", "") for e in existing_events}

    raw_items = []
    # 1. 最優先：年度固定官方網站
    for region_hint, org_name, site_url, default_cat, fetch_html in OFFICIAL_SITES:
        raw_items.extend(parse_official_site(region_hint, org_name, site_url, default_cat, fetch_html))

    # 2. 次優先：其他活動網頁與地區行事曆
    for region_hint, source_name, web_url in get_web_sources():
        raw_items.extend(parse_web_events(region_hint, source_name, web_url, limit=25))

    # 3. 專業 ACG 媒體 RSS
    for region_hint, source_name, feed_url in DIRECT_RSS_FEEDS:
        raw_items.extend(parse_rss_url(feed_url, region_hint, source_name=source_name, limit=12))

    # 4. Google News 僅作為可選備援（預設關閉）
    if ENABLE_GOOGLE_NEWS_FALLBACK:
        for region_hint, query in RSS_QUERIES:
            raw_items.extend(fetch_rss_items(region_hint, query, limit=6))

    added_count = 0
    merged_count = 0
    skipped_out_of_range = 0

    for item in raw_items:
        is_official = bool(item.get("is_official"))
        if not is_official and item["link"] in seen_urls:
            continue

        detail_text = ""
        if item.get("fetch_detail"):
            detail_text = fetch_detail_snippet(item["link"])

        prompt = (
            f"地區參考：{item['region_hint']}\n"
            f"情報來源：{item.get('source', '')}（{'官方網站' if is_official else '活動/媒體來源'}）\n"
            f"列表標題：{item['title']}\n"
            f"摘要：{item.get('desc', '')}\n"
            f"詳情頁內文：\n{detail_text}\n"
            f"參考日期：{item['pub_date']}"
        )
        try:
            raw_ai = call_cloudflare_ai(prompt)
            parsed = extract_json_object(raw_ai)
        except Exception as e:
            print(f"[AI Warn] {item['title'][:30]}: {e}")
            time.sleep(1.0)
            continue

        if not parsed or not to_clean_str(parsed.get("title")):
            seen_urls.add(item["link"])
            time.sleep(0.8)
            continue

        # 嚴格地區驗證：若 AI 判定非四地，直接略過，絕不退回 region_hint 硬塞進香港
        raw_region = to_clean_str(parsed.get("region"))
        if raw_region and raw_region not in {"香港", "澳門", "台灣", "深圳"}:
            skipped_out_of_range += 1
            seen_urls.add(item["link"])
            continue
        region = raw_region if raw_region in {"香港", "澳門", "台灣", "深圳"} else item["region_hint"]

        clean_title = to_clean_str(parsed.get("title"))
        start_date, end_date = normalize_event_dates(parsed.get("start_date"), parsed.get("end_date"))
        venue = to_clean_str(parsed.get("venue")) or region
        deadline_note = clean_deadline_note(parsed.get("deadline_note"), max_len=55)
        raw_tags = parsed.get("tags")
        tags = [to_clean_str(t) for t in raw_tags if to_clean_str(t)] if isinstance(raw_tags, list) else []

        if is_noise_or_non_event(clean_title, deadline_note, tags, venue=venue):
            skipped_out_of_range += 1
            seen_urls.add(item["link"])
            continue

        if not is_eligible_future_event(start_date, end_date):
            skipped_out_of_range += 1
            seen_urls.add(item["link"])
            continue

        raw_cat = normalize_category(parsed.get("category"))
        default_cat = normalize_category(item.get("default_category") or "動漫快閃／合作店")
        category = raw_cat if raw_cat in {"同人即賣會", "大型漫展", "動漫快閃／合作店"} else default_cat

        forced_official = item.get("force_official_url", "")
        raw_official = forced_official or to_clean_str(parsed.get("official_url")) or infer_official_from_known_sites(region, clean_title)
        official_url = raw_official if (forced_official or is_valid_official_url(raw_official, item["link"])) else ""

        # 相關性閘門 + 評分（用 AI 原始 tags，唔好用 ensure_cosplay_tag 加完嘅 tag）
        decision, score, reasons = assess_relevance(
            clean_title,
            tags,
            deadline_note,
            venue=venue,
            source_name=item.get("source", ""),
            is_official=is_official,
            official_url=official_url,
            start_date=start_date,
            region=region,
        )
        matched_ev = find_matching_event(existing_events, region, clean_title, start_date)

        if decision == "reject":
            if item["link"] in rejected_seen_urls:
                seen_urls.add(item["link"])
                continue
            rejected_seen_urls.add(item["link"])
            rejected_count += 1
            rejected_log.append({
                "title": clean_title,
                "region": region,
                "url": item["link"],
                "source": item.get("source", ""),
                "score": score,
                "reasons": reasons,
                "stage": "candidate",
                "rejected_at": run_ts,
            })
            print(f"[Rejected] [{region}] {clean_title}（{score}分：{'; '.join(reasons)}）")
            seen_urls.add(item["link"])
            time.sleep(0.8)
            continue

        if decision == "review" and not matched_ev:
            # 待審：唔刊登，寫入 review_queue.json 等人手確認
            if item["link"] not in review_seen_urls and item["link"] not in rejected_seen_urls:
                review_queue.append({
                    "title": clean_title,
                    "region": region,
                    "category": category,
                    "start_date": start_date,
                    "end_date": end_date,
                    "venue": venue,
                    "deadline_note": deadline_note,
                    "tags": tags[:6],
                    "url": item["link"],
                    "official_url": official_url,
                    "source": item.get("source", ""),
                    "score": score,
                    "reasons": reasons,
                    "status": "pending",
                    "queued_at": run_ts,
                })
                review_seen_urls.add(item["link"])
                review_count += 1
            print(f"[Review] [{region}] {clean_title}（{score}分：{'; '.join(reasons)}）")
            seen_urls.add(item["link"])
            time.sleep(0.8)
            continue

        if not tags:
            tags = [region]
        tags = ensure_cosplay_tag(tags, category, clean_title, deadline_note)
        if matched_ev:
            if merge_event_details(
                matched_ev,
                parsed,
                item.get("source", ""),
                item["link"],
                timestamp_str=run_ts,
                is_official=is_official,
                forced_official=official_url,
            ):
                merged_count += 1
                print(f"[Merged] [{region}] {matched_ev['title']} ← 更新自 {item.get('source')}")
            seen_urls.add(item["link"])
            time.sleep(0.8)
            continue

        new_event = {
            "id": f"auto-{int(time.time())}-{added_count}",
            "region": region,
            "category": category,
            "title": clean_title,
            "start_date": start_date,
            "end_date": end_date,
            "venue": venue,
            "deadline_note": deadline_note,
            "tags": tags[:6],
            "verified_sources": [item.get("source", "Web")],
            "official_url": official_url,
            "url": item["link"],
            "created_at": run_ts,
            "updated_at": run_ts,
        }

        existing_events.append(new_event)
        seen_urls.add(item["link"])
        added_count += 1
        print(f"[Added] [{region}] {new_event['title']} ({item.get('source')})")

        time.sleep(1.0)

    refreshed_count = refresh_existing_events(existing_events, timestamp_str=run_ts, max_refresh=15)

    for ev in existing_events:
        s, e = normalize_event_dates(ev.get("start_date"), ev.get("end_date"))
        ev["start_date"] = s
        ev["end_date"] = e

    data["last_updated"] = run_ts
    data["events"] = existing_events

    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    _save_json_list(REVIEW_QUEUE_PATH, review_queue)
    _save_json_list(REJECTED_LOG_PATH, rejected_log[-200:])

    print(
        f"完成更新：新增 {added_count} 筆活動，交叉比對合併 {merged_count} 筆資料，"
        f"回查更新 {refreshed_count} 筆既有活動，略過非四地/非一年內/已結束/雜訊項目 {skipped_out_of_range} 筆，"
        f"相關性閘門拒絕 {rejected_count} 筆，待審新增 {review_count} 筆，人手批准刊登 {approved_count} 筆（清單見 {REVIEW_QUEUE_PATH}，拒絕紀錄見 {REJECTED_LOG_PATH}）。"
    )


if __name__ == "__main__":
    main()
