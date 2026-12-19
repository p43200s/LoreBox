"""曆法與時間：把遊戲內的「第幾天、第幾個時段、第幾刻」換算成年月日，計算經過的時間與人物年齡。

world.json：
"calendar": {
    "time_slots": [["清晨", "黎明"], ...],   必填：一天的時段，每項是 [名稱, 天色]（或只寫名稱）；
                                         天色見 game_scenario.SKIES，畫面依此替時段格子上色。
                                         0.15.0：可再加第三格開始時刻 ["早晨", "早晨", "06:00"]（要嘛全寫、
                                         要嘛全不寫），刻度平均分配到下一個時段開始之前，換算成幾點幾分
    "ticks": 8,                          選填：每個時段的小刻度數（0～999，預設 0＝不分刻度）
    "tick_unit": "刻",                   選填：小刻度的單位名稱（預設「刻」）
    "era": "永寧",                       選填：紀元名稱
    "days_per_year": 360,                選填：沒寫 months 時的一年天數（預設 360）
    "months": [{"name": "正月", "days": 30, "season": "春", "weather": {...}}, ...]
                                         選填：月份；有寫時一年天數＝各月相加。season（季節名稱）、
                                         weather（天氣權重，覆寫季節的權重）選填
    "seasons": {"春": {"desc": "乍暖還寒", "weather": {"晴": 6, "雨": 3, "雷雨": 1}}, ...}
                                         選填：季節的說明與天氣權重（相對比例）；季節依附月份，需要 months
    "weather": {"晴": 6, "雨": 3},       選填：全年通用的天氣權重（沒有月份的世界也能用）
    "format": "{era}{year_cn}年{month}{day_cn}・{slot}{tick_text}"   選填：時間顯示格式
    "week": [{"name": "週一"}, ..., {"name": "週日", "rest": true}]
                                         選填（0.14.1）：一週的每一天；rest 為 true 是休息日
    "week_start": 0,                     選填：故事第 start.day 天是星期幾（week 的索引，預設 0）
    "holidays": [{"name": "聖誕節", "month": 12, "date": 25, "rest": false, "desc": "街上掛滿燈飾"}]
                                         選填（0.14.1）：每年固定的假日；沒有月份時用 "day_of_year"。
                                         rest＝放假（預設 true）；desc 當天告訴說書人與排行程的 AI
}
劇本（scn_<劇本>.json）的 start：{"year": 12, "month": 3, "date": 5, "day": 1, "slot": 3, "tick": 0}
    year／month／date 是開場日期（month、date 從 1 起算；沒有 months 時用 "day_of_year"）；
    day 是故事的第幾天（state 內的計數器），slot 是時段，tick 是時段內的第幾刻（都從 0 起算）。

時間是一條直線：每個時段的刻度數都一樣，總刻度＝（天 × 時段數＋時段）× 每時段刻度＋刻度。
ticks 為 0 時內部當作每個時段 1 刻（per_slot＝1），畫面不顯示刻度，行動只能以時段為單位前進。

天氣權重的優先順序：月份的 weather → 季節的 weather → calendar.weather；都沒有＝這一天沒有天氣。
天氣名稱就是權重裡出現過的名字（不另設天氣定義表）。地點固定天氣與骰天氣的時機由 game_state 處理。

人物卡的 age 是開場年齡；birthday 選填，可寫 [月, 日] 或一年中的第幾天。沒寫生日的人在每年第一天長一歲。

格式可用的欄位：{era} {year} {year_cn} {month}（月名）{month_no} {date} {day_cn}（初五）{day_of_year} {n}（故事第幾天）
{clock}（07:40）{hour} {minute}（時段有開始時刻才有，否則是空字串）
{season}（季節名稱，沒有季節時是空字串）{weekday}（星期，沒有 week 時是空字串）{holiday}（假日名稱，不是假日時是空字串）{slot} {tick} {tick_cn} {tick_unit} {tick_text}（「三刻」；不分刻度或第 0 刻時是空字串）
"""
from dataclasses import dataclass, field

CN_DIGITS = "〇一二三四五六七八九"
FIELDS = ("era", "year", "year_cn", "month", "month_no", "date", "day_cn", "day_of_year", "n", "season", "weekday",
          "holiday", "slot", "tick", "tick_cn", "tick_unit", "tick_text", "clock", "hour", "minute")
DAY_MINUTES = 24 * 60
MAX_TICKS = 999
MONTH_KEYS = ("name", "days", "season", "weather")
SEASON_KEYS = ("desc", "weather")
WEEKDAY_KEYS = ("name", "rest")
HOLIDAY_KEYS = ("name", "month", "date", "day_of_year", "rest", "desc")


def cn_number(n: int) -> str:
    """0～9999 轉中文數字：12 → 十二、105 → 一百〇五。"""
    if n < 0:
        return "負" + cn_number(-n)
    if n < 10:
        return CN_DIGITS[n]
    if n < 20:
        return "十" + (CN_DIGITS[n % 10] if n % 10 else "")
    if n >= 10000:
        return str(n)
    out, zero = "", False
    for value, unit in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        d = n // value % 10
        if d:
            if zero:
                out += "〇"
            out += CN_DIGITS[d] + unit
            zero = False
        elif out:
            zero = True
    return out


def cn_day(d: int) -> str:
    """月中日期：5 → 初五、15 → 十五、23 → 廿三、30 → 三十。"""
    if d <= 10:
        return "初" + ("十" if d == 10 else CN_DIGITS[d])
    if d < 20:
        return "十" + CN_DIGITS[d - 10]
    if d == 20:
        return "二十"
    if d < 30:
        return "廿" + CN_DIGITS[d - 20]
    return cn_number(d)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _weights(w) -> dict[str, float] | None:
    """天氣權重 → {名稱: 權重}（只留合法的項目）；不是物件或沒有正權重時回傳 None。"""
    if not isinstance(w, dict):
        return None
    out = {k: float(v) for k, v in w.items()
           if isinstance(k, str) and k.strip() and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0}
    return out if any(out.values()) else None


def parse_hhmm(v) -> int | None:
    """ "07:40" → 460（一天中的第幾分鐘）；格式不對時是 None。"""
    if not isinstance(v, str):
        return None
    parts = v.strip().split(":")
    if len(parts) != 2 or not all(x.isdigit() for x in parts):
        return None
    h, m = int(parts[0]), int(parts[1])
    return h * 60 + m if 0 <= h < 24 and 0 <= m < 60 else None


def check_starts(starts: list[str], names: list[str], errors: list[str]) -> None:
    """時段的開始時刻（0.15.0）：要嘛全不寫，要嘛每個時段都寫 HH:MM，照時段順序遞增（可以跨一次午夜）。"""
    if not any(starts):
        return
    where = "world.json calendar.time_slots"
    if not all(starts):
        errors.append(f"{where}：開始時刻要每個時段都寫，或全部不寫（沒寫的：{'、'.join(n for n, x in zip(names, starts) if not x)}）")
        return
    mins = [parse_hhmm(x) for x in starts]
    bad = [n for n, m in zip(names, mins) if m is None]
    if bad:
        errors.append(f"{where}：時段「{'、'.join(bad)}」的開始時刻要寫成 HH:MM（例如 07:30）")
        return
    if len(set(mins)) != len(mins):
        errors.append(f"{where}：開始時刻不能重複")
        return
    drops = sum(1 for a, b in zip(mins, mins[1:]) if b < a)
    if drops > 1 or (drops == 1 and mins[-1] > mins[0]):
        errors.append(f"{where}：開始時刻要照時段順序遞增（最多跨過一次午夜，例如 18:00、21:00、00:00、03:00）")


def check_weights(w, where: str, errors: list[str]) -> None:
    """驗證一組天氣權重：{天氣名稱: 權重}，權重是 0 以上的數字，至少一個大於 0。"""
    if not isinstance(w, dict):
        errors.append(f"{where}：天氣權重必須是物件，例如 {{\"晴\": 6, \"雨\": 3}}")
        return
    if not w:
        errors.append(f"{where}：至少要寫一種天氣（不需要天氣時刪掉這個欄位）")
        return
    for k, v in w.items():
        if not k.strip():
            errors.append(f"{where}：天氣名稱不能是空白")
        elif not (isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0):
            errors.append(f"{where} 的 {k}：權重必須是 0 以上的數字")
    if not _weights(w):
        errors.append(f"{where}：至少要有一種天氣的權重大於 0")


def pick_weather(weights: dict[str, float] | None, rng) -> str | None:
    """依權重骰一種天氣（rng 是 random.Random，撤回／重播結果一致）；沒有權重時回傳 None。"""
    if not weights:
        return None
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def _holidays(raw, months: list) -> list[dict]:
    """calendar.holidays → [{"name", "doy", "rest", "desc"}]；日期不合法的略過（驗證另外報錯）。"""
    out = []
    for h in raw if isinstance(raw, list) else []:
        if not (isinstance(h, dict) and isinstance(h.get("name"), str) and h["name"].strip()):
            continue
        if months:
            m, d = h.get("month"), h.get("date")
            if not (_is_int(m) and 1 <= m <= len(months) and _is_int(d) and 1 <= d <= months[m - 1].days):
                continue
            doy = sum(x.days for x in months[: m - 1]) + d
        else:
            doy = h.get("day_of_year")
            if not _is_int(doy):
                continue
        out.append({"name": h["name"], "doy": doy, "rest": h.get("rest", True) is not False,
                    "desc": h["desc"] if isinstance(h.get("desc"), str) else ""})
    return out


@dataclass
class Month:
    name: str
    days: int
    season: str = ""                            # 季節名稱（""＝不屬於任何季節）
    weather: dict[str, float] | None = None     # 覆寫季節的天氣權重


@dataclass
class Calendar:
    months: list[Month]             # 空串列＝不分月
    days_per_year: int
    era: str
    fmt: str
    dated: bool                     # 劇本有指定開場年份時才顯示日期
    start_ordinal: int              # 開場那天的序號（年 × 一年天數 ＋ 一年中第幾天 − 1）
    start_day: int                  # 開場那天的故事天數（start.day）
    slots: int = 1                  # 一天幾個時段
    ticks: int = 0                  # 每個時段的小刻度數（0＝不分刻度）
    tick_unit: str = "刻"
    seasons: dict[str, dict] = field(default_factory=dict)   # 季節名稱 -> {"desc", "weather"}（依 world.json 的順序）
    weather: dict[str, float] | None = None                  # 全年通用的天氣權重
    week: list[dict] = field(default_factory=list)           # [{"name", "rest"}]；空串列＝不分星期
    week_start: int = 0                                      # start_day 那天是 week 的第幾天
    holidays: list[dict] = field(default_factory=list)       # [{"name", "doy", "rest", "desc"}]（doy：一年中第幾天）
    slot_names: list[str] = field(default_factory=list)      # 時段名稱（text() 用名稱找開始時刻）
    starts: list[int] = field(default_factory=list)          # 每個時段的開始時刻（一天中的第幾分鐘）；空串列＝沒有時刻

    @property
    def per_slot(self) -> int:
        """每個時段實際的刻度數（不分刻度時是 1）。"""
        return max(self.ticks, 1)

    @property
    def per_day(self) -> int:
        return self.slots * self.per_slot

    @classmethod
    def build(cls, cal: dict, start: dict) -> "Calendar":
        cal = cal or {}
        ticks = cal.get("ticks", 0)
        ticks = ticks if isinstance(ticks, int) and not isinstance(ticks, bool) and 0 <= ticks <= MAX_TICKS else 0
        months = [Month(str(m.get("name", "")), m["days"] if _is_int(m.get("days")) else 0,
                        m["season"] if isinstance(m.get("season"), str) else "", _weights(m.get("weather")))
                  for m in (cal.get("months") or []) if isinstance(m, dict)] if isinstance(cal.get("months"), list) else []
        dpy = sum(m.days for m in months) if months else int(cal.get("days_per_year", 360))
        seasons = cal.get("seasons") if isinstance(cal.get("seasons"), dict) else {}
        seasons = {str(k): {"desc": str(v.get("desc", "")), "weather": _weights(v.get("weather"))}
                   for k, v in seasons.items() if isinstance(v, dict)}
        week = [{"name": str(w.get("name", "")), "rest": w.get("rest") is True}
                for w in cal.get("week") or [] if isinstance(w, dict)] if isinstance(cal.get("week"), list) else []
        ws = cal.get("week_start", 0)
        ws = ws if _is_int(ws) and week and 0 <= ws < len(week) else 0
        raw = cal.get("time_slots") if isinstance(cal.get("time_slots"), list) else []
        names = [x if isinstance(x, str) else str(x[0]) if isinstance(x, list) and x else "" for x in raw]
        starts = [parse_hhmm(x[2]) if isinstance(x, list) and len(x) == 3 else None for x in raw]
        starts = starts if starts and all(m is not None for m in starts) else []
        dated = "year" in start
        year = int(start.get("year", 0))
        if months and "month" in start:
            doy = sum(m.days for m in months[: int(start["month"]) - 1]) + int(start.get("date", 1))
        else:
            doy = int(start.get("day_of_year", 1))
        default_fmt = ("{era}{year}年{month}{date}日・{slot}{tick_text}" if months
                       else "{era}{year}年第{day_of_year}日・{slot}{tick_text}") if dated else "第 {n} 天・{slot}{tick_text}"
        return cls(months, dpy, str(cal.get("era", "")), cal.get("format") or default_fmt, dated,
                   year * dpy + doy - 1, int(start.get("day", 1)),
                   slots=len(cal.get("time_slots") or []) or 1, ticks=ticks, tick_unit=str(cal.get("tick_unit", "刻")),
                   seasons=seasons, weather=_weights(cal.get("weather")),
                   week=week, week_start=ws, holidays=_holidays(cal.get("holidays"), months),
                   slot_names=names, starts=starts)

    # --- 時間的直線換算 ---

    def to_ticks(self, day: int, slot: int, tick: int = 0) -> int:
        """（天, 時段, 刻）→ 從第 0 天開始的總刻度。"""
        return (day * self.slots + slot) * self.per_slot + tick

    def from_ticks(self, total: int) -> tuple[int, int, int]:
        """總刻度 → （天, 時段, 刻）。"""
        slots_total, tick = divmod(total, self.per_slot)
        day, slot = divmod(slots_total, self.slots)
        return day, slot, tick

    def duration(self, slots: int | float = 0, ticks: int | float = 0, mult: float = 1.0) -> int:
        """耗時（時段數＋刻度數，乘上倍率）→ 刻度數。結果無條件進位；原本不是 0 的話至少 1 刻。"""
        raw = slots * self.per_slot + ticks
        if raw <= 0:
            return 0
        scaled = raw * max(mult, 0)
        whole = int(scaled)
        return max(1, whole + (1 if scaled > whole else 0))

    def clock(self, slot: int, tick: int = 0) -> tuple[int, int] | None:
        """時段＋刻度 → (時, 分)（0.15.0）：本時段的開始時刻，加上刻度平均分配到下一個時段開始之前的時間。
        沒有開始時刻時是 None。"""
        if not self.starts or not 0 <= slot < len(self.starts):
            return None
        begin = self.starts[slot]
        span = (self.starts[(slot + 1) % len(self.starts)] - begin) % DAY_MINUTES or DAY_MINUTES
        m = (begin + (span * tick // self.per_slot if self.ticks else 0)) % DAY_MINUTES
        return divmod(m, 60)

    def clock_fields(self, slot: int, tick: int = 0) -> dict:
        """格式與運算式用的時刻欄位：clock（"07:40"）、hour、minute；沒有時刻時都是空字串。"""
        c = self.clock(slot, tick)
        if c is None:
            return {"clock": "", "hour": "", "minute": ""}
        return {"clock": f"{c[0]:02d}:{c[1]:02d}", "hour": c[0], "minute": c[1]}

    def tick_text(self, tick: int) -> str:
        if not self.ticks or not tick:
            return ""
        return cn_number(tick) + self.tick_unit


    # --- 換算 ---

    def ordinal(self, day: int) -> int:
        return self.start_ordinal + day - self.start_day

    def date(self, day: int) -> dict:
        o = self.ordinal(day)
        year, doy = divmod(o, self.days_per_year)
        doy += 1
        month_no, month, date = 0, "", doy
        rest = doy
        for i, m in enumerate(self.months):
            if rest <= m.days:
                month_no, month, date = i + 1, m.name, rest
                break
            rest -= m.days
        return {"year": year, "day_of_year": doy, "month_no": month_no, "month": month, "date": date}

    # --- 星期與假日（0.14.1） ---

    def weekday_no(self, day: int) -> int | None:
        """這一天是 week 的第幾天（沒有 week 時是 None）。"""
        return (self.week_start + day - self.start_day) % len(self.week) if self.week else None

    def weekday(self, day: int) -> str:
        i = self.weekday_no(day)
        return self.week[i]["name"] if i is not None else ""

    def holiday(self, day: int) -> dict | None:
        """這一天的假日 {"name", "rest", "desc"}（同一天有好幾個時取第一個；不是假日時是 None）。"""
        doy = self.date(day)["day_of_year"]
        return next((h for h in self.holidays if h["doy"] == doy), None)

    def is_rest(self, day: int) -> bool:
        """休息日：一週裡標了 rest 的日子，或放假的假日。"""
        i = self.weekday_no(day)
        h = self.holiday(day)
        return bool((i is not None and self.week[i]["rest"]) or (h and h["rest"]))

    # --- 季節與天氣 ---

    def _month(self, day: int) -> Month | None:
        no = self.date(day)["month_no"]
        return self.months[no - 1] if no else None

    def season(self, day: int) -> str:
        """這一天的季節名稱（沒有季節時是 ""）。"""
        m = self._month(day)
        return m.season if m and m.season in self.seasons else ""

    def season_desc(self, name: str) -> str:
        return (self.seasons.get(name) or {}).get("desc", "")

    def weather_weights(self, day: int) -> dict[str, float] | None:
        """這一天的天氣權重：月份 → 季節 → calendar.weather；都沒有時回傳 None（沒有天氣）。
        地點固定天氣不在這裡處理（game_state 在呼叫這裡之前先看地點）。"""
        m = self._month(day)
        if m and m.weather:
            return m.weather
        s = self.seasons.get(m.season) if m else None
        if s and s["weather"]:
            return s["weather"]
        return self.weather

    def weather_names(self) -> list[str]:
        """所有權重裡出現過的天氣名稱（依出現順序）：天氣覆寫與地點固定天氣只能用這些名字。"""
        out: dict[str, None] = {}
        for w in [self.weather] + [s["weather"] for s in self.seasons.values()] + [m.weather for m in self.months]:
            out.update(dict.fromkeys(w or {}))
        return list(out)

    @property
    def has_weather(self) -> bool:
        return bool(self.weather_names())

    def text(self, day: int, slot: str, tick: int = 0) -> str:
        d = self.date(day)
        values = {**d, "era": self.era, "year_cn": cn_number(d["year"]), "day_cn": cn_day(d["date"]),
                  "n": day, "season": self.season(day), "weekday": self.weekday(day),
                  "holiday": (self.holiday(day) or {}).get("name", ""), "slot": slot, "tick": tick, "tick_cn": cn_number(tick), "tick_unit": self.tick_unit,
                  "tick_text": self.tick_text(tick),
                  **self.clock_fields(self.slot_names.index(slot) if slot in self.slot_names else -1, tick)}
        return self.fmt.format(**values)

    # --- 年齡 ---

    def birthday_doy(self, birthday) -> int:
        """[月, 日] 或一年中第幾天 → 一年中第幾天；沒寫時為 1（新年）。"""
        if birthday is None:
            return 1
        if isinstance(birthday, list):
            m, d = int(birthday[0]), int(birthday[1])
            return sum(x.days for x in self.months[: m - 1]) + d
        return int(birthday)

    def age(self, card: dict, day: int) -> int | None:
        """開場年齡＋開場之後（不含開場當天）到今天為止過了幾次生日。"""
        if card.get("age") is None:
            return None
        bd = self.birthday_doy(card.get("birthday")) - 1
        start, now = self.start_ordinal, self.ordinal(day)
        count = 0
        for y in range(start // self.days_per_year, now // self.days_per_year + 1):
            b = y * self.days_per_year + bd
            if start < b <= now:
                count += 1
        return card["age"] + count

    def validate(self, cal: dict, start: dict, errors: list[str]) -> None:
        cal = cal or {}
        t = cal.get("ticks", 0)
        if not (isinstance(t, int) and not isinstance(t, bool) and 0 <= t <= MAX_TICKS):
            errors.append(f"world.json calendar.ticks：每個時段的小刻度數必須是 0～{MAX_TICKS} 的整數")
        if "tick_unit" in cal and not (isinstance(cal["tick_unit"], str) and cal["tick_unit"].strip()):
            errors.append("world.json calendar.tick_unit：小刻度的單位名稱必須是文字，例如「刻」「分」")
        st = start.get("tick", 0)
        if not (isinstance(st, int) and 0 <= st < self.per_slot):
            errors.append(f"劇本的 start.tick 必須是 0～{self.per_slot - 1} 的整數"
                          + ("（世界沒有設定 calendar.ticks，只能是 0）" if not self.ticks else ""))
        self._validate_months(cal, errors)
        self._validate_seasons(cal, errors)
        self._validate_week(cal, errors)
        self._validate_holidays(cal, errors)
        if "weather" in cal:
            check_weights(cal["weather"], "world.json calendar.weather", errors)
        if self.days_per_year <= 0:
            errors.append("world.json calendar：一年天數必須大於 0")
        if self.months and "month" in start:
            mi = int(start["month"])
            if not 1 <= mi <= len(self.months):
                errors.append(f"劇本的 start.month 超出範圍（1～{len(self.months)}）")
            elif not 1 <= int(start.get("date", 1)) <= self.months[mi - 1].days:
                errors.append("劇本的 start.date 超出該月天數")
        try:
            self.fmt.format(**{k: 0 for k in FIELDS})
        except (KeyError, IndexError, ValueError) as e:
            errors.append(f"world.json calendar.format 格式錯誤：{e}（可用欄位：{'、'.join(FIELDS)}）")

    def _validate_months(self, cal: dict, errors: list[str]) -> None:
        months = cal.get("months")
        if months is None:
            return
        if not isinstance(months, list):
            errors.append("world.json calendar.months：月份必須是清單")
            return
        names = set()
        for i, m in enumerate(months):
            where = f"world.json calendar.months[{i}]"
            if not isinstance(m, dict):
                errors.append(f"{where}：月份必須是物件，例如 {{\"name\": \"正月\", \"days\": 30, \"season\": \"春\"}}")
                continue
            for k in m:
                if k not in MONTH_KEYS:
                    errors.append(f"{where} 的 {k}：不認得的欄位（可用：{'、'.join(MONTH_KEYS)}）")
            name = m.get("name")
            if not (isinstance(name, str) and name.strip()):
                errors.append(f"{where} 的 name：月份名稱必須是文字")
            elif name in names:
                errors.append(f"{where} 的 name：月份名稱「{name}」重複")
            else:
                names.add(name)
            if not (_is_int(m.get("days")) and m["days"] > 0):
                errors.append(f"{where} 的 days：天數必須是大於 0 的整數")
            if "season" in m and m["season"] not in self.seasons:
                errors.append(f"{where} 的 season：「{m['season']}」不是 calendar.seasons 裡的季節")
            if "weather" in m:
                check_weights(m["weather"], f"{where} 的 weather", errors)

    def _validate_seasons(self, cal: dict, errors: list[str]) -> None:
        seasons = cal.get("seasons")
        if seasons is None:
            return
        if not isinstance(seasons, dict):
            errors.append("world.json calendar.seasons：季節必須是物件，例如 {\"春\": {\"desc\": \"乍暖還寒\"}}")
            return
        if not isinstance(cal.get("months"), list) or not cal["months"]:
            errors.append("world.json calendar.seasons：季節依附月份，必須先設定 calendar.months"
                          "（沒有月份的世界可用 calendar.weather 寫全年通用的天氣權重）")
        for name, s in seasons.items():
            where = f"world.json calendar.seasons 的 {name}"
            if not name.strip():
                errors.append("world.json calendar.seasons：季節名稱不能是空白")
                continue
            if not isinstance(s, dict):
                errors.append(f"{where}：季節必須是物件（desc、weather）")
                continue
            for k in s:
                if k not in SEASON_KEYS:
                    errors.append(f"{where} 的 {k}：不認得的欄位（可用：{'、'.join(SEASON_KEYS)}）")
            if "desc" in s and not isinstance(s["desc"], str):
                errors.append(f"{where} 的 desc：季節說明必須是文字")
            if "weather" in s:
                check_weights(s["weather"], f"{where} 的 weather", errors)

    def _validate_week(self, cal: dict, errors: list[str]) -> None:
        week = cal.get("week")
        if week is not None:
            if not isinstance(week, list) or not week:
                errors.append("world.json calendar.week：一週的日子必須是清單，例如 [{\"name\": \"週一\"}, {\"name\": \"週日\", \"rest\": true}]")
            else:
                names = set()
                for i, w in enumerate(week):
                    where = f"world.json calendar.week[{i}]"
                    if not isinstance(w, dict):
                        errors.append(f"{where}：必須是物件（name、rest）")
                        continue
                    for k in w:
                        if k not in WEEKDAY_KEYS:
                            errors.append(f"{where} 的 {k}：不認得的欄位（可用：{'、'.join(WEEKDAY_KEYS)}）")
                    name = w.get("name")
                    if not (isinstance(name, str) and name.strip()):
                        errors.append(f"{where} 的 name：星期名稱必須是文字")
                    elif name in names:
                        errors.append(f"{where} 的 name：星期名稱「{name}」重複")
                    else:
                        names.add(name)
                    if "rest" in w and not isinstance(w["rest"], bool):
                        errors.append(f"{where} 的 rest：休息日必須是 true 或 false")
        if "week_start" in cal:
            n = len(week) if isinstance(week, list) else 0
            ws = cal["week_start"]
            if not n:
                errors.append("world.json calendar.week_start：沒有設定 calendar.week 時不能寫開場是星期幾")
            elif not (_is_int(ws) and 0 <= ws < n):
                errors.append(f"world.json calendar.week_start：開場是星期幾必須是 0～{n - 1} 的整數（week 的第幾天，從 0 起）")

    def _validate_holidays(self, cal: dict, errors: list[str]) -> None:
        hs = cal.get("holidays")
        if hs is None:
            return
        if not isinstance(hs, list):
            errors.append("world.json calendar.holidays：假日必須是清單，例如 [{\"name\": \"聖誕節\", \"month\": 12, \"date\": 25}]")
            return
        for i, h in enumerate(hs):
            where = f"world.json calendar.holidays[{i}]"
            if not isinstance(h, dict):
                errors.append(f"{where}：假日必須是物件（name、month、date、rest、desc）")
                continue
            for k in h:
                if k not in HOLIDAY_KEYS:
                    errors.append(f"{where} 的 {k}：不認得的欄位（可用：{'、'.join(HOLIDAY_KEYS)}）")
            if not (isinstance(h.get("name"), str) and h["name"].strip()):
                errors.append(f"{where} 的 name：假日名稱必須是文字")
            for k in ("rest",):
                if k in h and not isinstance(h[k], bool):
                    errors.append(f"{where} 的 rest：放假必須是 true 或 false")
            if "desc" in h and not isinstance(h["desc"], str):
                errors.append(f"{where} 的 desc：假日說明必須是文字")
            if self.months:
                m, d = h.get("month"), h.get("date")
                if not (_is_int(m) and 1 <= m <= len(self.months)):
                    errors.append(f"{where} 的 month：月份必須是 1～{len(self.months)} 的整數")
                elif not (_is_int(d) and 1 <= d <= self.months[m - 1].days):
                    errors.append(f"{where} 的 date：日期必須是 1～{self.months[m - 1].days} 的整數")
            else:
                d = h.get("day_of_year")
                if not (_is_int(d) and 1 <= d <= self.days_per_year):
                    errors.append(f"{where} 的 day_of_year：沒有月份的世界用一年中的第幾天（1～{self.days_per_year}）")

    def validate_birthday(self, birthday, who: str, errors: list[str]) -> None:
        if birthday is None:
            return
        if isinstance(birthday, list):
            ok = (len(birthday) == 2 and self.months and 1 <= int(birthday[0]) <= len(self.months)
                  and 1 <= int(birthday[1]) <= self.months[int(birthday[0]) - 1].days)
        else:
            ok = isinstance(birthday, int) and 1 <= birthday <= self.days_per_year
        if not ok:
            errors.append(f"{who}：birthday 必須是 [月, 日]（需要 calendar.months）或一年中的第幾天")
