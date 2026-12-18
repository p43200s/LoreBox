"""測試對範例世界「赤焰龍谷」的假設（run_tests 最先跑，不符時其他測試不跑）。

其他測試會用到赤焰龍谷的具體內容（誰清晨在酒館、哪些行動、數值、陣營）。使用者改了世界之後，
這裡一次列出所有不符的地方，而不是讓幾十個測試各自以難懂的方式失敗：
- 世界是刻意改的 → 修改這裡的假設，再修對應的測試（錯誤訊息會說是哪個測試用到）。
- 世界是不小心改壞的 → 照訊息改回世界。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import game_relations as relations  # noqa: E402
from game_scenario import load_scenario  # noqa: E402
from game_state import new_state, present_npcs  # noqa: E402


def world_problems() -> list[str]:
    """回傳不符合的假設（空清單＝全部符合）。世界載入失敗時只回傳載入錯誤。"""
    try:
        s = load_scenario(_paths.DATA, _paths.SID)
    except (ValueError, FileNotFoundError) as e:
        return [f"範例世界載入失敗（所有測試都會受影響）：{e}"]
    st = new_state(s)
    out: list[str] = []

    def need(ok, what: str, used_by: str) -> None:
        try:
            ok = ok()
        except Exception as e:   # noqa: BLE001  假設本身取值失敗（例如行動不存在）也算不符
            ok, what = False, f"{what}（{type(e).__name__}: {e}）"
        if not ok:
            out.append(f"{what}　← {used_by}")

    act = s.action
    pid = st["player"]["id"]
    rel = lambda a: st["rel"][a][pid]  # noqa: E731
    # 開局
    need(lambda: [p["id"] for p in s.playable] == ["亞瑟", "莉莉絲"], "可選主角是亞瑟、莉莉絲（亞瑟為預設）", "幾乎所有測試")
    need(lambda: st["location"] == "橡木酒館" and st["time"] == {"day": 1, "slot": 0, "tick": 0},
         "開局在橡木酒館，第 1 天第 0 時段第 0 刻", "幾乎所有測試")
    need(lambda: s.time_slots == ["清晨", "正午", "黃昏", "深夜"] and s.calendar.ticks == 4,
         "時段是清晨、正午、黃昏、深夜，每時段 4 刻", "test_rules TimeTests、test_sheet TurnTests")
    need(lambda: s.slot_skies == ["黎明", "白天", "黃昏", "深夜"] and len(s.calendar.months) == 12
         and [m.season for m in s.calendar.months[6:9]] == ["秋", "秋", "秋"],
         "時段天色是黎明、白天、黃昏、深夜，12 個月、7～9 月是秋季", "test_sheet TurnTests、test_rules SampleWorldTests")
    need(lambda: st["time"] and s.calendar.text(1, "清晨") == "星曆742年紅葉月初一・清晨"
         and s.calendar.season(1) == "秋",
         "開場時間顯示為「星曆742年紅葉月初一・清晨」、秋季", "test_sheet TurnTests、test_rules SampleWorldTests")
    need(lambda: s.locations["燼滅龍巢"].get("weather") == "灼熱"
         and s.calendar.weather_weights(1) == {"晴": 5, "多雲": 3, "霧": 3, "細雨": 1}
         and {"灼熱", "灰燼風暴"} <= set(s.calendar.weather_names()),
         "秋季天氣權重晴5多雲3霧3細雨1、燼滅龍巢固定灼熱、有灰燼風暴", "test_rules SampleWorldTests")
    need(lambda: s.locations["橡木酒館"].get("slot_desc", {}).get("深夜") and s.locations["橡木酒館"].get("indoor") is True,
         "橡木酒館室內、有深夜的時段描述", "test_rules SampleWorldTests")
    # 人物位置與行程
    need(lambda: present_npcs(st) == ["莉莉絲"], "開局時只有莉莉絲在場", "test_rules、test_sheet、test_server")
    need(lambda: st["npcs"]["巴林"]["location"] == "黑鐵鍛造坊" and st["npcs"]["伊格尼斯"]["location"] == "燼滅龍巢",
         "開局時巴林在黑鐵鍛造坊、伊格尼斯在燼滅龍巢", "test_sheet OverrideSummonTests、test_rules PartyTests")
    need(lambda: s.characters["莉莉絲"]["schedule"].get("正午") != "橡木酒館"
         and s.characters["莉莉絲"]["schedule"].get("黃昏") == "精靈遺跡",
         "莉莉絲正午不在橡木酒館、黃昏在精靈遺跡", "test_rules PartyTests／FactionTests、test_sheet")
    need(lambda: s.characters["亞瑟"]["schedule"].get("清晨") == "橡木酒館", "亞瑟清晨在橡木酒館（莉莉絲當主角時）",
         "test_sheet SheetTests")
    # 數值
    need(lambda: st["player"]["skills"] == {"劍術": 55, "元素魔法": 0, "鍛造": 0} and st["player"]["魔導"] == 20
         and st["player"]["status"]["魔力"] == 20, "亞瑟：劍術 55、元素魔法 0、魔導 20、魔力 20", "test_sheet")
    lil = new_state(s, protagonist="莉莉絲")["player"]
    need(lambda: lil["skills"] == {"劍術": 10, "元素魔法": 60, "鍛造": 0} and lil["魔導"] == 80
         and lil["status"] == {"生命": 75, "魔力": 100, "異常狀態": "正常"},
         "莉莉絲：劍術 10、元素魔法 60、魔導 80、生命 75、魔力 100", "test_sheet")
    need(lambda: st["inv"] == {"治療藥水": 1, "金幣": 40} and new_state(s, protagonist="莉莉絲")["inv"]["金幣"] == 35,
         "亞瑟開局有治療藥水 1、金幣 40（金幣是物品）；莉莉絲金幣 35", "test_sheet、test_rules")
    need(lambda: s.status_defs["異常狀態"]["options"][1] == {"name": "龍炎灼傷", "check_bonus": -2, "time_scale": 1.5,
                                                         "lasts": {"time": 2}, "per_slot": {"self.status.生命": -5}}
         and s.status_defs["魔力"].get("on_min") == {"self.status.生命": -10},
         "龍炎灼傷持續 2 時段、每時段生命 -5；魔力耗盡時生命 -10", "test_rules SampleWorldTests")
    need(lambda: rel("莉莉絲")["信任"] == 10 and rel("巴林")["信任"] == 15, "莉莉絲對亞瑟信任 10、巴林對亞瑟信任 15",
         "test_rules PartyTests（邀請門檻 20）")
    need(lambda: [t for t in s.skill_defs["劍術"]["tiers"] if t[1] == "熟練"] == [[40, "熟練"]]
         and s.skill_defs["劍術"]["grow"] == "3 if v < 40 else 2 if v < 75 else 1",
         "劍術 40 起為「熟練」，grow 是 3／2／1（40、75 分界）", "test_sheet SheetTests")
    # 行動
    need(lambda: act("喝酒請客")["ticks"] == 2 and act("喝酒請客")["where"] == ["橡木酒館"] and "check" in act("喝酒請客"),
         "「喝酒請客」耗 2 刻、限橡木酒館、有檢定", "test_rules、test_sheet、test_server、離線腳本")
    need(lambda: act("請教劍術")["ticks"] == 3, "「請教劍術」耗 3 刻", "test_rules TimeTests")
    need(lambda: act("請教元素魔法")["skill"] == {"id": "元素魔法", "teach": True, "grow": 3},
         "「請教元素魔法」是請教、倍率 3", "test_sheet SheetTests")
    need(lambda: act("自主修練")["skill"] == {"grow": 2} and act("自主修練")["cost"] == {"player.status.魔力": -10},
         "「自主修練」倍率 2、耗魔力 10", "test_sheet SheetTests")
    need(lambda: act("研讀寒冰卷軸")["items"] == ["寒冰卷軸"], "「研讀寒冰卷軸」限定物品寒冰卷軸", "test_rules TargetTests")
    need(lambda: act("破甲斬擊")["skill"]["id"] == "劍術" and "grow" not in act("破甲斬擊")["skill"],
         "「破甲斬擊」綁定劍術、沒有倍率", "test_sheet SheetTests")
    need(lambda: act("酒館歇息") and "check" not in act("酒館歇息"), "「酒館歇息」存在且沒有檢定", "test_engine、test_memory_workshop")
    need(lambda: s.builtin("invite")["requires"] == "npc.stance != '敵對' and npc.信任 >= 20",
         "「邀請同行」條件是「不敵對且信任 ≥ 20」", "test_format、test_rules PartyTests")
    need(lambda: list(s.modes) == ["龍巢決戰"], "唯一的模式是「龍巢決戰」", "test_format")
    need(lambda: s.combat["mode"] == "龍巢決戰" and s.combat["dying"] == {"status": "異常狀態", "option": "瀕死"},
         "戰鬥模式是「龍巢決戰」，瀕死是異常狀態的「瀕死」", "test_combat、test_format CombatFormatTest、test_server")
    need(lambda: s.characters["伊格尼斯"]["moves"] and s.characters["莉莉絲"]["moves"]
         and "火蜥蜴" in s.enemies, "紅龍與莉莉絲會招式、有敵人「火蜥蜴」", "test_combat、test_server、web_ui")
    # 地點、物品、事件
    need(lambda: s.objects["補給箱"][0] == "橡木酒館" and s.objects["補給箱"][1]["item"] == "治療藥水"
         and "巨龍懸賞令" in s.objects, "橡木酒館有「補給箱」（可撿起治療藥水）與「巨龍懸賞令」", "test_rules、test_format")
    need(lambda: [e["to"] for e in s.locations["橡木酒館"]["exits"]] == ["黑鐵鍛造坊", "村莊廣場"],
         "橡木酒館的出口依序是黑鐵鍛造坊、村莊廣場", "test_rules、test_sheet、test_memory_workshop")
    need(lambda: act("喝酒請客")["cost"] == {"inv.金幣": -5, "flags.今日請客": 1}
         and any(e["name"] == "新的一天" for e in s.events),
         "「喝酒請客」花 5 金幣並計次（flags.今日請客），「新的一天」事件歸零", "test_rules SampleWorldTests")
    need(lambda: act("潑灑聖水")["with_item"] == {"聖水": 1} and act("潑灑聖水")["modes"] == ["龍巢決戰"]
         and act("購買聖水")["where"] == ["神殿"],
         "「潑灑聖水」搭配聖水 1（龍巢決戰中）、「購買聖水」限神殿", "test_rules SampleWorldTests")
    need(lambda: {"治療藥水", "寒冰卷軸"} <= {it["id"] for it in s.items}, "物品有治療藥水、寒冰卷軸", "多個測試")
    need(lambda: (_paths.DATA / "worlds" / _paths.WORLD / "events.json").is_file(), "有 events.json", "test_rules、test_format")
    need(lambda: (_paths.DATA / "worlds" / _paths.WORLD / "scn_集結啟程__relations.json").is_file(),
         "有 scn_集結啟程__relations.json", "test_memory_workshop")
    # 交易、任務、贈禮、AI 新增（0.9.0）
    need(lambda: s.trade["currency"] == "金幣" and [x["item"] for x in s.characters["巴林"]["shop"]]
         == ["精鋼長劍", "矮人圓盾", "治療藥水"] and s.characters["巴林"]["shop"][0]["price"] == "35 - npc.信任 // 10"
         and s.characters["巴林"]["on_give"][0]["items"] == ["矮人烈酒"],
         "貨幣是金幣；巴林賣精鋼長劍（35－信任//10）、矮人圓盾、治療藥水，收到矮人烈酒加信任",
         "test_trade_quests SampleWorldContentTests")
    need(lambda: [q["id"] for q in s.quests][:3] == ["集結勇士", "巴林的酒", "龍鱗之劍"]
         and s.quests[1].get("start") is False and s.quests[1].get("giver") == "巴林" and s.quests[2].get("hidden"),
         "第一章任務：集結勇士（開局進行中）、巴林的酒（委託人巴林，start false）、龍鱗之劍（隱藏，拿到礦石才接下）",
         "test_trade_quests SampleWorldContentTests")
    need(lambda: next(q for q in s.quests if q["id"] == "打聽龍的弱點").get("board") == "巨龍懸賞令"
         and s.meta.get("skeleton") and len(s.meta["skeleton"]["acts"]) == 3,
         "0.13.0：酒館的巨龍懸賞令是布告欄（打聽龍的弱點）；第一章有三幕的劇情骨架", "test_trade_quests SampleWorldContentTests")
    need(lambda: next(e for e in s.events if e["name"] == "夜半龍嘯").get("interrupt") is False
         and any(e["name"] == "莉莉絲的護符" for e in s.events) and s.items and "use" in next(
             it for it in s.items if it["id"] == "精靈護符"),
         "夜半龍嘯不打斷睡眠；莉莉絲信任 35 以上送精靈護符（可使用）",
         "test_custom InterruptTests、test_trade_quests SampleWorldContentTests")
    need(lambda: s.world["generate"]["quest"] is True and s.enemies["火蜥蜴"].get("loot"),
         "AI 可以新增任務（generate.quest）；火蜥蜴有掉落物", "test_create")
    # 第二章
    try:
        s2 = load_scenario(_paths.DATA, _paths.SID2)
    except (ValueError, FileNotFoundError) as e:
        out.append(f"第二章載入失敗：{e}　← test_rules SampleWorldTests")
    else:
        need(lambda: s2.meta["continues"] == ["集結啟程"] and s2.meta["inherit"].get("party") is True
             and s2.meta["start"]["location"] == "山腳營地" and s2.meta["start"]["party"] == ["莉莉絲", "希爾薇"],
             "第二章接續集結啟程、繼承同行者、從山腳營地開始、預設同行莉莉絲與希爾薇", "test_rules SampleWorldTests")
        need(lambda: [e["name"] for e in s.meta["endings"]] == ["壯志未酬", "同伴齊聚", "結伴上路", "孤身上路"]
             and s.action("出發遠征")["where"] == ["北門哨站"],
             "第一章結局是壯志未酬（生命歸零）、同伴齊聚、結伴上路、孤身上路，在北門哨站「出發遠征」",
             "test_rules SampleWorldTests")
    # 陣營
    need(lambda: list(s.factions) == ["王國", "精靈", "矮人", "龍"], "陣營依序是王國、精靈、矮人、龍", "test_format、test_rules")
    need(lambda: [st["player"]["factions"], *(st["npcs"][c]["factions"] for c in ("莉莉絲", "巴林", "伊格尼斯"))]
         == [["王國"], ["精靈"], ["矮人"], ["龍"]], "亞瑟王國、莉莉絲精靈、巴林矮人、伊格尼斯龍", "test_rules FactionTests")
    need(lambda: [relations.faction_stance(s, a, b) for a, b in
                  (("王國", "精靈"), ("王國", "矮人"), ("王國", "龍"), ("精靈", "龍"), ("精靈", "矮人"))]
         == ["盟友", "盟友", "敵對", "敵對", "中立"], "王國與精靈、矮人盟友；龍與其他敵對；精靈與矮人中立",
         "test_rules FactionTests")
    # 另外兩個範例世界（test_examples 只做通用檢查，只依賴這幾點）
    for sid, what in ((f"{_paths.WORLD_XIAN}.問鼎長生", "太虛仙途「問鼎長生」"),
                      (f"{_paths.WORLD_SCHOOL}.青春三年戀愛物語", "星見學園「青春三年戀愛物語」")):
        try:
            other = load_scenario(_paths.DATA, sid)
        except (ValueError, FileNotFoundError) as e:
            out.append(f"{what}載入失敗：{e}　← test_examples")
            continue
        if sid.startswith(_paths.WORLD_XIAN):
            need(lambda: bool(other.combat) and bool(other.enemies) and len(other.playable) >= 2,
                 "太虛仙途有戰鬥、敵人範本、兩位以上可選主角", "test_examples test_combat_where_available")
        else:
            need(lambda: not other.combat, "星見學園沒有戰鬥（確認引擎不需要戰鬥）", "test_examples")
    return out


class WorldAssumptionTests(unittest.TestCase):
    def test_sample_world_matches_tests(self):
        problems = world_problems()
        self.assertEqual(problems, [], "範例世界「赤焰龍谷」和測試的假設不符：\n  - " + "\n  - ".join(problems))


if __name__ == "__main__":
    unittest.main()
