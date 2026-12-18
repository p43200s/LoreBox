"""輕重行動（0.13.0）：重行動會改變狀態，模型從自由文字判出重行動時要有關鍵字才直接執行。

- 內建的邀請、遣離、贈送、偷竊、買賣、拿取、丟棄、使用、搜刮，以及戰鬥招式，由程式分類為重行動；
  世界自訂的行動寫 heavy: true。
- 關鍵字：內建行動用 default_heavy.py 的同義詞表；招式用名稱加上共用的戰鬥詞；自訂行動用名稱加上 words。
- 「對話」輸入模式完全排除重行動（game_prompts.narrow_for_say）。
"""
import sys_appinfo as appinfo


class ConfirmNeeded(Exception):
    """模型從自由文字判出重行動、輸入裡卻沒有它的關鍵字：回合不成立，先請玩家確認。
    intent 是解析結果（action、target、item…），label 是給玩家看的「邀請同行：莉莉絲」。"""

    def __init__(self, intent: dict, label: str):
        super().__init__(f"要執行「{label}」嗎？")
        self.intent, self.label = intent, label

HEAVY_BUILTINS = ("invite", "dismiss", "give", "steal", "buy", "sell", "take", "drop", "use", "loot")


def words_table() -> dict:
    if "_words" not in globals():
        globals()["_words"] = appinfo.read_pydata(appinfo.SRC / "default_heavy.py")
    return globals()["_words"]


def is_heavy(action: dict) -> bool:
    b = action.get("builtin")
    if b:
        return b in HEAVY_BUILTINS or b == "move"   # 戰鬥招式（game_combat.move_actions）的 builtin 是 move
    return bool(action.get("heavy"))


def keywords(action: dict) -> list[str]:
    """這個行動的關鍵字：名稱，加上內建同義詞／戰鬥詞／words。"""
    out = [action.get("name", "")]
    b = action.get("builtin")
    if b:
        out += words_table().get("combat" if b == "move" else b, [])
    out += action.get("words") or []
    return [w for w in out if isinstance(w, str) and w.strip()]


def confirmed(action: dict, text: str) -> bool:
    """輸入裡有這個行動的關鍵字（不分大小寫）。"""
    t = str(text).lower()
    return any(w.lower() in t for w in keywords(action))


def needs_confirm(action: dict, text: str) -> bool:
    """模型從自由文字判出的行動要不要先請玩家確認：重行動而且輸入裡沒有它的關鍵字。"""
    return is_heavy(action) and not confirmed(action, text)
