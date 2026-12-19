"""回合控制器：意圖解析 → 規則裁定 → 說書人敘事，並負責長期記憶、撤回、重寫敘事與存讀檔。

不依賴任何 UI：網頁版與開發者主控台（main.py）都只呼叫這裡的方法。
"""
import copy
import json
import random
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

import eng_narrative as nar
from eng_llm import LLMClient, LLMError
import game_cards as cards
import game_combat as combat
import game_create as create
import game_director as director
import game_export
import game_generate as gen
import game_heavy as heavy
import game_hooks as hooks
import game_memory as mem
import game_plans as plans
import game_prose as prose
import game_quests as quests
import game_relations as relations
import game_rules as rules
import game_skeleton as skeleton
import game_suggest as sug
import game_adjust as adjust
import game_transfer as transfer
import sys_appinfo as appinfo
import sys_saves as saves
from game_expr import ExprError, evaluate
from game_prompts import (agenda_of, build_intent_request, build_narrator_messages, build_turn_message, foreshadow_text,
                          guard_custom, guard_focus, guard_go, guard_look, layered, locations_layered, nearby_text, normalize_intent, normalize_item,
                          novel_text, other_action_id, plain_narration, present_cards_text, route_step, trim_to_sentence,
                          clean_narration, last_said_text, verdict_of)
from game_rules import InvalidAction, resolve
from game_scenario import Scenario, effect_target, is_tag, load_scenario, narration_settings
from game_state import build_ctx, new_state, present_npcs, time_text, update_ages


CHANGED_PREFIX = "世界設定在這局上次存檔後改過："


class Game:
    def __init__(self, scen: Scenario, llm: LLMClient | None, cfg: dict, state: dict | None = None,
                 protagonist: str = "", player_name: str = "", legacy: dict | None = None, custom: dict | None = None):
        """legacy：上一章的傳承包（game_export.read_legacy），開新局時依劇本的 inherit 帶入。
        custom：自創主角的人物卡（game_cards），給了就以 $custom 當主角。"""
        self.scen = scen
        self.llm = llm
        self.cfg = cfg
        self.initial_state = state or new_state(scen, player_name, protagonist, legacy, custom=custom)
        if state is None:   # 敘事導演的亂數種子：每一局不同，同一局重播結果相同
            self.initial_state["director"]["seed"] = random.randrange(2**31)
        self.legacy_dir: Path = appinfo.LEGACY   # 結局時傳承包寫到這裡（測試可改）
        self.state = copy.deepcopy(self.initial_state)
        self.upgraded_from: int | None = None   # 讀檔時從哪個舊版本升級上來（UI 可提示）
        # 開局或讀檔時要提示玩家的事（UI 提示一次）：世界有錯而停用的項目（scen.disabled）、讀檔時因為世界改過而做的調整
        self.load_notes: list[str] = list(scen.disabled)
        self.game_id = uuid.uuid4().hex   # 這一局的識別碼（讀檔沿用）：判斷自動存檔是不是這一局的
        # 第 0 筆是開場白；之後每筆是一回合的完整紀錄（含回合結束後的狀態快照）
        self.turns: list[dict] = [{"turn": 0, "input": "", "at": self._at(self.initial_state),
                                   "narration": scen.opening_for(self.initial_state["player"]["id"])}]
        # 節（每次壓縮的那一段回合）與給說書人的合併摘要，見 game_memory；撤回時一起退回
        self.sections: list[dict] = []
        self.digest: dict = mem.digest_of([])
        self.last_messages: list[dict] = []
        self.memory_log: list[str] = []
        self.memory_error = ""   # 最近一次摘要失敗的原因（成功後清空；畫面提示用）
        self.suggestions: list[dict] = []
        self.last_suggest_info: dict = {}
        self._mem_lock = threading.Lock()
        self._early_chunk = False   # 說書人 prompt 超出預算、略去了舊原文：下次背景摘要不等視窗滿就先壓縮
        # 估計 token 數的校正係數：實際 token 數÷估計值（每回合依模型回報的 prompt tokens 更新，不存檔，讀檔時從回合紀錄重算）。
        # 0.11.0 實測 Gemma 4 E2B 約 0.86，不校正時 4G 的 8192 context 還剩一成多就開始裁內容
        self.tok_ratio = 1.0
        self._tok_measured = 0
        self._mem_thread: threading.Thread | None = None
        # 撤回的回合（最近撤回的在最後）與撤回前的摘要，給「重做」用；任何其他改變都會清空。不寫進存檔
        self.redo_stack: list[dict] = []
        self._planned: tuple | None = None   # 背景規劃好、還沒套用的劇情骨架（start_planning）

    @property
    def state(self) -> dict:
        return self._state

    @state.setter
    def state(self, value: dict) -> None:
        """換掉整份狀態（開局、撤回、重做、讀檔、裁定失敗還原）時，AI 新增的事物要重新疊到 scen 上。"""
        self._state = value
        create.sync(self.scen, value)

    @property
    def novel(self) -> bool:
        """小說系統（伏筆池、敘事導演、劇情骨架、人物動機，0.13.0）：沒有 AI 時整個停用。"""
        return self.llm is not None

    def _check(self, src) -> bool:
        """用目前狀態判斷運算式（幕次的 until）；運算式錯誤時當作不成立。"""
        try:
            return bool(evaluate(src, build_ctx(self.scen, self.state)))
        except ExprError:
            return False

    def start_planning(self) -> None:
        """開新局後，劇本沒寫骨架時在背景請 AI 規劃一份（只在還沒開始玩、能做 JSON 呼叫時）。
        模型呼叫在背景執行緒；結果由 wait_memory（每回合開始時）套用，預定轉折各建一條伏筆。失敗時照常玩，沒有骨架。"""
        if not self.novel or not nar.can_json(self.llm) or self.state.get("skeleton") or len(self.turns) > 1:
            return
        msgs, schema = skeleton.plan_request(self.scen, self.state), skeleton.plan_schema()
        sampling = {**self.cfg["sampling"].get("summary", {}), "temperature": 0.7, "max_tokens": 900}
        llm = self.llm

        def work():
            try:
                self._planned = skeleton.clean_plan(llm.complete_json(msgs, schema, sampling), self.scen)
            except Exception as e:   # noqa: BLE001  規劃失敗不影響遊戲
                self.memory_log.append(f"骨架規劃失敗：{e}")

        self._mem_thread = threading.Thread(target=work, daemon=True)
        self._mem_thread.start()

    def _apply_plan(self) -> None:
        planned, self._planned = self._planned, None
        if not planned or len(self.turns) > 1 or self.state.get("skeleton"):
            return
        sk, notes = planned
        if sk is None:
            self.memory_log.append("骨架規劃失敗：" + "；".join(notes))
            return
        self.state["skeleton"] = sk
        skeleton.plant_twists(self.state)
        self._commit()
        self.memory_log.append(f"AI 規劃了劇情骨架：{len(sk['acts'])} 幕、{len(sk['twists'])} 個預定轉折"
                               + (f"（{'；'.join(notes)}）" if notes else ""))

    def _at(self, state: dict) -> dict:
        """回合開始當下的時間與地點（故事區的分隔線、匯出故事都用它）。day、loc_id 給分隔線判斷跨日與移動。"""
        return {"time": time_text(self.scen, state), "loc": self.scen.locations[state["location"]]["name"],
                "day": state["time"]["day"], "loc_id": state["location"]}

    # === 回合 ===

    def _real_action(self, action: str) -> str:
        """模型清單裡模式的退出行動以名稱表示（見 game_prompts.intent_id），換回內部 id。"""
        ex = rules.mode_exit_action(self.scen, self.state)
        if ex and action == ex["name"] and action not in {a["id"] for a in self.scen.actions}:
            return ex["id"]
        return action

    def parse_intent(self, text: str, mode: str = "act") -> dict:
        """mode：act 行動（一般解析）、say 對話（候選只有以在場人物為對象的行動，有交談焦點時鎖定焦點）、
        narrate 敘事（玩家只是在寫故事：不呼叫模型，當作「其他」）。"""
        other = other_action_id(self.scen)
        if mode == "narrate":
            keep = next((f"npc:{c}" for c in self.state.get("focus", []) if c in self.state["npcs"]), "self")
            return {"action": other, "target": keep, "source": "narrate", "note": "敘事模式：不解析行動"}
        if self.llm is None:
            return {"action": other, "target": "self", "source": "offline", "note": "無 AI 模式請點選行動"}
        if not nar.can_json(self.llm):   # 手動拋接：意圖用左鍵行動或行動清單，直接打字的當作「其他」
            return {"action": other, "target": "self", "source": "relay",
                    "note": "手動拋接模式不解析輸入，沒有點選行動時當作「其他」"}
        msgs, schema, options = build_intent_request(
            self.scen, self.state, text, self.turns[-1]["narration"],
            with_reason=bool(self.cfg.get("game", {}).get("intent_reason", False)), mode=mode)
        try:
            raw = self.llm.complete_json(msgs, schema, self.cfg["sampling"]["intent"])
            action, target, note = normalize_intent(raw, options, self.state, other)
            action = self._real_action(action)
            if not note:
                action, target, note = guard_go(self.scen, self.state, action, target, text, options, other)
            if not note:
                action, target, note = guard_look(self.scen, action, target, text, options, other)
            if not note:
                action, target, note = guard_custom(self.scen, action, target, text, options, other)
            if not note:
                action, target, note = guard_focus(self.scen, self.state, action, target, text, options)
            goal = None
            if action == other and (step := route_step(self.scen, self.state, text, options)):   # 目的地不相鄰：先走一站
                action, target, goal = step
                note = "；".join(x for x in (note, f"目的地「{self.scen.locations[goal]['name']}」不相鄰，先往"
                                                    f"「{self.scen.locations[target[5:]]['name']}」走") if x)
            item = normalize_item(self.scen, self.state, action, raw.get("item"))   # 組合互動的物品（其他行動是 None）
            return {"action": action, "target": target, "item": item, "source": "llm", "raw": raw, "note": note,
                    "seconds": round(self.llm.last_stats.get("seconds", 0), 2), **({"goal": goal} if goal else {})}
        except LLMError as e:
            return {"action": other, "target": "self", "source": "fallback", "note": str(e)}

    def play(self, text: str, on_token: Callable[[str], None], forced: dict | None = None,
             stop: threading.Event | None = None,
             before_narrate: Callable[[dict], None] | None = None, defer_memory: bool = False,
             mode: str = "act", on_event: Callable[[dict], None] | None = None) -> dict:
        """執行一回合。forced={"action": 行動 id, "target": 對象 ref, "item": 物品 id（組合互動，選填）}
        可跳過 LLM 意圖解析（指令模式、點選選單）。
        before_narrate(record) 在裁定完成、敘事開始前呼叫（UI 可先顯示擲骰結果）。
        defer_memory=True 時不自動開始背景摘要，呼叫端稍後自行呼叫 start_memory()
        （網頁版先產生建議選項、再整理記憶，玩家等待較短）。
        on_event(dict)：串流中的其他通知（重複太多要重寫時 {"type": "rewrite", "attempt", "max"}，畫面清掉重播）。
        「行動」模式下模型從自由文字判出重行動、輸入裡沒有關鍵字時丟 heavy.ConfirmNeeded（回合不成立，狀態不變）。
        任何階段出錯都會還原狀態，回合不成立。"""
        self.wait_memory()
        if self.state.get("ending"):
            raise InvalidAction(f"故事已經結束（{self.state['ending']['name']}），可以撤回上一回合或開新局")
        self.suggestions = []
        snapshot = copy.deepcopy(self.state)
        try:
            # 背景完成的節檢查在回合開始時套用，處理結果屬於這一回合（回合不成立就一起還原，撤回這一回合時重新套用）
            reviewed = self._apply_reviews()
            at = self._at(self.state)
            present_before = set(present_npcs(self.state))
            # 先讓送客的人離開、安排出場的人到，意圖解析才認得目前在場的人
            arrivals = rules.process_send_offs(self.scen, self.state) + rules.process_summons(self.scen, self.state)
            # 敘事導演：玩家停滯夠久時安排一個事件（世界事件跟著這一回合結算；通用牌給說書人當寫作指示）
            pick = director.decide(self.scen, self.state, rules.director_events(self.scen, self.state)) \
                if self.novel else None
            intent = dict(forced, source="command") if forced else self.parse_intent(text, mode)
            intent["target"] = intent.get("target") or "self"
            if not forced and mode == "act" and intent.get("source") == "llm":
                act = rules.find_action(self.scen, self.state, intent["action"])
                if act and heavy.needs_confirm(act, text):
                    label = act["name"] + (f"：{rules.option_name(self.scen, self.state, act, intent['target'])}"
                                           if intent["target"] != "self" else "")
                    raise heavy.ConfirmNeeded(intent, label)
            kind, _, who = intent["target"].partition(":")
            if kind == "absent" and who in present_npcs(self.state):   # 點選時還沒到、回合開始時剛被安排到場（0.11.2）
                intent["target"] = f"npc:{who}"
            seed = random.randrange(2**31)
            result = resolve(self.scen, self.state, intent["action"], intent["target"], random.Random(seed),
                             player_input=text, arrivals=arrivals, item=intent.get("item"), goal=intent.get("goal"),
                             director_event=pick["id"] if pick and pick["kind"] == "event" else None)
            intent["item"] = result["item"]   # 只有一件可用時由規則自動選定；寫進紀錄，重播一致
            if result.get("builtin") == "other" and intent.get("source") == "llm" \
                    and (v := verdict_of(self.scen, self.state, intent.get("raw"), intent["target"])):
                result["verdict"] = v   # 「其他」由 AI 裁定（0.14.0）：說書人照結果寫，畫面標「AI 裁定」
            goal = intent.get("goal")
            if goal and goal in self.scen.locations and self.state["location"] != goal:   # 說書人才不會寫成已經抵達
                far, now = self.scen.locations[goal]["name"], self.scen.locations[self.state["location"]]["name"]
                result["facts"].append(f"{self.state['player']['name']}要去{far}，這一趟只走到{now}，還沒到{far}"
                                       f"（敘事停在{now}，不可寫進入或抵達{far}，也不可描寫{far}裡面的景象與人物）")
            record = {"turn": self.state["turn"], "input": text, "at": at, "intent": intent, "seed": seed,
                      "result": result, "narration": ""}
            if self.novel:
                if pick and pick["kind"] == "event" and pick["id"] not in result["events"]:
                    pick = None   # 結算時條件已經不成立
                advanced = skeleton.check_until(self.state, self._check) and skeleton.advance(self.state, self.state["turn"])
                director.update(self.state, self.state["turn"], moved=at["loc_id"] != self.state["location"],
                                new_chars=bool(set(present_npcs(self.state)) - present_before), progressed=advanced,
                                changed=bool(result["deltas"]), pick=pick)
                record["director"] = pick
                if advanced:
                    record["act_advanced"] = True
            if before_narrate:
                before_narrate(record)
            record["narration"] = self._narrate(record, on_token, stop, on_event)
            record["state"] = copy.deepcopy(self.state)
        except BaseException:
            self.state = snapshot
            raise
        self.turns.append(record)
        self.redo_stack = []
        self.load_notes = []   # 玩了一回合，讀檔時的調整說明不再提示
        self._mark_reviews(reviewed, len(self.turns) - 1)
        self._relay_section(record)
        self._relay_novel(record)
        if result.get("ending"):
            self.save_legacy(record)
        if not defer_memory:
            self.start_memory()
        return record

    def _narrate(self, record: dict, on_token, stop, on_event=None) -> str:
        """record 尚未加入 self.turns，因此 self.turns 正好是「這回合之前」的歷史。"""
        mc = self.mem_cfg
        scan = mem.lore_scan_text(self.scen, self.state, self.turns, record["input"], mc["lore_scan_turns"])
        lore = mem.select_lore(self.scen, self.state, scan, mc["lore_max_entries"],
                               player_input=record["input"], force_ids=record["result"].get("revealed", []))
        msgs = self._fit_budget(record, scan, lore)
        self.last_messages = msgs
        if self.llm is None:  # 無 AI：裁定的事實由程式排成段落
            text = plain_narration(self.scen, self.state, record["result"])
            on_token(text)
            return text
        t0 = time.monotonic()
        ending = bool(record["result"].get("ending"))
        sampling = {**self.cfg["sampling"]["narrate"], "max_tokens": self._reply_tokens(ending)}
        rng = None
        kind = getattr(self.llm, "kind", "local")
        if kind == "manual":   # 手動拋接沒有背景摘要：需要壓縮成新的一節時，請網頁版 AI 附上節摘要；伏筆每回合附上
            rng = mem.pending_chunk(len(self.turns), self.sections, self.mem_cfg)
            self.llm.extra = {**(mem.relay_section_request(rng, mem.section_chars(self.mem_cfg)) if rng else {}),
                              "伏筆": hooks.RELAY_REQUEST,
                              **({"物品": transfer.RELAY_REQUEST} if transfer.enabled(self.scen) else {}),
                              **({"數值": adjust.RELAY_REQUEST} if adjust.enabled(self.scen) else {})}
        # 引號在串流時就轉成「」『』；正文和前 3 回合太像時自動重寫（溫度逐次調高），畫面清掉重播
        previous = [t.get("narration", "") for t in self.turns[-prose.LOOKBACK:]]
        attempt = 0
        while True:
            fixer = prose.QuoteFixer()
            temp = float(sampling.get("temperature", 0.8)) + attempt * prose.REWRITE_TEMP_STEP
            text = self.llm.stream(msgs, {**sampling, "temperature": round(temp, 2)}, lambda t: on_token(fixer(t)), stop)
            text = prose.fix_quotes(text)
            if kind == "manual":
                break
            rate = prose.repetition_rate(text, previous)
            if not prose.should_rewrite(rate, attempt):
                break
            attempt += 1
            record.setdefault("rewrites", []).append(round(rate, 2))
            if on_event:
                on_event({"type": "rewrite", "attempt": attempt, "max": prose.MAX_REWRITES})
        st = self.llm.last_stats
        if kind == "manual":
            record["relay"] = {"notes": list(self.llm.last_notes)}
            if rng and self.llm.last_blocks.get("節摘要"):
                record["_relay_section"] = {"range": list(rng), "text": self.llm.last_blocks["節摘要"]}
            if self.llm.last_blocks.get("伏筆"):
                record["_relay_hooks"] = self.llm.last_blocks["伏筆"]
            if self.llm.last_blocks.get("物品"):
                record["_relay_items"] = self.llm.last_blocks["物品"]
            if self.llm.last_blocks.get("數值"):
                record["_relay_stats"] = self.llm.last_blocks["數值"]
        # 清掉亂碼與結尾問玩家的句子；寫到上限被截斷時收在最後一個完整的句子
        # （已經顯示的部分，畫面以 done 的正文為準）。結局也收，只是不截太多；手動拋接是使用者貼回來的完整回覆，只清不截。
        world = msgs[0]["content"] if msgs and msgs[0].get("role") == "system" else ""
        cut = clean_narration(text, world)
        if kind != "manual":
            cut = trim_to_sentence(cut, keep=0.8 if ending else 0.6)
        if cut != text:
            record["trimmed_tail"] = len(text) - len(cut)
            text = cut
        record["chars"] = len(text)
        self._calibrate((st.get("prompt_n") or 0) + (st.get("cache_n") or 0), record.get("prompt_estimate"))
        record["narrate_stats"] = {
            "seconds": round(time.monotonic() - t0, 2),
            "prompt_tokens": st.get("prompt_n"), "cached_tokens": st.get("cache_n"),
            "gen_tokens": st.get("predicted_n"),
            "tok_per_s": round(st["predicted_per_second"], 1) if st.get("predicted_per_second") else None,
        }
        if not text:
            raise LLMError("模型沒有產生任何文字")
        return text

    def _calibrate(self, real: int, estimate: int | None) -> None:
        """校正 token 估計：實際÷估計，取平均，限制在 0.7～1.5 倍。"""
        if real and estimate:
            r = min(1.5, max(0.7, real / estimate))
            self.tok_ratio = r if self._tok_measured == 0 else (self.tok_ratio * 2 + r) / 3
            self._tok_measured += 1

    def _calibrate_from_turns(self, last: int = 5) -> None:
        """讀檔後用最近幾回合記下的實際 token 數重算校正係數（係數本身不存檔），讀檔後的前幾回合才不會高估而提早裁內容。"""
        for t in self.turns[-last:]:
            st = t.get("narrate_stats") or {}
            self._calibrate((st.get("prompt_tokens") or 0) + (st.get("cached_tokens") or 0), t.get("prompt_estimate"))

    def _reply_tokens(self, ending: bool) -> int:
        """說書人回應的 max_tokens：結局回合寫得比較長；平常依字數上限設軟上限（中文大約一字一 token，留五成餘裕）。"""
        base = int(self.cfg.get("sampling", {}).get("narrate", {}).get("max_tokens", 1024))
        if ending:
            return max(base, 2048)
        return min(base, int(narration_settings(self.scen, self.state)["length"]["max"] * 1.5) + 80)

    def prompt_budget(self, ending: bool = False) -> int:
        """說書人 prompt 可用的 token 數：context 大小扣掉這回合回應的上限與安全餘量。"""
        ctx = int(self.cfg.get("server", {}).get("ctx_size", 16384))
        return ctx - self._reply_tokens(ending or bool(self.state.get("ending"))) - 512

    def _fit_budget(self, record: dict, scan: str, lore: list[dict]) -> list[dict]:
        """組出說書人訊息；估計長度超過預算時，依序縮減：關鍵字 → 大事記 → 不在場人物 → 最舊的原文回合。
        剛解鎖的秘密不會被裁掉。裁掉了什麼記在 record["trimmed"]，除錯面板看得到。"""
        mc, scen, st = self.mem_cfg, self.scen, self.state
        layer = layered(scen, st, mc["full_cards_max"])
        loc_layer = locations_layered(scen, mc["full_locations_max"])
        nearby = nearby_text(scen, st) if loc_layer else ""
        cards = present_cards_text(scen, st, layer)
        forced = set(record["result"].get("revealed", []))
        lore = list(lore)
        n_chron = mc["chronicle_entries"]
        absent_only = None
        window = self.turns[mem.window_start(self.sections):]
        budget, trimmed = self.prompt_budget(bool(record["result"].get("ending"))), []

        foreshadow = foreshadow_text(scen, st, sug.pick_hints(scen, st))
        novel = novel_text(scen, st, record.get("director")) if self.novel else ("", "")
        prev = next((t for t in reversed(self.turns) if t is not record), {})
        corrections = mem.corrections_of(self.sections) + list(prev.get("rejected") or [])
        last_said = last_said_text(self.turns, st, record["result"].get("target") or "")

        def build():
            turn_msg = build_turn_message(
                scen, st, record["input"], record["result"],
                chronicle=mem.format_chronicle(st, n_chron), lore=mem.format_lore(lore),
                cards=cards, absent_only=absent_only, foreshadow=foreshadow, nearby=nearby, corrections=corrections,
                last_said=last_said, novel=novel)
            return build_narrator_messages(scen, st, window, self.summary, turn_msg, layer, loc_layer)

        while True:
            msgs = build()
            if mem.estimate_tokens(msgs) * self.tok_ratio <= budget:
                break
            cut = [e for e in lore if e.get("id") not in forced]
            if cut:
                lore.remove(cut[-1])
                trimmed.append(f"關鍵字「{cut[-1].get('name') or cut[-1].get('id', '')}」")
            elif n_chron > 3:
                n_chron = max(3, n_chron // 2)
                trimmed.append(f"大事記只留 {n_chron} 條")
            elif absent_only is None:
                absent_only = {c for c in st["npcs"] if st["npcs"][c]["name"] in scan}
                trimmed.append("不在場人物只列最近提到的")
            elif len(window) > 1:
                # 一次略去一整段（summary_chunk 回合）並提早壓縮成一節：之後幾回合的前綴不變，prompt cache 才能命中
                # （逐回合各裁一回合的話，每回合前綴都不同，快取每回合都失效）
                n = min(mc["summary_chunk"], len(window) - 1)
                window = window[n:]
                trimmed.append(f"略去 {n} 回合舊原文（提早壓縮成一節）")
                self._early_chunk = True
            else:
                trimmed.append("已無可縮減的內容")
                break
        record["lore"] = [e.get("id", e["content"][:12]) for e in lore]
        record["prompt_estimate"] = mem.estimate_tokens(msgs)
        # AI 記憶容量（0.12.0 的情境健康度）：各部分的估計 token（乘上校正係數），和預算一起給畫面看占比
        est = lambda text: round(mem.estimate_tokens([{"content": text}]) * self.tok_ratio) if text else 0   # noqa: E731
        whole = round(record["prompt_estimate"] * self.tok_ratio)
        parts = {"系統設定": est(msgs[0]["content"]), "前情摘要": est(self.summary),
                 "近期原文": round(mem.estimate_tokens(msgs[1:-1]) * self.tok_ratio) - est(self.summary) if len(msgs) > 2 else 0,
                 "大事記": est(mem.format_chronicle(st, n_chron)), "相關設定": est(mem.format_lore(lore)),
                 "人物與地點": est(cards) + est(nearby)}
        parts["近期原文"] = max(0, parts["近期原文"])
        parts["本回合情境與裁定"] = max(0, whole - sum(parts.values()))
        record["prompt_parts"] = parts
        record["budget"] = budget
        if trimmed:
            record["trimmed"] = trimmed
        return msgs

    def reroll(self, on_token: Callable[[str], None], stop: threading.Event | None = None,
               on_event: Callable[[dict], None] | None = None) -> dict:
        """重寫上一回合的敘事；數值裁定（含擲骰）不變。"""
        self.wait_memory()
        if len(self.turns) < 2:
            raise InvalidAction("還沒有可以重寫的回合")
        last = self.turns.pop()
        before = copy.deepcopy(self.state)
        new = dict(last)
        try:
            # 舊敘事偵測到的新事物：沒互動過的跟著舊敘事一起拿掉。先拿掉再寫，新的敘事才不會提到它們
            gone = self._drop_turn_created(new)
            new.pop("rewrites", None)
            new.pop("backstage", None)   # 幕後場景照舊敘事寫的：重寫後的回合後整理再決定要不要寫
            new["narration"] = self._narrate(new, on_token, stop, on_event)
        except BaseException:
            self.state = before
            self.turns.append(last)
            raise
        self.turns.append(new)
        if gone:
            self._commit()   # new["state"] 和 last 共用；寫進最新快照
        self.redo_stack = []
        self.suggestions = []   # 舊建議是照舊敘事產生的
        self._relay_section(new)   # 手動拋接：重寫時網頁版 AI 附上的節摘要
        return new

    def _drop_turn_created(self, rec: dict) -> list[str]:
        """拿掉這一回合偵測到、還沒互動過的生成物（只改目前狀態，呼叫端負責寫進快照）。回傳拿掉的 id。"""
        gone = []
        for c in rec.pop("created", []):
            x = create.find(self.state, c["id"])
            if x and not x.get("touched"):
                create.remove(self.scen, self.state, c["id"])
                gone.append(c["id"])
        return gone

    def undo(self) -> dict | None:
        """撤回上一回合，狀態（含大事記）回到該回合開始前；涵蓋被撤回回合的摘要一併退回。"""
        self.wait_memory()
        self.suggestions = []
        if len(self.turns) < 2:
            return None
        removed = self.turns.pop()
        if removed.get("legacy"):   # 撤回結局：這個結局的傳承包一起刪除，下一章不會帶入沒發生的結局（重做時重寫）
            try:
                (self.legacy_dir / removed["legacy"]).unlink(missing_ok=True)
            except OSError:
                pass
        overrides = self.state.get("overrides")   # 玩家改的文字（人物卡、物品、地點、任務）屬於這一局的設定，不跟著撤回
        st = copy.deepcopy(self._snapshot())
        st["overrides"] = overrides
        self.state = st   # setter 會重新疊上 overrides 的文字
        redo = self.redo_stack
        self._commit()   # （會清空重做紀錄：先留著，再把這一步加回去）
        with self._mem_lock:
            self.redo_stack = redo + [{"turn": removed, "sections": list(self.sections), "digest": self.digest}]
            self.sections = mem.trim_sections_after_undo(self.sections, len(self.turns))
            self.digest = mem.digest_of(self.sections, self.digest.get("early"))
        return removed

    def redo(self) -> dict | None:
        """重做最近撤回的回合：回合紀錄、狀態與摘要都回到撤回前（結局回合重寫傳承包）。沒有可重做的回合時回傳 None。"""
        self.wait_memory()
        if not self.redo_stack:
            return None
        step = self.redo_stack.pop()
        rec = step["turn"]
        overrides = self.state.get("overrides")
        self.turns.append(rec)
        st = copy.deepcopy(rec["state"])
        st["overrides"] = overrides
        self.state = st
        rec["state"]["overrides"] = copy.deepcopy(overrides)
        with self._mem_lock:
            self.sections, self.digest = step["sections"], step["digest"]
        self.suggestions = []
        if rec.get("legacy"):
            rec.pop("legacy")
            self.save_legacy(rec)
        return rec

    # === 回合之間的修改（安排出場、送客、修改人物） ===

    def _snapshot(self) -> dict:
        """最新一筆狀態快照：存檔、撤回都從這裡還原（第 0 回合是 initial_state）。"""
        return self.turns[-1]["state"] if len(self.turns) > 1 else self.initial_state

    def _commit(self) -> None:
        """回合之間改了 self.state 後，同步寫進最新快照，存檔再讀檔、撤回別的回合都不會遺失。
        回合之間 self.state 與最新快照本來就相同，所以整份複製即可。"""
        self.redo_stack = []   # 回合之間改了東西：撤回的回合不能再重做
        snap = self._snapshot()
        snap.clear()
        snap.update(copy.deepcopy(self.state))

    def summon(self, npc: str, reason: str = "") -> list[dict]:
        """安排不在場的人物出場：下一回合開始時來到主角所在地（送出前可以取消）。回傳目前的佇列。"""
        rules.summon(self.scen, self.state, npc, reason)
        self._commit()
        return self.state["summons"]

    def cancel_summon(self, npc: str) -> list[dict]:
        rules.cancel_summon(self.state, npc)
        self._commit()
        return self.state["summons"]

    def set_order(self, npc: str, move: str, target: str) -> dict:
        """指揮同行者下一回合的招式與對象（戰鬥中，回合之間；送出前可以取消）。回傳目前的指揮。"""
        combat.set_order(self.scen, self.state, npc, move, target)
        self._commit()
        return self.state["orders"]

    def cancel_order(self, npc: str) -> dict:
        combat.cancel_order(self.state, npc)
        self._commit()
        return self.state.setdefault("orders", {})

    def send_off(self, npc: str, reason: str = "") -> list[dict]:
        """送走臨時出場的人物：下一回合開始時離開（送出前可以取消）。回傳目前的佇列。"""
        rules.send_off(self.state, npc, reason)
        self._commit()
        return self.state["send_offs"]

    def cancel_send_off(self, npc: str) -> list[dict]:
        rules.cancel_send_off(self.state, npc)
        self._commit()
        return self.state["send_offs"]

    def accept_quest(self, qid: str) -> list[str]:
        """接下可接的任務（offer）：下一回合開始時生效（送出前可以取消）。回傳目前要接下的任務。"""
        try:
            quests.accept(self.scen, self.state, qid)
        except ValueError as e:
            raise InvalidAction(str(e)) from e
        self._commit()
        return self.state["accepts"]

    def set_narration(self, values: dict) -> dict:
        """玩家在遊戲裡改說書設定（0.13.0）：preset（"" 是世界原本的風格）、view、backstage、person（0.13.1），只影響這一局，
        下一回合生效。值和世界／劇本的設定一樣時不存（之後世界改了也跟著改）。回傳合併後的設定。"""
        from game_scenario import PERSONS, PLAYER_NARRATION, VIEWS, styles
        if not isinstance(values, dict):
            raise InvalidAction("說書設定必須是物件")
        cur = dict(self.state.get("narration") or {})
        for k, v in values.items():
            if k not in PLAYER_NARRATION:
                raise InvalidAction(f"遊戲裡不能改說書設定的「{k}」")
            if (k == "preset" and v != "" and v not in styles()) or (k == "view" and v not in VIEWS) \
                    or (k == "person" and v not in PERSONS) \
                    or (k == "backstage" and not isinstance(v, bool)):
                raise InvalidAction(f"說書設定的「{k}」不能是 {v!r}")
            cur[k] = v
        base = narration_settings(self.scen)
        self.state["narration"] = {k: v for k, v in cur.items() if base.get(k) != v}
        self._commit()
        return narration_settings(self.scen, self.state)

    def cancel_accept_quest(self, qid: str) -> list[str]:
        quests.cancel_accept(self.state, qid)
        self._commit()
        return self.state.setdefault("accepts", [])

    # === AI 新增的事物（0.10.0 的生成器呼叫；見 game_create） ===

    def create_entity(self, kind: str, fields: dict) -> dict:
        """建立 AI 提的新事物（寫進目前狀態與最新快照；撤回這一回合時一起消失）。不合規定時丟出 InvalidAction。"""
        try:
            out = create.create_entity(self.scen, self.state, kind, fields)
        except create.CreateError as e:
            raise InvalidAction(str(e)) from e
        self._commit()
        return out

    def add_entity(self, kind: str, fields: dict, card: dict | None = None) -> dict:
        """玩家在遊戲中新增人物、物品、地點（0.15.0，見 create.add_by_player）。撤回回合不會拿掉它（新增的是目前狀態），
        但撤回到更早、或讀更早的存檔時就沒有了。"""
        try:
            out = create.add_by_player(self.scen, self.state, kind, fields, card)
        except create.CreateError as e:
            raise InvalidAction(str(e)) from e
        self._commit()
        return out

    def mark_known(self, cid: str) -> None:
        """玩家手動標記「知道這個人的名字了」（0.15.0）。"""
        if cid not in self.state["npcs"]:
            raise InvalidAction(f"沒有「{cid}」這個人物")
        known = self.state.setdefault("known", [])
        if cid not in known:
            known.append(cid)
            self._commit()

    QUEST_OPS = ("next", "done", "fail")

    def edit_entity(self, kind: str, eid: str, values: dict) -> dict:
        """玩家在遊戲中修改物品、地點、任務（0.15.0）。
        文字（name、desc）：存在這一局的 overrides（和人物卡一樣撤回時不還原），空字串＝恢復原本的。
        數量（物品的 count）：照修改數值的規則（撤回時一起還原）。
        結構只限 AI 或玩家新增的事物（撤回時一起還原）：地點的 exits（相連的地點 id 清單）、任務的 quest_op
        （next 進到下一個階段、done 完成、fail 失敗；只對進行中的任務）。回傳 {"name"}。"""
        if kind not in create.EDIT_KINDS:
            raise InvalidAction(f"不能修改「{kind}」")
        obj = create.edit_target(self.scen, kind, eid)
        if obj is None:
            raise InvalidAction(f"沒有「{eid}」")
        if not isinstance(values, dict):
            raise InvalidAction("修改的內容必須是物件")
        made = create.find(self.state, eid)
        if ("exits" in values or "quest_op" in values) and made is None:
            raise InvalidAction("世界原本就有的地點與任務只能改名稱與描述")
        text = {k: str(values[k]).strip() for k in create.TEXT_EDIT_KEYS if k in values}
        if text.get("name"):
            if text["name"] != obj.get("name") and text["name"] in create._all_names(self.scen):
                raise InvalidAction(f"已經有叫「{text['name']}」的人物、物品、地點或任務")
            if len(text["name"]) > create.NAME_MAX:
                raise InvalidAction(f"名稱最多 {create.NAME_MAX} 個字")
        if "count" in values:
            if kind != "item":
                raise InvalidAction("只有物品可以改數量")
            self.edit_stats({f"inv.{eid}": values["count"]})
        if "exits" in values:
            if kind != "location":
                raise InvalidAction("只有地點可以改出口")
            self._edit_exits(made, values["exits"])
        if "quest_op" in values:
            if kind != "quest" or values["quest_op"] not in self.QUEST_OPS:
                raise InvalidAction("任務只能進到下一個階段（next）、完成（done）或失敗（fail）")
            self._edit_quest(eid, values["quest_op"])
        if text:
            ov = self.state.setdefault("overrides", {"cards": {}}).setdefault(kind + "s", {})
            cur = {**ov.get(eid, {}), **text}
            cur = {k: v for k, v in cur.items() if v}
            if cur:
                ov[eid] = cur
            else:
                ov.pop(eid, None)
        create.sync(self.scen, self.state)
        self._commit()
        return {"name": create.edit_target(self.scen, kind, eid).get("name", eid)}

    def _edit_exits(self, made: dict, exits) -> None:
        """AI 或玩家新增的地點：相連的地點改成 exits（出口一律雙向；耗時沿用原本的）。至少要連著一個地點。"""
        if not (isinstance(exits, list) and all(isinstance(x, str) for x in exits)):
            raise InvalidAction("出口必須是地點 id 的清單")
        lid = made["id"]
        exits = list(dict.fromkeys(x for x in exits if x != lid))
        bad = [x for x in exits if x not in self.scen.locations]
        if bad:
            raise InvalidAction(f"沒有地點「{'、'.join(bad)}」")
        if not exits:
            raise InvalidAction("地點至少要連著一個地方，不然到不了")
        link = made.get("link") or {}
        cost = {k: link[k] for k in ("time", "ticks") if k in link} or create._usual_exit_cost(self.scen, exits[0])
        made["def"]["exits"] = [{"to": x, **cost} for x in exits]
        if link.get("from") not in exits:
            made["link"] = {}

    def _edit_quest(self, qid: str, op: str) -> None:
        q = quests.by_id(self.scen)[qid]
        st = self.state.get("quests", {}).get(qid)
        if not st or st["status"] != "active":
            raise InvalidAction("只有進行中的任務可以改進度")
        if op == "next":
            st["stage"] += 1
            if st["stage"] >= len(q["stages"]):
                op = "done"
        if op == "done":
            st["status"], st["stage"] = "done", len(q["stages"])
        elif op == "fail":
            st["status"] = "failed"

    def review_created(self, review: dict) -> list[dict]:
        """節檢查：套用 AI 對生成物的建議（程式做最後決定，見 create.apply_review）。"""
        out = create.apply_review(self.scen, self.state, review)
        self._commit()
        return out

    def remove_created(self, eid: str) -> list[str]:
        """玩家移除一項 AI 新增事物（依賴它的 AI 任務一起移除），回傳移除了的名稱。"""
        try:
            names = create.remove(self.scen, self.state, eid)
        except create.CreateError as e:
            raise InvalidAction(str(e)) from e
        self._commit()
        return names

    def export_card(self, folder: Path, name: str = "", cid: str = "") -> Path:
        """目前主角（或人物 cid，0.15.0）存成人物卡（data/cards）。"""
        try:
            return cards.export_card(self.scen, self.state, folder, name, cid)
        except ValueError as e:
            raise InvalidAction(str(e)) from e

    def save_as_world(self, data_dir: Path, name: str) -> str:
        """原世界＋保留下來的生成物另存成新世界，回傳新世界 ID（原世界不動）。"""
        try:
            return create.save_as_world(data_dir, self.scen, self.state, name)
        except create.CreateError as e:
            raise InvalidAction(str(e)) from e

    def abandon_quest(self, qid: str) -> list[str]:
        """放棄進行中的任務：下一回合開始時生效，等同失敗（送出前可以取消）。回傳目前要放棄的任務。"""
        try:
            quests.abandon(self.scen, self.state, qid)
        except ValueError as e:
            raise InvalidAction(str(e)) from e
        self._commit()
        return self.state["abandons"]

    def cancel_abandon_quest(self, qid: str) -> list[str]:
        quests.cancel_abandon(self.state, qid)
        self._commit()
        return self.state.setdefault("abandons", [])

    def edit_card(self, cid: str, values: dict) -> None:
        """玩家修改人物的簡介、描述（名字不能改）：存在這一局的 overrides，不改 data/worlds 的人物卡，撤回時不還原。"""
        if cid not in self.scen.characters:
            raise InvalidAction(f"沒有「{cid}」這個人物")
        ov = self.state.setdefault("overrides", {"cards": {}}).setdefault("cards", {}).setdefault(cid, {})
        if "brief" in values:
            ov["brief"] = str(values["brief"]).strip()
        if "desc" in values:
            keys = {f["id"] for f in self.scen.desc_defs}
            ov["desc"] = {**ov.get("desc", {}), **{k: str(v) for k, v in dict(values["desc"]).items() if k in keys}}
        self._commit()

    EDITABLE_GROUPS = ("attrs", "skills", "status", "relation", "tags", "inv", "factions")

    def edit_stats(self, changes: dict) -> list[dict]:
        """玩家直接修改數值。changes 的鍵是效果路徑（player.<能力值>、npcs.<id>.skills.<技能>、
        npcs.<id>.status.<狀態>、rel.<甲>.<乙>.<關係值>、rel.<甲>.<乙>.tags、inv.<物品>、player.factions、
        npcs.<id>.factions），值是新的數值（標籤型狀態是選項、關係標籤與陣營是字串陣列，陣營寫 id）。沿用效果的範圍限制；全部檢查通過才套用。
        改的是目前狀態（同步進最新快照），撤回那一回合時一併還原。回傳實際的變化。"""
        if not isinstance(changes, dict) or not changes:
            raise InvalidAction("沒有要修改的數值")
        effects = {}
        for path, value in changes.items():
            tgt = effect_target(self.scen, str(path))
            if tgt is None or tgt[0] not in self.EDITABLE_GROUPS or str(path).startswith("npc."):
                raise InvalidAction(f"不能修改「{path}」")
            group, key = tgt
            if group in ("tags", "factions"):
                if not isinstance(value, list):
                    raise InvalidAction(f"「{path}」必須是{'標籤' if group == 'tags' else '陣營'}清單")
                effects[path] = [str(x).strip() for x in value if str(x).strip()]
            elif group == "status" and is_tag(self.scen.stat_def(group, key)):
                effects[path] = str(value)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                effects[path] = f"={int(value)}"
            else:
                raise InvalidAction(f"「{path}」必須是數字")
        trial = copy.deepcopy(self.state)
        deltas: list[dict] = []
        try:
            rules.apply_effects(self.scen, trial, build_ctx(self.scen, trial), effects,
                                random.Random(0), deltas, "修改數值")
        except rules.RuleError as e:
            raise InvalidAction(str(e)) from e
        self.state = trial
        self._commit()
        return deltas

    # === 章節傳承 ===

    def save_legacy(self, record: dict | None = None) -> Path | None:
        """結局回合後把傳承包存到 data/legacy，下一章開新局時可以選。寫檔失敗不影響遊戲（記在 record）。"""
        try:
            pkg = game_export.legacy_package(self.scen, self.state, self.summary)
            path = game_export.write_legacy(pkg, self.legacy_dir)
        except OSError as e:
            if record is not None:
                record["legacy_error"] = str(e)
            return None
        if record is not None:
            record["legacy"] = path.name
        return path

    # === 匯出故事 ===

    def export(self, fmt: str = "md", with_input: bool = True, with_rolls: bool = False,
               folder: Path | None = None) -> Path:
        """把故事寫成 txt／md，放在 data/exports（沙盒原則：不用瀏覽器下載）。"""
        with self._mem_lock:
            sections = list(self.sections)
        text = game_export.render(self.scen, self.state, self.turns, fmt, with_input, with_rolls, sections)
        folder = folder or appinfo.EXPORTS
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{game_export.safe_name(self.scen.name)}_{time.strftime('%Y%m%d-%H%M%S')}.{fmt}"
        path.write_text(text, encoding="utf-8")
        return path

    # === 長期記憶 ===

    @property
    def summary(self) -> str:
        return self.digest["text"]

    # === 回合後整理（劇情建議＋AI 新增事物的偵測） ===

    BACKSTAGE_EVERY = 3   # 全知視角每幾回合寫一段幕後場景

    def after_turn(self, suggest: bool = True, count: int = 3) -> dict:
        """說書人寫完後一次 JSON 呼叫：劇情建議（suggest 為 False 時不產生）＋本回合新出現的具名人物、物品、地點、
        委託（建檔，記在最後一回合的 created）＋小說系統的回報；全知視角每 3 回合再多一次呼叫寫幕後場景。
        不能做 JSON 呼叫的來源只列可用行動。
        回傳 {"suggestions", "created", "notes", "backstage"?}；模型呼叫失敗時丟 LLMError（回合本身已經成立）。"""
        out = self._aftermath(suggest, count)
        try:
            bs = self.backstage()
        except LLMError as e:
            out["notes"].append(f"幕後場景沒有寫成：{e}")
            bs = None
        if bs:
            out["backstage"] = bs
        return out

    def backstage(self) -> dict | None:
        """全知視角（narration.view = omniscient、backstage 開著）每 3 回合寫一段主角不在場的幕後場景，
        存在最後一回合的 backstage（顯示在正文下方，不寫進正文：節摘要、意圖解析、新事物偵測都只讀正文）。
        對象優先是有動機、不在場的人物。"""
        ns = narration_settings(self.scen, self.state)
        st = self.state
        if not (self.novel and nar.can_json(self.llm) and ns["view"] == "omniscient" and ns["backstage"]) \
                or st.get("ending") or len(self.turns) < 2 or st["turn"] % self.BACKSTAGE_EVERY \
                or self.turns[-1].get("backstage"):
            return None
        here = set(present_npcs(st))
        cands = [c for c, n in st["npcs"].items() if c not in here and n.get("alive", True)
                 and n.get("location") in self.scen.locations and not self.scen.characters[c].get("minor")]
        if not cands:
            return None
        motivated = [c for c in cands if agenda_of(self.scen, st, c)]
        cid = director.rng_for(st, st["turn"]).choice(motivated or cands)
        sampling = {**self.cfg["sampling"]["narrate"], "max_tokens": 320}
        from game_prompts import build_backstage_request
        text = self.llm.complete(build_backstage_request(self.scen, st, cid, self.turns[-1]["narration"]), sampling)
        text = prose.fix_quotes(clean_narration((text or "").strip()))
        if not text:
            return None
        bs = {"npc": cid, "name": st["npcs"][cid]["name"], "text": text}
        self.turns[-1]["backstage"] = bs
        return bs

    def _aftermath(self, suggest: bool, count: int) -> dict:
        out = {"suggestions": [], "created": [], "notes": [], "changes": []}
        self.suggestions = []
        if self.state.get("ending") or len(self.turns) < 2:
            return out
        if not nar.can_json(self.llm):
            out["suggestions"] = self.suggest(count) if suggest else []
            return out
        self.wait_memory()
        hints = sug.pick_hints(self.scen, self.state) if suggest else []
        need = self._agenda_needed() if self.novel else None
        strangers = [c for c in present_npcs(self.state) if not relations.is_known(self.scen, self.state, c)]
        req = gen.build_aftermath_request(self.scen, self.state, self.turns[-1]["narration"], hints, suggest, count,
                                          novel=need, transfers=self._want_transfers(), adjust=adjust.enabled(self.scen),
                                          strangers=strangers)
        if req is None:
            return out
        msgs, schema, options, menu = req
        sampling = self.cfg["sampling"].get("suggest", {"temperature": 0.8, "max_tokens": 400})
        sampling = {**sampling, "max_tokens": max(int(sampling.get("max_tokens", 400)), 700) if menu["kinds"] else sampling.get("max_tokens", 400)}
        raw = self.llm.complete_json(msgs, schema, sampling)
        opts, new, notes, report = gen.parse_aftermath(raw, schema, menu)
        if suggest:
            self.suggestions = [{**s, "action": self._real_action(s["action"])}
                                for s in sug.normalize_suggestions({"options": opts}, options, self.state,
                                                                   other_action_id(self.scen))]
        for kind, fields in new:
            try:
                out["created"].append(self.create_entity(kind, fields))
            except InvalidAction as e:
                notes.append(f"{create.KIND_LABEL[kind]}「{fields.get('name', '')}」沒有建立：{e}")
        if out["created"]:
            self.turns[-1]["created"] = out["created"]
        if need is not None:
            notes += self._apply_novel(report, any(c["kind"] == "character" for c in out["created"]))
        self._apply_names(report, strangers)
        self._apply_changes(report)
        out["changes"] = list(self.turns[-1].get("changes", []))
        notes += self._plan_day()
        out["suggestions"], out["notes"] = self.suggestions, notes
        self.last_suggest_info = {"hints": hints, "seconds": round(self.llm.last_stats.get("seconds", 0), 2),
                                  "created": [c["name"] for c in out["created"]], "notes": notes}
        return out

    def _plan_day(self) -> list[str]:
        """AI 排行程（0.14.1）：還沒排到下一個時段那一天的人物，一次 JSON 呼叫排好（一天一次）。
        寫進目前狀態與最新快照、記在最後一回合的 plans；失敗只寫在 notes，不影響這一回合。"""
        cids = plans.due(self.scen, self.state)
        req = plans.build_request(self.scen, self.state, cids) if cids else None
        if req is None:
            return []
        msgs, schema, todo = req
        try:
            raw = self.llm.complete_json(msgs, schema, {**self.cfg["sampling"].get("suggest", {}), "temperature": 0.7,
                                                        "max_tokens": 200 + 120 * len(todo)})
        except LLMError as e:   # 回合已經成立：這一天照 default，下一回合再試
            return [f"AI 行程沒有排成：{e}"]
        got, notes = plans.parse(self.scen, self.state, raw, todo)
        plans.apply(self.state, got)
        self.turns[-1]["plans"] = {c: p["slots"] for c, p in got.items() if p["slots"]}
        self._commit()
        names = [self.state["npcs"][c]["name"] for c, p in got.items() if p["slots"]]
        return ([f"AI 排好了{'、'.join(names)}的行程"] if names else []) + notes

    def _apply_names(self, report: dict, strangers: list[str]) -> None:
        """回合後整理的認識與稱呼（0.15.0）：得知名字的人加進 known；AI 取的稱呼檢查後存進 epithets
        （不能含真名的兩個字以上）。記在最後一回合的 names，畫面顯示「得知了〇〇的名字」。"""
        st, rec = self.state, self.turns[-1]
        learned = [c for c in dict.fromkeys(report.get("names_learned") or []) if c in strangers]
        for c in learned:
            st.setdefault("known", []).append(c)
        given = {}
        for x in report.get("epithets") or []:
            cid, text = x.get("id"), relations.clean_alias(x.get("text"))
            real = st["npcs"].get(cid, {}).get("name", "")
            if cid in strangers and cid not in learned and text and not any(real[i:i + 2] in text for i in range(len(real) - 1)) \
                    and real not in text:
                given[cid] = text
        st.setdefault("epithets", {}).update(given)
        if not learned and not given:
            return
        rec["names"] = {"learned": learned, "epithets": given}
        rec["changes"] = rec.get("changes", []) + [f"得知了{st['npcs'][c]['name']}的名字" for c in learned]
        self._commit()

    def _want_transfers(self) -> bool:
        """這一回合要不要請 AI 回報東西換手：世界開著，而且規則沒有動過物品（買賣類的自訂行動、贈送、撿起、搜刮
        已經由程式結算，再請 AI 回報會重複）。"""
        r = self.turns[-1].get("result") or {}
        return transfer.enabled(self.scen) and not any(d.get("owner") in ("inv", "npc_inv") for d in r.get("deltas", []))

    def _apply_changes(self, report: dict) -> list[str]:
        """回合後整理提議的狀態變化（0.14.0）：物品轉移、敘事數值。記在最後一回合的 changes（畫面顯示）與 rejected
        （沒通過檢查的，下一回合當作更正告訴說書人）；寫進目前狀態與最新快照，撤回這一回合時一起還原。
        數值跨越分級時照一般規則寫進大事記。"""
        done, rejected = transfer.apply(self.scen, self.state, report.get("transfers"))
        adj_done, adj_rejected, deltas = adjust.apply(self.scen, self.state, report.get("adjust"))
        if not done and not rejected and not adj_done and not adj_rejected:
            return []
        rec = self.turns[-1]
        rec["changes"] = rec.get("changes", []) + [d["text"] for d in done] + [d["text"] for d in adj_done
                                                                               if not d.get("hidden")]
        rec["rejected"] = rec.get("rejected", []) + rejected + adj_rejected
        if adj_done:
            rec["adjust"] = rec.get("adjust", []) + adj_done
            for d in rules._merge_deltas(deltas):
                hidden = (self.scen.stat_def(d["owner"], d["stat"]) or {}).get("hidden")
                for text, keep in rules._tier_facts(self.scen, [d]):
                    if not hidden:
                        rec["changes"].append(text)
                    if keep:
                        rules.chronicle(self.scen, self.state, text)
        self._commit()
        return rec["changes"]

    def _agenda_needed(self) -> list[str]:
        """需要 AI 補動機的人物：人物卡沒寫、還沒補過，而且連續 2 回合以上在場（每回合最多 2 位）。"""
        prev = self.turns[-2].get("state") if len(self.turns) > 2 else None
        if not prev:
            return []
        before = set(present_npcs(prev))
        return [c for c in present_npcs(self.state)
                if c in before and self.state["npcs"][c].get("alive", True) and not agenda_of(self.scen, self.state, c)][:2]

    def _apply_novel(self, report: dict, new_chars: bool = False) -> list[str]:
        """套用小說系統的回報（回合後整理或手動拋接的【伏筆】）：伏筆、幕次、動機。寫進目前狀態與最新快照。"""
        rec, st, turn = self.turns[-1], self.state, self.state["turn"]
        moved, notes = hooks.apply(st, turn, report.get("new_hook"), report.get("hook_progress") or [])
        advanced = bool(report.get("act_complete")) and skeleton.needs_report(st) and skeleton.advance(st, turn)
        for cid, ag in (report.get("agendas") or {}).items():
            if cid in st["npcs"] and not agenda_of(self.scen, st, cid):
                st.setdefault("agendas", {})[cid] = ag
                notes.append(f"補上{st['npcs'][cid]['name']}的動機")
        if advanced:
            notes.append(f"進入第 {st['act']} 幕")
            rec["act_advanced"] = True
        if moved or advanced or new_chars:
            st.setdefault("director", {})["quiet"] = 0
        rec["hooks_moved"] = moved
        rec["novel_notes"] = notes
        self._commit()
        return notes

    def _relay_novel(self, record: dict) -> None:
        """手動拋接：網頁版 AI 附了【伏筆】區塊時套用（沒有回合後整理，動機與幕次不由它回報）。"""
        text = record.pop("_relay_hooks", None)
        if text and self.novel:
            new, progress = hooks.parse_relay(text)
            self._apply_novel({"new_hook": new, "hook_progress": progress})
        text = record.pop("_relay_items", None)
        if text:
            self._apply_changes({"transfers": transfer.parse_relay(self.scen, self.state, text)})
        text = record.pop("_relay_stats", None)
        if text:
            self._apply_changes({"adjust": adjust.parse_relay(self.scen, self.state, text)})

    # === 劇情建議 ===

    def suggest(self, count: int = 3) -> list[dict]:
        """產生下一步建議選項 [{text, action, target}]，同時存在 self.suggestions。
        不能做 JSON 呼叫的來源（無 AI、手動拋接）改列出目前可用的行動。"""
        if self.state.get("ending"):
            self.suggestions = []
            return []
        if not nar.can_json(self.llm):
            self.suggestions = sug.action_suggestions(self.scen, self.state)
            self.last_suggest_info = {"hints": [], "seconds": 0, "kind": "actions"}
            return self.suggestions
        self.wait_memory()
        hints = sug.pick_hints(self.scen, self.state)
        msgs, schema, options = sug.build_suggest_request(
            self.scen, self.state, self.turns[-1]["narration"], hints, count)
        sampling = self.cfg["sampling"].get("suggest", {"temperature": 0.8, "max_tokens": 400})
        raw = self.llm.complete_json(msgs, schema, sampling)
        self.suggestions = [{**s, "action": self._real_action(s["action"])}
                            for s in sug.normalize_suggestions(raw, options, self.state, other_action_id(self.scen))]
        self.last_suggest_info = {"hints": hints, "seconds": round(self.llm.last_stats.get("seconds", 0), 2)}
        return self.suggestions

    def start_memory(self) -> None:
        self._maybe_summarize()

    def _chunk_created(self, chunk: list[dict]) -> list[dict]:
        """這幾回合新增、還沒檢查過、還存在的生成物。"""
        ids = [c["id"] for t in chunk for c in t.get("created", [])]
        return [x for i in ids if (x := create.find(self.state, i)) and not x.get("reviewed")]

    def _maybe_summarize(self) -> None:
        """視窗累積到門檻時，在背景執行緒把最舊的幾回合壓縮成一節（摘要、伏筆、生成物判定、錯誤清單）；
        合併摘要太長時再把最舊的幾節濃縮成「較早的經過」。玩家閱讀與輸入時同步進行。"""
        if not nar.can_json(self.llm):
            return
        mc = self.mem_cfg
        rng = mem.pending_chunk(len(self.turns), self.sections, mc, early=self._early_chunk)
        if not rng:
            return
        self._early_chunk = False
        start, end = rng
        chunk = copy.deepcopy(self.turns[start:end])
        created = copy.deepcopy(self._chunk_created(chunk))
        mode = mc.get("review", "ai")
        msgs, schema = mem.build_section_request(self.scen, self.state, chunk, self.summary, created,
                                                 mem.section_chars(mc), with_review=mode != "touched")
        sampling = self.cfg["sampling"].get("summary", {"temperature": 0.3, "max_tokens": 1500})
        llm = self.llm

        def work():
            t0 = time.monotonic()
            try:
                raw = llm.complete_json(msgs, schema, sampling)
                text, review = mem.parse_section(raw, created, mode)
                if not text:
                    raise LLMError("摘要為空")
                with self._mem_lock:
                    if mem.window_start(self.sections) != start or len(self.turns) < end:   # 期間撤回了
                        return
                    sec = mem.make_section(self.scen, self.sections, start, end, chunk[-1], text, review)
                    self.sections = [*self.sections, sec]
                    self.digest = mem.digest_of(self.sections, self.digest.get("early"))
                    upto = mem.condense_range(self.digest, self.sections, mc["summary_max_chars"])
                    early, sections = self.digest.get("early"), list(self.sections)
                self.memory_log.append(f"第 {start}～{end - 1} 回合壓縮成第 {len(sections)} 節"
                                       f"（{len(text)} 字，{time.monotonic() - t0:.1f}s）")
                if upto:
                    etext = llm.complete(mem.build_condense_request(early, sections, upto, mc["summary_max_chars"]),
                                         sampling)
                    if etext:
                        with self._mem_lock:
                            if len(self.sections) >= upto:
                                self.digest = mem.digest_of(self.sections, {"upto": upto, "text": etext})
                        self.memory_log.append(f"前 {upto} 節濃縮成較早的經過（{len(etext)} 字）")
                self.memory_error = ""
            except Exception as e:  # 失敗時不前進，下回合自動重試
                self.memory_log.append(f"摘要失敗（下回合重試）：{e}")
                self.memory_error = str(e) or type(e).__name__

        self._mem_thread = threading.Thread(target=work, daemon=True)
        self._mem_thread.start()

    def _relay_section(self, record: dict) -> None:
        """手動拋接：網頁版 AI 在回應裡附了節摘要時直接做成一節（只看互動紀錄檢查生成物）。"""
        got = record.pop("_relay_section", None)
        if not got:
            return
        start, end = got["range"]
        if mem.window_start(self.sections) != start or len(self.turns) < end:
            return
        chunk = self.turns[start:end]
        created = self._chunk_created(chunk)
        _, review = mem.parse_section({}, created, "touched")
        with self._mem_lock:
            self.sections = [*self.sections, mem.make_section(self.scen, self.sections, start, end, chunk[-1],
                                                              got["text"], review)]
            self.digest = mem.digest_of(self.sections, self.digest.get("early"))
        self.memory_log.append(f"第 {start}～{end - 1} 回合壓縮成第 {len(self.sections)} 節（手動拋接）")

    def _apply_reviews(self) -> list[tuple[dict, list[dict]]]:
        """把還沒套用的節檢查（AI 判定、程式決定）套到目前狀態，回傳 [(review, 實際的處理)]。
        只改狀態；回合成立後才由 _mark_reviews 寫回節的 review（回合取消時狀態還原，節也維持還沒套用）。"""
        with self._mem_lock:
            pending = [s["review"] for s in self.sections if s.get("review") and not s["review"].get("applied")]
        out = []
        for rv in pending:
            ids = set(rv.get("verdicts", {}))
            out.append((rv, create.apply_review(self.scen, self.state, rv.get("verdicts", {}), only=ids) if ids else []))
        return out

    def _mark_reviews(self, reviewed: list[tuple[dict, list[dict]]], turn_index: int) -> None:
        with self._mem_lock:
            for rv, done in reviewed:
                rv.update(created=done, applied=True, applied_at=turn_index)

    def wait_memory(self) -> None:
        t = self._mem_thread
        while t is not None and t.is_alive():
            t.join(0.2)  # 分段等待，讓 Ctrl+C 仍可中斷
        self._mem_thread = None
        if self._planned:
            self._apply_plan()

    def memory_status(self) -> dict:
        start = mem.window_start(self.sections)
        return {
            "window": (start, len(self.turns) - 1),
            "summary": self.summary,
            "summary_count": len(self.sections),
            "sections": [{"from": s["from"], "to": s["to"], "title": s["title"], "text": s.get("text", ""),
                          "review": s.get("review")} for s in self.sections],
            "hooks": hooks.for_player(self.state),
            "busy": self._mem_thread is not None and self._mem_thread.is_alive(),
            "chronicle": self.state.get("chronicle", []),
            "log": self.memory_log[-5:],
            "error": self.memory_error,
        }

    # 遊戲設定直接讀環境設定（config.json）：設定視窗寫入後立即作用在目前的遊戲，存檔不另外記
    @property
    def mem_cfg(self) -> dict:
        return {**mem.DEFAULT_MEMORY_CFG, **self.cfg.get("game", {}).get("memory", {})}

    def debug_state(self, rec: dict | None = None) -> dict:
        """開發者主控台 --json 用的狀態摘要（目前狀態，加上 rec 這一回合的意圖與裁定）。"""
        st, scen = self.state, self.scen
        out = {"turn": st["turn"], "time": time_text(scen, st), "location": st["location"],
               "present": present_npcs(st), "party": list(st.get("party", [])),
               "mode": (st.get("mode") or {}).get("id"), "ending": (st.get("ending") or {}).get("name"),
               "quests": {q: v["status"] for q, v in st.get("quests", {}).items() if v.get("status") != "pending"},
               "act": st.get("act", 1), "acts": len(skeleton.acts(st)),
               "hooks": [{k: h[k] for k in ("id", "text", "stage", "created", "progress", "archived", "act", "seen") if k in h}
                         for h in st.get("hooks", [])],
               "director": {k: v for k, v in (st.get("director") or {}).items() if k != "seed"},
               "agendas": dict(st.get("agendas", {})), "met": list(st.get("met", [])),
               "plans": {c: dict(p) for c, p in st.get("plans", {}).items()},
               "strangers": {c: relations.display_name(scen, st, c) for c in st["npcs"]
                             if not relations.is_known(scen, st, c)}}
        if rec:
            r = rec["result"]
            out.update(input=rec["input"], intent=rec["intent"], action=r["action_name"], target=r["target_name"],
                       outcome=(r.get("check") or {}).get("outcome"), facts=r["facts"],
                       deltas=[{"who": d["who"], "label": d["label"], "before": d["before"], "after": d["after"]}
                               for d in r["deltas"]],
                       chars=len(rec.get("narration") or ""), created=[c["name"] for c in rec.get("created", [])],
                       director=rec.get("director"), novel_notes=rec.get("novel_notes", []),
                       act_advanced=bool(rec.get("act_advanced")))
        return out

    # === 存讀檔 ===

    def to_dict(self) -> dict:
        with self._mem_lock:
            sections, digest = list(self.sections), dict(self.digest)
        s = self.state
        return {"version": saves.SAVE_VERSION, "app_version": appinfo.VERSION, "scenario": self.scen.id,
                "game_id": self.game_id, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "world_fingerprint": self.scen.fingerprint,   # 讀檔時判斷世界在上次存檔後有沒有改過
                # 存檔清單顯示用（不必還原整份狀態）
                "summary": {"player": s["player"]["name"], "turns": len(self.turns) - 1,
                            "ending": (s.get("ending") or {}).get("name")},
                "initial_state": self.initial_state, "turns": self.turns,
                "sections": sections, "digest": digest}

    def autosave(self, path: Path) -> bool:
        """寫自動存檔。還沒玩過任何回合的新局不覆蓋別局的自動存檔（開新局後沒送出就關掉，上一局還在）；
        已經是這一局的自動存檔時一律更新（撤回到開場、開場時安排出場或改人物卡都會存）。回傳有沒有寫入。"""
        if len(self.turns) > 1 or saves.file_game_id(path) == self.game_id:
            self.save(path)
            return True
        return False

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(saves.pack(self.to_dict()), ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
        appinfo.replace_file(tmp, path)
        return path

    @classmethod
    def load(cls, path: Path, data_dir: Path, llm: LLMClient | None, cfg: dict) -> "Game":
        data = json.loads(path.read_text(encoding="utf-8"))
        saves.check_version(data)
        saves.unpack(data)
        scen = load_scenario(data_dir, saves.scenario_id(data), strict=False)
        upgraded = saves.upgrade(scen, data, path)
        # 世界改過時把每一份快照對齊目前的世界（撤回時也不會讀到不存在的人物或地點）；
        # 年齡由曆法計算，每次讀檔都依目前劇本重算（劇本修改了開場年齡時也會跟著更新）
        notes: list[str] = []
        for st in saves.snapshots(data):
            create.sync(scen, st)   # 先疊上這份快照的 AI 新增事物，對齊時才不會被當成「已從世界移除」
            notes = saves.reconcile(scen, st)   # 只留最後一份（目前進度）的說明
            update_ages(scen, st)
        if saves.world_changed(scen, data):   # 結構對齊之外，內容（行程、數值、事件條件…）也可能改了
            notes.append(saves.WORLD_CHANGED_NOTE)
        g = cls(scen, llm, cfg, state=data["initial_state"])
        g.turns = data["turns"]
        g.sections = data.get("sections", [])
        g.digest = {"early": None, **(data.get("digest") or mem.digest_of(g.sections))}
        g.state = copy.deepcopy(g.turns[-1].get("state", g.initial_state))
        g.upgraded_from = upgraded[0] if upgraded else None
        g.load_notes = ([CHANGED_PREFIX + "；".join(notes)] if notes else []) + list(scen.disabled)
        g.game_id = data.get("game_id") or g.game_id
        g._calibrate_from_turns()
        return g

