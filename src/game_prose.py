"""敘事文字的處理（0.13.0，從 Myriad 移植）：重複偵測與引號統一。

- 重複偵測：這一回合的正文用中文 3 字、4 字片段和前 3 回合比對，重複的比例超過 REPEAT_THRESHOLD 就自動重寫
  （最多 MAX_REWRITES 次，每次溫度加 REWRITE_TEMP_STEP），重寫時畫面清掉重播並顯示「重寫中（1/2）」。
- 引號統一：串流顯示和存檔都把 “”、‘’、〝〞、﹁﹂、﹃﹄ 與半形 " 轉成「」『』（QuoteFixer 逐字處理，串流與整段結果一致）。
"""
import unicodedata

NGRAMS = (3, 4)
LOOKBACK = 3
REPEAT_THRESHOLD = 0.35
MAX_REWRITES = 2
REWRITE_TEMP_STEP = 0.15


def _plain(s: str) -> str:
    return "".join(ch for ch in str(s).lower() if not ch.isspace() and unicodedata.category(ch)[0] not in "PSZ")


def _grams(text: str, n: int) -> list[str]:
    s = _plain(text)
    return [s[i:i + n] for i in range(len(s) - n + 1)]


def repetition_rate(current: str, previous: list[str]) -> float:
    """current 的片段有多少比例已經在最近 LOOKBACK 回合出現過（3 字、4 字取較大的）。"""
    recent = [p for p in previous[-LOOKBACK:] if p]
    worst = 0.0
    for n in NGRAMS:
        grams = _grams(current, n)
        if not grams:
            continue
        seen = {g for p in recent for g in _grams(p, n)}
        worst = max(worst, sum(g in seen for g in grams) / len(grams))
    return worst


def should_rewrite(rate: float, attempt: int) -> bool:
    """attempt：已經重寫了幾次。"""
    return rate > REPEAT_THRESHOLD and attempt < MAX_REWRITES


_MAP = {"“": "「", "”": "」", "‘": "『", "’": "』", "〝": "「", "〞": "」", "〟": "」",
        "﹁": "「", "﹂": "」", "﹃": "『", "﹄": "』", "＂": '"'}


class QuoteFixer:
    """逐字轉換引號。半形 " 依出現順序輪流當開、關引號（同一段正文從頭到尾用同一個 QuoteFixer）。"""

    def __init__(self):
        self.open = False

    def __call__(self, text: str) -> str:
        out = []
        for ch in text:
            ch = _MAP.get(ch, ch)
            if ch == '"':
                ch = "」" if self.open else "「"
                self.open = not self.open
            out.append(ch)
        return "".join(out)


def fix_quotes(text: str) -> str:
    return QuoteFixer()(text)
