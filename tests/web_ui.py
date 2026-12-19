"""瀏覽器實測（離線模式，不需要模型）：用無頭 Chrome／Edge 實際點擊主選單、環境設定的模型管理、遊戲、工坊
（同一個頁面的三個畫面，用 LB.show 切換），
檢查畫面元素與頁面上沒有 JS 錯誤，截圖存到 _logs\\tests\\ui_shots\\。

    bin\\python\\python.exe -I -B tests\\web_ui.py

用暫存的 bin、設定檔、自訂模型清單；遊戲的自動存檔會寫到 data\\saves。
"""
import json
import os
import shutil
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 用 -I 執行時也找得到 _paths
import _paths  # noqa: E402
import sys_appinfo as appinfo  # noqa: E402
from _cdp import Browser, CDPError  # noqa: E402
from _server import AppServer  # noqa: E402

SHOTS = _paths.OUT / "ui_shots"


def find_browser():
    import app   # src/app.py 的瀏覽器搜尋（Edge、Chrome、Brave）
    return app.find_app_browser()


class WebUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        exe = find_browser()
        if not exe:
            raise unittest.SkipTest("找不到 Chromium 系瀏覽器")
        cls.tmp = _paths.temp_dir(None, "lbui_")
        cls.bin = cls.tmp / "bin"
        (cls.bin / "models").mkdir(parents=True)
        cls.cfg = cls.tmp / "config.json"
        cfg = appinfo.default_config()
        cfg["game"]["scenario"] = _paths.SID
        appinfo.write_json(cls.cfg, cfg)
        cls.user = cls.tmp / "models_user.json"
        cls.model = cls.tmp / "elsewhere" / "外部模型.gguf"
        cls.model.parent.mkdir()
        cls.model.write_bytes(b"GGUF" * 100)
        shutil.rmtree(SHOTS, ignore_errors=True)
        SHOTS.mkdir(parents=True)
        env = {"LOREBOX_BIN": str(cls.bin), "LOREBOX_USER_MODELS": str(cls.user),
               "LOREBOX_HW": json.dumps({"gpus": [{"name": "Test GPU", "vram_gb": 4.0, "vendor": "nvidia",
                                                    "driver": "560.0"}], "ram_gb": 16, "cpu": "Test", "threads": 8})}
        cls.srv = AppServer("--offline", "--port", "8792", "--config", str(cls.cfg), env=env,
                            log=_paths.OUT / "web_ui_server.log")
        try:   # 瀏覽器沒啟動成功時也要停掉伺服器（否則留在背景佔住連接埠，下次測試連到舊的伺服器）
            cls.browser = Browser(exe, _paths.TEMP / "lbui_browser")
            cls.launcher = cls.browser.page()
            cls.launcher.goto(cls.srv.url, "document.readyState === 'complete' && !document.querySelector('#scr-menu').hidden")
        except Exception:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        for name in ("launcher",):
            p = getattr(cls, name, None)
            if p:
                p.close()
        if getattr(cls, "browser", None):
            cls.browser.close()
        if getattr(cls, "srv", None):
            cls.srv.stop()
        if getattr(cls, "tmp", None):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def no_errors(self, page):
        errs, page.errors = page.errors, []
        self.assertEqual(errs, [], "頁面上有 JS 錯誤")

    def rows(self):
        return self.launcher.js("[...document.querySelectorAll('#model-list .model')].map(r => r.dataset.file)")

    def go(self, screen):
        p = self.launcher
        p.js("LB.confirm = async () => true")
        p.js(f"LB.show('{screen}')")
        p.wait(f"!document.querySelector('#scr-{screen}').hidden")
        return p

    def nav(self, p, screen, item):
        """遊戲或工坊編輯畫面：按左上角的「☰」展開主選單，再按其中一項（item 是選擇器）。"""
        p.click(f"#scr-{screen} .nav-btn")
        p.wait("document.querySelector('#mainnav').classList.contains('open')", 5)
        p.click(f"#mainnav {item}")

    def ws_home(self):
        """工坊首頁（世界清單）；正在編輯某個世界時從「☰」的「自訂工坊」回去。"""
        # 直接到首頁（和「☰」的「自訂工坊」相同）：上一個測試的世界在清理時刪掉了，若照原本的編輯畫面進入，
        # 開啟失敗後才會退回首頁、重新把主選單固定在左邊，和點「☰」互相競爭
        p = self.go("workshop")
        for attempt in range(3):   # 開啟失敗退回首頁的處理偶爾晚一步把畫面換掉：沒看到首頁就再切一次
            p.js("LB.show('workshop', {home: true})")
            try:
                p.wait("!document.querySelector('#scr-workshop #home').hidden", 5)
                break
            except CDPError:
                if attempt == 2:
                    raise
        p.wait("document.querySelectorAll('#scr-workshop #home-worlds .wcard').length > 0", 10)
        return p

    def home_btn(self, p, wid, sel):
        """首頁：按某個世界卡片上的按鈕。"""
        p.click(f'#scr-workshop .wcard[data-id="{wid}"] .wbtns {sel}')

    def ws_edit(self, wid):
        p = self.ws_home()
        self.home_btn(p, wid, "button.primary")
        p.wait("document.body.dataset.nav === 'overlay'", 10)
        p.wait(f"!document.querySelector('#scr-workshop #frame').hidden && document.querySelector('#scr-workshop #world-title').textContent", 10)
        return p

    def test_1_home(self):
        p = self.go("menu")
        self.assertIn("V", p.js("document.title"))
        # 按鈕符號用 data-ico＋::before 顯示，文字不變（0.11.2）
        self.assertEqual(p.js("document.querySelector('#btn-env').dataset.ico"), "⚙")
        self.assertEqual(p.js("document.querySelector('#btn-env').textContent"), "環境設定")
        self.assertEqual(p.js("getComputedStyle(document.querySelector('#btn-env'), '::before').content"), '"⚙"')
        # 說明收進 ⓘ：點一下固定顯示，再點一次關閉；點旁邊也會關閉（觸控螢幕用）
        i = "[data-name=home] h2 .info"
        tip = "document.querySelector('.lb-tip')"
        p.click(i)
        p.wait(f"{tip} && !{tip}.hidden && {tip}.textContent.includes('背景載入')", 5)
        p.js("document.querySelector('[data-name=home] h2 .info').dispatchEvent(new MouseEvent('mouseleave'))")
        self.assertFalse(p.js(f"{tip}.hidden"))            # 點開的不會因為滑鼠移開就關掉
        p.click(i)
        p.wait(f"{tip}.hidden", 5)
        p.click(i)
        p.wait(f"!{tip}.hidden", 5)
        p.click("#mainnav .sub")
        p.wait(f"{tip}.hidden", 5)
        self.assertFalse(p.js("[...document.querySelectorAll('#scr-menu p.small')].some(x => x.textContent.includes('背景載入'))"))
        p.screenshot(SHOTS / "01_home.png")
        self.no_errors(p)

    def test_1c_dialogs(self):
        """0.15.0：共用訊息框取代瀏覽器內建的 alert／confirm／prompt：在畫面中間、字跟著介面縮放、Enter 確定、Esc 取消。"""
        p = self.go("menu")
        d = "document.querySelector('dialog.lb-ask')"
        p.js("window._r = 'x'; LB.dialogs.confirm('要繼續嗎？\\n第二行', { ok: '繼續' }).then((v) => { window._r = v; }); 0")
        p.wait(f"{d} && {d}.open", 5)
        self.assertIn("第二行", p.js(f"{d}.querySelector('.lb-ask-msg').textContent"))
        self.assertEqual(p.js(f"{d}.querySelector('[data-ask=ok]').textContent"), "繼續")
        box = p.js(f"(() => {{ const r = {d}.getBoundingClientRect(); return [r.top, innerHeight - r.bottom]; }})()")
        self.assertLess(abs(box[0] - box[1]), 40)          # 上下置中（內建的對話框偏上）
        p.screenshot(SHOTS / "01c_dialog.png")
        p.click("dialog.lb-ask [data-ask=cancel]")
        p.wait("window._r === false", 5)
        p.js("LB.dialogs.prompt('名字？', '預設').then((v) => { window._r = v; }); 0")
        p.wait(f"{d} && {d}.open", 5)
        p.set_value("dialog.lb-ask .lb-ask-input", "阿明")
        p.js(f"{d}.querySelector('.lb-ask-input').dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Enter', bubbles: true }}))")
        p.wait("window._r === '阿明'", 5)
        p.js("LB.dialogs.prompt('名字？').then((v) => { window._r = v; }); 0")
        p.wait(f"{d} && {d}.open", 5)
        p.js(f"{d}.dispatchEvent(new Event('cancel')); {d}.close('cancel')")
        p.wait("window._r === null", 5)
        # 介面縮放：字型跟著變大
        def size():
            p.js("void LB.dialogs.alert('提示'); 0")
            p.wait(f"{d} && {d}.open", 5)
            r = p.js(f"{d}.getBoundingClientRect().width")
            p.js(f"{d}.close()")
            p.wait(f"!{d}", 5)
            return r
        small = size()
        p.js("document.body.style.zoom = 1.5")
        try:
            self.assertGreater(size(), small * 1.2)
        finally:
            p.js("document.body.style.zoom = ''")
        self.no_errors(p)

    def open_settings(self, tab):
        """主選單的「環境設定」打開共用視窗，切到 tab。"""
        p = self.go("menu")
        p.click("#mainnav #btn-env")
        p.wait("document.querySelector('#dlg-env').open")
        p.click(f'#dlg-env .tabs [data-tab="{tab}"]')
        p.wait(f"!document.querySelector('#dlg-env [data-tabpane=\"{tab}\"]').hidden")
        return p

    def close_settings(self, p):
        p.click("#dlg-env #btn-env-close")
        p.wait("!document.querySelector('#dlg-env').open")

    def test_1b_narrative_tab(self):
        """環境設定的「敘事來源」分頁：來源選單（這一版沒有手動拋接）、連線 API 欄位、金鑰狀態。"""
        p = self.open_settings("narrative")
        opts = p.js("[...document.querySelectorAll('#dlg-env #narr-form select[name=\"narrative.source\"] option')].map(o => o.value)")
        self.assertEqual(opts, ["local", "api", "manual", "none"])
        self.assertTrue(p.js("!!document.querySelector('#dlg-env #narr-form input[name=\"narrative.api.base_url\"]')"))
        self.assertIn("金鑰", p.js("document.querySelector('#dlg-env #api-key-state').textContent"))
        p.screenshot(SHOTS / "01b_narrative.png")
        self.close_settings(p)
        self.no_errors(p)

    def test_2_models_filter_sort(self):
        p = self.open_settings("models")
        p.wait("document.querySelectorAll('#model-list .model').length > 0")
        everything = self.rows()
        self.assertGreater(len(everything), 3)
        groups = p.js("[...document.querySelectorAll('#model-list .model-group > summary')].map(s => s.firstChild.textContent)")
        self.assertIn("Gemma 4", groups)
        p.screenshot(SHOTS / "02_models.png")

        p.set_value("#model-show", "fit", "change")
        fit = self.rows()
        self.assertTrue(0 < len(fit) < len(everything), fit)      # 假的 4 GB 顯示卡：只有小模型
        p.set_value("#model-show", "uncensored", "change")
        unc = self.rows()
        self.assertTrue(unc and len(unc) < len(everything))
        p.set_value("#model-show", "all", "change")
        p.set_value("#model-search", "Qwen4")
        self.assertTrue(self.rows() and all("Qwen4" in f for f in self.rows()))
        p.set_value("#model-search", "沒有這種模型")
        self.assertEqual(self.rows(), [])
        self.assertTrue(p.js("!!document.querySelector('#model-list .model-empty')"))
        p.set_value("#model-search", "")
        p.set_value("#model-sort", "size", "change")
        sizes = self.rows()
        self.assertEqual(len(sizes), len(everything))
        # 預設清單的模型沒有「編輯」「移出清單」
        self.assertEqual(p.js("document.querySelectorAll('#model-list button[data-act=\"edit\"], "
                              "#model-list button[data-act=\"remove\"]').length"), 0)
        # 收合群組
        p.click("#model-list .model-group > summary")
        self.assertFalse(p.js("document.querySelector('#model-list .model-group').open"))
        p.click("#model-list .model-group > summary")
        p.set_value("#model-sort", "rec", "change")
        self.no_errors(p)

    def test_3_import_edit_remove(self):
        p = self.open_settings("models")
        p.click("#dlg-env #btn-open-import")                           # 加入模型改為小視窗
        p.wait("document.querySelector('#dlg-model-import').open")
        p.screenshot(SHOTS / "07_settings_import.png")
        p.set_value("#imp-path", str(self.model))
        p.set_value("#imp-name", "外部測試模型")
        p.js("document.querySelector('#imp-path').scrollIntoView({block: 'center'})")
        p.screenshot(SHOTS / "03_import_form.png")
        p.click("#btn-imp-model")
        sel = '#model-list .model[data-file="外部模型.gguf"]'
        p.wait(f"document.querySelector('{sel}')")
        self.assertIn("外部檔案", p.js(f"document.querySelector('{sel}').textContent"))
        self.assertFalse(p.js("document.querySelector('#dlg-model-import').open"))   # 加入成功後小視窗自動關閉
        self.assertIn("已加入", p.js("document.querySelector('#dlg-env #model-msg').textContent"))
        p.screenshot(SHOTS / "03_imported.png")
        # 編輯
        p.click(f'{sel} button[data-act="edit"]')
        p.wait(f"document.querySelector('{sel} .edit input[name=\"name\"]')")
        self.assertFalse(p.js(f"!!document.querySelector('{sel} .edit input[name=\"url\"]')"), "本機檔案沒有網址欄")
        p.set_value(f'{sel} .edit input[name="name"]', "改過的名稱")
        p.set_value(f'{sel} .edit input[name="family"]', "測試系列")
        p.screenshot(SHOTS / "04_edit.png")
        p.click(f"{sel} .edit button.primary")
        p.wait(f"document.querySelector('{sel} .title') && "
               f"document.querySelector('{sel} .title').textContent.includes('改過的名稱')")
        groups = p.js("[...document.querySelectorAll('#model-list .model-group > summary')].map(s => s.firstChild.textContent)")
        self.assertIn("測試系列", groups)
        # 外部檔案沒有「刪除」按鈕；移出清單（確認框自動按確定）
        self.assertFalse(p.js(f"!!document.querySelector('{sel} button[data-act=\"delete\"]')"))
        p.js("LB.confirm = async () => true")
        p.click(f'{sel} button[data-act="remove"]')
        p.wait(f"!document.querySelector('{sel}')")
        self.assertTrue(self.model.exists(), "移出清單不能刪除電腦上的檔案")
        self.close_settings(p)
        self.no_errors(p)

    def test_3b_settings_instant_save(self):
        """環境設定即時寫入 config.json；遊戲設定立即作用在遊戲畫面；ⓘ 說明與折疊標題。"""
        disk = lambda: json.loads(appinfo.read_text(self.cfg))  # noqa: E731
        p = self.open_settings("params")
        self.assertGreater(p.js("document.querySelectorAll('#dlg-env .info').length"), 3)   # 說明改為 ⓘ
        p.screenshot(SHOTS / "07_settings_params.png")
        # 數字欄：停止輸入約 1 秒後寫入
        p.set_value('#dlg-env #env-form input[name="game.memory.summary_chunk"]', "7")
        p.wait("document.querySelector('#dlg-env #env-saved').textContent.includes('已儲存')", 5)
        self.assertEqual(disk()["game"]["memory"]["summary_chunk"], 7)
        self.assertTrue(disk()["setup"]["params_done"])                 # 改過參數＝完成首次參數設定
        # 不合法的值：欄位標紅、不寫入
        p.set_value('#dlg-env #env-form input[name="game.memory.summary_chunk"]', "999", "change")
        self.assertTrue(p.js("document.querySelector('#dlg-env .field[data-key=\"game.memory.summary_chunk\"]').classList.contains('bad')"))
        self.assertEqual(disk()["game"]["memory"]["summary_chunk"], 7)
        p.set_value('#dlg-env #env-form input[name="game.memory.summary_chunk"]', "4", "change")
        # 下次啟動才生效的欄位：提示
        p.click('#dlg-env #env-form input[name="web.open_browser"]')
        p.wait("!document.querySelector('#dlg-env #env-next').hidden", 5)
        p.click('#dlg-env #env-form input[name="web.open_browser"]')
        # 折疊：收合狀態記在瀏覽器
        p.click("#dlg-env #env-form fieldset legend .fold")
        self.assertTrue(p.js("document.querySelector('#dlg-env #env-form fieldset').classList.contains('folded')"))
        p.click("#dlg-env #env-form fieldset legend .fold")
        # 介面設定：拉霸與數字欄同步
        p.click('#dlg-env .tabs [data-tab="ui"]')
        p.set_value('#dlg-env #ui-form .field[data-key="ui.story_font_size"] input[type=range]', "20")
        self.assertEqual(p.js("document.querySelector('#dlg-env #ui-form input[name=\"ui.story_font_size\"]').value"), "20")
        zoom = int(p.js("document.querySelector('#dlg-env #ui-form input[name=\"ui.font_size\"]').value")) / 14
        self.assertEqual(p.js("document.documentElement.style.getPropertyValue('--story-size')"), f"{20 / zoom:.2f}px")   # 立即預覽
        p.set_value('#dlg-env #ui-form .field[data-key="ui.story_font_size"] input[type=range]', "16", "change")
        self.close_settings(p)
        # 遊戲中主選單的「環境設定」打開同一個視窗的「遊戲」分頁；關掉成功率立即作用（不必重開局）
        p = self.go("game")
        p.wait("document.querySelector('#scr-game #story').children.length > 0", 20)
        self.nav(p, "game", "#btn-env")
        p.wait("document.querySelector('#dlg-env').open && !document.querySelector('#dlg-env [data-tabpane=\"game\"]').hidden")
        p.js("document.querySelector('#dlg-env #env-saved').textContent = ''")
        p.click('#dlg-env #game-form input[name="game.show_chance"]')
        p.wait("document.querySelector('#dlg-env #env-saved').textContent.includes('已儲存')", 5)
        self.assertFalse(disk()["game"]["show_chance"])
        self.assertFalse(p.js("LB.api('/api/state').then(v => v.settings.show_chance)"))
        p.js("document.querySelector('#dlg-env #env-saved').textContent = ''")
        p.click('#dlg-env #game-form input[name="game.show_chance"]')
        p.wait("document.querySelector('#dlg-env #env-saved').textContent.includes('已儲存')", 5)
        p.screenshot(SHOTS / "07_settings_game.png")
        self.close_settings(p)
        self.assertTrue(disk()["game"]["show_chance"])
        self.no_errors(p)

    def test_4_game(self):
        p = self.go("game")
        g = "document.querySelector('#scr-game')"
        p.wait(f"{g}.querySelector('#player-name').textContent && {g}.querySelectorAll('#here-things [data-ref], #npcs [data-ref]').length > 0", 20)
        # 點地點：跳出行動選單，選第一個行動（例如檢視）
        n = p.js(f"{g}.querySelector('#story').children.length")
        p.click("#scr-game #here-name")                     # 左欄的地點名稱（原狀態列的 📍 按鈕）
        p.wait(f"!{g}.querySelector('#menu-pop').hidden && {g}.querySelectorAll('#menu-pop .pop-item:not(:disabled)').length > 0")
        self.assertIn("其他", p.js(f"{g}.querySelector('#menu-pop').textContent"))
        self.assertIn("等待到", p.js(f"{g}.querySelector('#menu-pop').textContent"))   # 等待到某個時段（0.7.1）
        p.screenshot(SHOTS / "05_game_menu.png")
        p.click("#scr-game #menu-pop .pop-item:not(:disabled)")
        p.wait(f"{g}.querySelector('#story').children.length > {n} && !{g}.querySelector('#btn-undo').disabled", 15)
        # 點人物也有選單
        p.click("#scr-game #npcs [data-ref]")
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        p.screenshot(SHOTS / "05_game.png")
        p.js(f"{g}.querySelector('#menu-pop').hidden = true")
        # 三欄式：左欄主角與地點、右欄在場人物；人物卡只有狀態，滑鼠移上去顯示雙向關係
        self.assertTrue(p.js(f"!!{g}.querySelector('#col-left #player-card .stat') && !!{g}.querySelector('#col-right #npcs .ccard')"))
        self.assertFalse(p.js(f"!!{g}.querySelector('#loc-btn')"))
        p.js(f"{g}.querySelector('#npcs .ccard').dispatchEvent(new MouseEvent('mouseenter'))")
        p.wait(f"!{g}.querySelector('#rel-tip').hidden")
        self.assertIn("→", p.js(f"{g}.querySelector('#rel-tip').textContent"))
        self.assertEqual(p.js(f"getComputedStyle({g}.querySelector('#rel-tip')).pointerEvents"), "none")
        p.screenshot(SHOTS / "05_game_reltip.png")
        p.js(f"{g}.querySelector('#npcs .ccard').dispatchEvent(new MouseEvent('mouseleave'))")
        # 人際關係圖（0.12.0）：主角在中間、人物圍一圈，點人物顯示關係；只看在場的人物
        p.click("#scr-game #btn-relgraph")
        p.wait(f"{g}.querySelector('#dlg-relgraph').open && {g}.querySelectorAll('#relgraph-box .rg-node').length > 1", 10)
        n_all = p.js(f"{g}.querySelectorAll('#relgraph-box .rg-node').length")
        # 0.14.1：對話框打開時 ⓘ 的說明不會自己攤開（以前自動聚焦到 ⓘ 就顯示）
        self.assertFalse(p.js("!!document.querySelector('.lb-tip:not([hidden])')"))
        p.js(f"{g}.querySelector('#relgraph-box .rg-node:not(.player)').dispatchEvent(new MouseEvent('click', {{bubbles: true}}))")
        self.assertTrue(p.js(f"{g}.querySelector('#relgraph-info').textContent.length > 0"))
        # 0.14.1：點人物在旁邊開浮動框，一條關係一行
        p.wait(f"!!{g}.querySelector('#dlg-relgraph .rg-pop:not([hidden])') && {g}.querySelectorAll('#dlg-relgraph .rg-pop-row').length > 0", 5)
        p.screenshot(SHOTS / "05_game_relgraph.png")
        p.js(f"{g}.querySelector('#relgraph-box').dispatchEvent(new MouseEvent('click', {{bubbles: true}}))")
        self.assertTrue(p.js(f"{g}.querySelector('#dlg-relgraph .rg-pop').hidden"))   # 點旁邊就關
        p.click("#scr-game #relgraph-here")
        p.wait(f"{g}.querySelectorAll('#relgraph-box .rg-node').length <= {n_all}", 5)
        p.js(f"{g}.querySelector('#dlg-relgraph').close()")
        # 情境健康度（0.12.0）：玩過一回合後有容量長條（預設收合）
        self.assertTrue(p.js(f"!!{g}.querySelector('#health .hbar')"))
        # 時段格子依天色上色（赤焰龍谷的清晨是黎明），依刻度數畫分隔線，滑鼠提示是時段與刻度
        self.assertTrue(p.js(f"{g}.querySelector('#clock .slots i').className.includes('sky-dawn')"))
        self.assertTrue(p.js(f"{g}.querySelector('#clock .slots').classList.contains('ticked')"))
        # 第一格若正好是現在的時段，提示多了「第 n／4 刻」（檢視不花時間，這時還在清晨）
        self.assertRegex(p.js(f"{g}.querySelector('#clock .slots i').title"), r"^清晨・(第 \d+／)?4 刻$")
        self.assertRegex(p.js(f"{g}.querySelector('#clock .slots i.now').title"), r"第 \d+／4 刻$")
        # 右上角不再有存檔、設定、主選單（都在「☰」裡）；「☰」展開主選單：第一項是「返回遊戲」，「儲存紀錄」可以按，Esc 收回
        self.assertEqual(p.js(f"{g}.querySelectorAll('#topbar button:not(.nav-btn):not(.mode-badge)').length"), 0)
        self.assertFalse(p.js("document.querySelector('#mainnav').checkVisibility()"))
        p.click("#scr-game .nav-btn")
        p.wait("document.querySelector('#mainnav').checkVisibility()", 5)
        self.assertEqual(p.js("document.querySelector('#mainnav #btn-continue .label').textContent"), "返回遊戲")
        self.assertFalse(p.js("document.querySelector('#mainnav #btn-savegame').disabled"))
        p.screenshot(SHOTS / "05_game_nav.png")
        p.js("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
        p.wait("!document.querySelector('#mainnav').checkVisibility()", 5)
        self.nav(p, "game", "#btn-continue")   # 返回遊戲：只收起選單
        p.wait("!document.querySelector('#mainnav').checkVisibility()", 5)
        self.assertFalse(p.js("document.querySelector('#scr-game').hidden"))
        # 右欄收合再展開（記在瀏覽器）；面板標題可折疊
        p.click('#scr-game .col[data-col="right"] .col-toggle')
        self.assertTrue(p.js(f"{g}.querySelector('#col-right').classList.contains('closed')"))
        p.click('#scr-game .col[data-col="right"] .col-toggle')
        self.assertFalse(p.js(f"{g}.querySelector('#col-right').classList.contains('closed')"))
        # 視窗太窄（換算縮放後不到 1000px）時左欄自動收合，恢復後展開
        p.js("document.body.style.zoom = '1.4'; dispatchEvent(new Event('resize'))")
        self.assertTrue(p.js(f"{g}.querySelector('#col-left').classList.contains('closed')"))
        p.js("document.body.style.zoom = ''; dispatchEvent(new Event('resize'))")
        self.assertFalse(p.js(f"{g}.querySelector('#col-left').classList.contains('closed')"))
        p.click('#scr-game [data-panel="memory"] > h3 .fold')
        self.assertTrue(p.js(f"{g}.querySelector('[data-panel=\"memory\"]').classList.contains('folded')"))
        p.click('#scr-game [data-panel="memory"] > h3 .fold')
        p.js("document.body.click()")
        p.click("#scr-game #btn-undo")
        p.wait(f"{g}.querySelector('#story').children.length === {n}", 10)
        self.no_errors(p)

    def test_4c_map_and_narrator(self):
        """0.13.0：左欄不再列出口；「移動」打開路線圖，點相鄰的地點前往；說書人設定只影響這一局；線索簿。"""
        p = self.go("game")
        g = "document.querySelector('#scr-game')"
        p.wait(f"{g}.querySelector('#player-name').textContent && {g}.querySelector('#hooks li')"
               f" && !{g}.querySelector('#btn-map').disabled", 20)
        self.assertEqual(p.js(f"{g}.querySelectorAll('#here-things .exit, #here-things .routes').length"), 0)
        here = p.js(f"{g}.querySelector('#here-name').textContent")
        p.click("#scr-game #btn-map")
        p.wait(f"{g}.querySelector('#dlg-map').open && {g}.querySelectorAll('#map-box .rm-node').length > 1", 10)
        self.assertEqual(p.js(f"{g}.querySelectorAll('#map-box .rm-node.here').length"), 1)
        p.js(f"{g}.querySelector('#map-box .rm-node:not(.here):not(.far)').dispatchEvent(new MouseEvent('click'))")
        p.wait(f"{g}.querySelectorAll('#map-acts button:not(:disabled)').length > 0", 5)
        p.screenshot(SHOTS / "05_game_map.png")
        p.click("#scr-game #map-acts button.primary")
        p.wait(f"{g}.querySelector('#here-name').textContent !== {here!r} && !{g}.querySelector('#btn-undo').disabled", 15)
        self.assertFalse(p.js(f"{g}.querySelector('#dlg-map').open"))
        # 說書人設定（環境設定的「遊戲」分頁）：換成全知、選一個預設風格與第一人稱，立即套用；再改回世界原本的設定
        p.js("Settings.open('game')")
        p.wait("document.querySelector('#dlg-env').open && !document.querySelector('#env-narration').hidden", 5)
        def pick(sel, js_value):
            p.js(f"(() => {{ const e = document.querySelector('#env-narration {sel}'); {js_value};"
                 f" e.dispatchEvent(new Event('change')); }})()")
        def until(cond):   # cond 是 v（/api/state）的條件；p.wait 不等 Promise，自己輪詢
            for _ in range(50):
                if p.js(f"LB.api('/api/state').then(v => {cond})"):
                    return
                time.sleep(0.1)
            self.fail(cond)
        pick("#nar-view", "e.value = 'omniscient'")
        until("v.narration.current.view === 'omniscient'")
        pick("#nar-preset", "e.value = 'noir'")
        until("v.narration.current.preset === 'noir'")
        pick("#nar-person", "e.value = 'first'")
        until("v.narration.current.person === 'first'")
        p.screenshot(SHOTS / "05_game_narrator.png")
        pick("#nar-view", "e.value = 'limited'")
        until("v.narration.current.view === 'limited'")
        pick("#nar-person", "e.value = 'third'")
        until("v.narration.current.person === 'third'")
        pick("#nar-preset", "e.selectedIndex = 0")
        until("JSON.stringify(v.narration.current) === JSON.stringify(v.narration.base)")
        p.click("#dlg-env #btn-env-close")
        p.wait("!document.querySelector('#dlg-env').open")
        p.click("#scr-game #btn-undo")
        p.wait(f"{g}.querySelector('#here-name').textContent === {here!r}", 10)
        self.no_errors(p)

    def test_4b_game_features(self):
        """回合分隔線、彈出選單貼邊不超出視窗（含縮放）、未登場角色與安排出場、人物資料對話框、匯出分頁。"""
        p = self.go("game")
        g = "document.querySelector('#scr-game')"
        p.wait(f"{g}.querySelector('#player-name').textContent && {g}.querySelector('#story .turn .sep')", 20)
        self.assertIn("──", p.js(f"{g}.querySelector('#story .turn .sep').textContent"))
        # 彈出選單：放在四個角落的假對象，各種縮放倍率都要整個留在視窗內
        inside = ("(() => { const r = document.querySelector('#scr-game #menu-pop').getBoundingClientRect();"
                  " return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight; })()")
        for zoom in ("0.8", "1.5"):
            p.js(f"document.documentElement.style.setProperty('--ui-zoom', '{zoom}')")
            for pos in ("right:0;bottom:0", "left:0;top:0", "right:0;top:0", "left:0;bottom:0"):
                with self.subTest(zoom=zoom, pos=pos):
                    p.js(f"(() => {{ const b = document.createElement('button'); b.id = 'edge'; b.dataset.ref = 'self';"
                         f" b.textContent = '邊'; b.style.cssText = 'position:fixed;{pos};z-index:5';"
                         f" document.querySelector('#scr-game').append(b); }})()")
                    p.js("document.querySelector('#edge').click()")
                    p.wait(f"!{g}.querySelector('#menu-pop').hidden")
                    self.assertTrue(p.js(inside), p.js("JSON.stringify(document.querySelector('#scr-game #menu-pop').getBoundingClientRect())"))
                    if zoom == "1.5" and pos.startswith("right:0;bottom"):
                        p.screenshot(SHOTS / "07_menu_edge_zoom.png")
                    p.js("document.querySelector('#edge').remove(); document.body.click()")
        p.js("document.documentElement.style.removeProperty('--ui-zoom')")
        # 未登場角色：預設收合；展開後安排出場（排隊顯示在輸入區上方，可以取消）
        pool = f"{g}.querySelector('[data-panel=\"pool\"]')"
        self.assertTrue(p.js(f"{pool}.classList.contains('folded')"))
        self.assertIn("未登場角色", p.js(f"{pool}.querySelector('h3').textContent"))
        p.click('#scr-game [data-panel="pool"] h3 .fold')
        p.wait(f"!{pool}.classList.contains('folded') && {g}.querySelector('#pool .pool-row button')")
        p.click("#scr-game #pool .pool-row button")
        p.wait(f"{g}.querySelector('#dlg-summon').open")
        p.click("#scr-game #summon-quick button")
        p.click("#scr-game #summon-ok")
        p.wait(f"!{g}.querySelector('#summons').hidden && {g}.querySelector('#pool .pool-row.queued')")
        self.assertIn("巧遇", p.js(f"{g}.querySelector('#summons').textContent"))
        p.screenshot(SHOTS / "08_summon.png")
        p.click("#scr-game #summons button")
        p.wait(f"{g}.querySelector('#summons').hidden")
        # 詳細資訊：預設唯讀；「修改」才有輸入欄，改簡介後儲存回到唯讀，內容是新的
        open_card = (f"[...{g}.querySelectorAll('#menu-pop .pop-item.extra')]"
                     ".find(b => b.textContent.startsWith('詳細資訊')).click()")
        p.click("#scr-game #pool [data-ref]")
        p.wait(f"!{g}.querySelector('#menu-pop').hidden && {g}.querySelector('#menu-pop .pop-item.extra')")
        p.js(open_card)
        p.wait(f"{g}.querySelector('#dlg-card').open && {g}.querySelectorAll('#card-body .kv').length > 0")
        self.assertEqual(p.js(f"{g}.querySelectorAll('#card-body input, #card-body textarea').length"), 0)   # 唯讀
        self.assertIn("立場", p.js(f"{g}.querySelector('#card-body').textContent"))
        p.screenshot(SHOTS / "09_card.png")
        p.click("#scr-game #card-edit")
        p.wait(f"{g}.querySelectorAll('#card-body input[type=number]').length > 0")
        self.assertTrue(p.js(f"!!{g}.querySelector('#card-body [data-factions]')"))   # 陣營勾選
        p.screenshot(SHOTS / "09_card_edit.png")
        p.set_value('#scr-game #card-body [data-field="brief"]', "測試用簡介")
        p.set_value("#scr-game #card-body input[type=number]", "")
        p.click("#scr-game #card-save")
        p.wait(f"!{g}.querySelector('#card-error').hidden")            # 數值空白：不送出
        p.set_value("#scr-game #card-body input[type=number]", p.js(f"{g}.querySelector('#card-body input[type=number]').dataset.orig"))
        p.click("#scr-game #card-save")
        p.wait(f"{g}.querySelector('#card-save').hidden && {g}.querySelector('#card-body').textContent.includes('測試用簡介')")
        p.js(f"{g}.querySelector('#dlg-card').close()")
        p.click("#scr-game #pool [data-ref]")
        p.wait(f"{g}.querySelector('#menu-pop .pop-item.extra')")
        p.js(open_card)
        p.wait(f"{g}.querySelector('#dlg-card').open && {g}.querySelector('#card-body').textContent.includes('測試用簡介')")
        p.js(f"{g}.querySelector('#dlg-card').close()")
        # 儲存紀錄視窗下方的「匯出目前的故事」
        self.nav(p, "game", "#btn-savegame")
        p.wait(f"{g}.querySelector('#dlg-saves').open", 5)
        p.click("#scr-game #export-box summary")
        p.wait(f"{g}.querySelector('#export-box').open")
        p.click("#scr-game #btn-export")
        p.wait(f"{g}.querySelector('#export-result').textContent.includes('已匯出')")
        name = p.js(f"{g}.querySelector('#export-result span').textContent").split("\\")[-1].strip()
        p.screenshot(SHOTS / "10_export.png")
        (_paths.DATA / "exports" / name).unlink()
        p.js(f"{g}.querySelector('#dlg-saves').close()")
        self.api_new()
        self.no_errors(p)

    def test_4d_weather_combo_send_off(self):
        """0.6.0：狀態列的天氣（滑鼠提示季節）、目送離去與離開佇列、組合互動（從人物或背包的物品點）。"""
        api = self.srv.api
        g = "document.querySelector('#scr-game')"
        ready = f"{g}.querySelector('#player-name').textContent"
        # 目送離去：安排出場的巴林來到酒館後，卡片選單有「目送離去」，排進離開佇列、可以取消
        api("/api/new", {})
        api("/api/summon", {"npc": "巴林"})
        api("/api/turn", {"action": "等待", "target": "here"})
        self.go("menu")
        p = self.go("game")
        p.wait(f"{ready} && {g}.querySelector('#npcs [data-ref=\"npc:巴林\"]')", 20)
        w = p.js(f"{g}.querySelector('#clock .weather').textContent")
        self.assertIn(w, {"晴", "多雲", "霧", "細雨"})
        self.assertIn("秋", p.js(f"{g}.querySelector('#clock .weather').title"))
        p.click('#scr-game #npcs [data-ref="npc:巴林"]')
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        p.js(f"[...{g}.querySelectorAll('#menu-pop .pop-item.extra')].find(b => b.textContent === '目送離去').click()")
        p.wait(f"!{g}.querySelector('#summons').hidden && {g}.querySelector('#summons').textContent.includes('下一回合離開')")
        self.assertIn("巴林", p.js(f"{g}.querySelector('#summons').textContent"))
        p.screenshot(SHOTS / "13_send_off.png")
        p.click('#scr-game #npcs [data-ref="npc:巴林"]')
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        p.js(f"[...{g}.querySelectorAll('#menu-pop .pop-item.extra')].find(b => b.textContent === '取消目送離去').click()")
        p.wait(f"{g}.querySelector('#summons').hidden")
        # 組合互動：第二章龍巢決戰，有聖水時點紅龍或點背包的聖水都能「潑灑聖水」
        api("/api/new", {"scenario": f"{_paths.WORLD}.屠龍遠征"})
        for to in ("斷崖山道", "燼滅龍巢"):
            api("/api/turn", {"action": "前往", "target": "exit:" + to})
        api("/api/turn", {"action": "挑戰遠古紅龍", "target": "npc:伊格尼斯"})
        api("/api/card", {"id": "亞瑟", "stats": {"inv.聖水": 2}})
        self.go("menu")
        p = self.go("game")
        p.wait(f"{ready} && {g}.querySelector('[data-ref=\"item:聖水\"]')", 20)
        self.assertEqual(p.js(f"{g}.querySelector('#clock .weather').textContent"), "灼熱")
        p.click('#scr-game [data-ref="item:聖水"]')
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        self.assertIn("潑灑聖水…", p.js(f"{g}.querySelector('#menu-pop').textContent"))
        p.js("document.body.click()")
        n = p.js(f"{g}.querySelector('#story').children.length")
        # 戰況：紅龍在右欄的敵方面板（不在在場人物裡），標題旁是位階差
        self.assertFalse(p.js(f"{g}.querySelector('[data-panel=\"enemies\"]').hidden"))
        self.assertIsNone(p.js(f"{g}.querySelector('#npcs [data-ref=\"npc:伊格尼斯\"]')"))
        self.assertIn(p.js(f"{g}.querySelector('#enemy-info .badge').textContent"), ["碾壓", "優勢", "均衡", "劣勢", "絕望"])
        p.click('#scr-game #enemies [data-ref="npc:伊格尼斯"]')
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        p.screenshot(SHOTS / "14_combo.png")
        p.js(f"[...{g}.querySelectorAll('#menu-pop .pop-item')].find(b => b.textContent.startsWith('潑灑聖水')).click()")
        p.wait(f"{g}.querySelector('#story').children.length > {n} && {g}.querySelector('#story').textContent.includes('（聖水）')", 15)
        # 故事區先顯示玩家輸入、回合還在伺服器上進行；進行中 /api/state 回傳回合開始前的畫面（busy），等回合結束再讀
        end = time.monotonic() + 15
        while (st := api("/api/state")).get("busy") and time.monotonic() < end:
            time.sleep(0.1)
        self.assertEqual(next(t["count"] for t in st["player"]["items"] if t["name"] == "聖水"), 1)
        # 指揮同行者：同伴卡片下方的「自行判斷」→ 選「招式 → 伊格尼斯」→ 卡片顯示指揮；選單裡可以取消
        line = f"{g}.querySelector('#party .order-line')"
        p.wait(f"{line} && !{line}.disabled", 15)
        p.js(f"{line}.click()")
        p.wait(f"{g}.querySelector('#menu-pop [data-order$=\"|npc:伊格尼斯\"]')", 5)
        p.js(f"{g}.querySelector('#menu-pop [data-order$=\"|npc:伊格尼斯\"]').click()")
        p.wait(f"{line}.classList.contains('set') && {line}.textContent.endsWith('→ 伊格尼斯')", 10)
        p.screenshot(SHOTS / "14_order.png")
        self.assertTrue(any(u.get("order") for u in api("/api/state")["combat"]["allies"]))
        mate = p.js(f"{line}.closest('.ccard').querySelector('[data-ref]').dataset.ref")
        p.click(f'#scr-game #party [data-ref="{mate}"]')
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        p.js(f"[...{g}.querySelectorAll('#menu-pop .pop-item')].find(b => b.textContent === '取消指揮').click()")
        p.wait(f"!{line}.classList.contains('set')", 10)
        self.api_new()
        self.no_errors(p)

    def test_4g_quests_trade_created(self):
        """0.11.0：側欄的任務（接下委託）、人物選單的「贈送…」視窗、本局新增的「新」標記與移除、詳細資訊的身上物品。"""
        api = self.srv.api
        g = "document.querySelector('#scr-game')"
        ready = f"{g}.querySelector('#player-name').textContent"
        api("/api/new", {"scenario": _paths.SID})
        api("/api/summon", {"npc": "巴林"})
        api("/api/turn", {"action": "等待", "target": "here"})
        made = api("/api/create", {"kind": "character", "fields": {"name": "流浪詩人卡洛", "brief": "背著魯特琴的旅人"}})
        cid = made["created"]["id"]
        self.go("menu")
        p = self.go("game")
        p.wait(f"{ready} && {g}.querySelector('#npcs [data-ref=\"npc:巴林\"]')", 20)
        # 委託（0.13.0）：任務面板只列接下的；委託人巴林的選單有「委託（1）…」，在委託視窗接下後面板列出「取消接下」
        quests = f"{g}.querySelector('[data-panel=\"quests\"]')"
        self.assertFalse(p.js(f"{quests}.hidden"))
        self.assertNotIn("巴林的酒", p.js(f"{g}.querySelector('#quests').textContent"))
        self.assertTrue(p.js(f"!!{g}.querySelector('#here-things #btn-offers')"))
        p.click('#scr-game #npcs [data-ref="npc:巴林"]')
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        p.js(f"[...{g}.querySelectorAll('#menu-pop .pop-item')].find(b => b.textContent.startsWith('委託（1）')).click()")
        p.wait(f"{g}.querySelector('#dlg-board').open && {g}.querySelector('#board-list').textContent.includes('巴林的酒')", 5)
        accept = f"[...{g}.querySelectorAll('#board-list button')].find(b => b.textContent === '接下')"
        p.wait(f"{accept} && !{accept}.disabled", 10)
        p.js(f"{accept}.click()")
        p.wait(f"[...{g}.querySelectorAll('#board-list button')].some(b => b.textContent === '取消接下')", 10)
        p.screenshot(SHOTS / "15_quests.png")
        p.js(f"{g}.querySelector('#dlg-board').close()")
        self.assertIn("巴林的酒", p.js(f"{g}.querySelector('#quests').textContent"))
        # 0.13.1：面板只列名稱；點名稱開詳情，「取消接下」在詳情視窗裡
        self.assertFalse(p.js(f"[...{g}.querySelectorAll('#quests button')].some(b => b.textContent === '取消接下')"))
        p.js(f"[...{g}.querySelectorAll('#quests .quest-row')].find(b => b.textContent.includes('巴林的酒')).click()")
        p.wait(f"{g}.querySelector('#dlg-quest').open", 5)
        self.assertTrue(p.js(f"[...{g}.querySelectorAll('#quest-ops button')].some(b => b.textContent === '取消接下')"))
        p.js(f"{g}.querySelector('#dlg-quest').close()")
        # 本局新增：面板列出、名稱帶「新」標記、可以移除
        self.assertFalse(p.js(f"{g}.querySelector('[data-panel=\"created\"]').hidden"))
        self.assertIn("流浪詩人卡洛", p.js(f"{g}.querySelector('#created').textContent"))
        self.assertTrue(p.js(f"[...{g}.querySelectorAll('#col-right [data-ref$=\":{cid}\"]')].every(n => n.classList.contains('is-new'))"))
        # 贈送（0.14.0 拿掉買賣）：巴林的選單有「贈送…」，視窗列出主角身上的東西
        p.click('#scr-game #npcs [data-ref="npc:巴林"]')
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        self.assertFalse(p.js(f"[...{g}.querySelectorAll('#menu-pop .pop-item')].some(b => b.textContent.startsWith('交易'))"))
        p.js(f"[...{g}.querySelectorAll('#menu-pop .pop-item')].find(b => b.textContent.startsWith('贈送…')).click()")
        p.wait(f"{g}.querySelector('#dlg-trade').open", 5)
        body = p.js(f"{g}.querySelector('#dlg-trade').textContent")
        self.assertIn("贈送給巴林", body)
        self.assertIn("金幣", body)
        p.screenshot(SHOTS / "16_trade.png")
        p.js(f"{g}.querySelector('#dlg-trade').close()")
        # 詳細資訊：巴林身上的東西
        p.click('#scr-game #npcs [data-ref="npc:巴林"]')
        p.wait(f"{g}.querySelector('#menu-pop .pop-item.extra')")
        p.js(f"[...{g}.querySelectorAll('#menu-pop .pop-item.extra')].find(b => b.textContent.startsWith('詳細資訊')).click()")
        p.wait(f"{g}.querySelector('#dlg-card').open && {g}.querySelector('#card-body').textContent.includes('精鋼長劍')", 5)
        p.js(f"{g}.querySelector('#dlg-card').close()")
        # 另存為新世界：主選單的入口，名稱預設「〈世界名〉冒險紀錄」，列出會帶入的新事物
        self.nav(p, "game", "#btn-saveworld")
        p.wait(f"{g}.querySelector('#dlg-saveworld').open", 5)
        self.assertEqual(p.js(f"{g}.querySelector('#saveworld-name').value"), f"{_paths.WORLD}冒險紀錄")
        self.assertIn("流浪詩人卡洛", p.js(f"{g}.querySelector('#saveworld-list').textContent"))
        self.addCleanup(shutil.rmtree, _paths.DATA / "worlds" / "測試另存世界", True)   # 中途失敗也會刪掉
        p.set_value("#scr-game #saveworld-name", "測試另存世界")
        p.click("#scr-game #saveworld-ok")
        p.wait(f"{g}.querySelector('#saveworld-result').textContent.includes('已另存')", 10)
        p.screenshot(SHOTS / "17_save_world.png")
        p.js(f"{g}.querySelector('#dlg-saveworld').close()")
        self.assertIn("節", p.js(f"{g}.querySelector('[data-panel=\"memory\"]').textContent"))
        p.js(f"[...{g}.querySelectorAll('#created button')].find(b => b.textContent === '移除').click()")
        p.wait(f"{g}.querySelector('[data-panel=\"created\"]').hidden", 10)
        self.api_new()
        self.no_errors(p)

    def test_4h_player_add_and_edit(self):
        """0.15.0：遊戲中新增物品、角色、地點；編輯物品與新增的地點；任何人物都能匯出人物卡。"""
        api = self.srv.api
        g = "document.querySelector('#scr-game')"
        api("/api/new", {"scenario": _paths.SID})
        self.go("menu")
        p = self.go("game")
        p.wait(f"{g}.querySelector('#player-items').childElementCount > 0 && !{g}.querySelector('#btn-add-item').disabled", 20)
        pick = lambda sel, text: p.js(f"[...{g}.querySelectorAll('{sel}')].find(b => b.textContent.startsWith('{text}')).click()")  # noqa: E731
        # 新增物品：放進身上
        p.click("#scr-game #btn-add-item")
        p.wait(f"{g}.querySelector('#dlg-add').open", 5)
        p.set_value("#scr-game #add-body [name=name]", "測試護符")
        p.set_value("#scr-game #add-body [name=desc]", "刻著星星的小護符")
        p.set_value("#scr-game #add-body [name=count]", "2")
        p.click("#scr-game #add-ok")
        p.wait(f"!{g}.querySelector('#dlg-add').open && {g}.querySelector('#player-items').textContent.includes('測試護符×2')", 10)
        self.assertIn("測試護符", p.js(f"{g}.querySelector('#created').textContent"))
        # 編輯物品：改名稱與數量
        p.js(f"[...{g}.querySelectorAll('#player-items [data-ref]')].find(b => b.textContent.startsWith('測試護符')).click()")
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        pick("#menu-pop .pop-item.extra", "編輯")
        p.wait(f"{g}.querySelector('#dlg-edit').open && {g}.querySelector('#edit-body [name=name]').value === '測試護符'", 5)
        p.set_value("#scr-game #edit-body [name=name]", "星之護符")
        p.set_value("#scr-game #edit-body [name=count]", "3")
        p.screenshot(SHOTS / "18_edit_item.png")
        p.click("#scr-game #edit-ok")
        p.wait(f"!{g}.querySelector('#dlg-edit').open && {g}.querySelector('#player-items').textContent.includes('星之護符×3')", 10)
        # 新增角色：表單（沒有模型時 AI 一句話停用），出現在這裡，可以匯出人物卡
        p.click("#scr-game #btn-add-char")
        p.wait(f"{g}.querySelector('#dlg-add').open && {g}.querySelector('#add-helpers [name=cardfile]')", 5)
        self.assertTrue(p.js(f"{g}.querySelector('#add-helpers [name=idea]').disabled"))
        p.set_value("#scr-game #add-body [name=name]", "測試路人甲")
        p.set_value("#scr-game #add-body [name=brief]", "提著燈籠的老人")
        p.screenshot(SHOTS / "19_add_character.png")
        p.click("#scr-game #add-ok")
        p.wait(f"!{g}.querySelector('#dlg-add').open && {g}.querySelector('#npcs').textContent.includes('測試路人甲')", 10)
        cid = p.js(f"[...{g}.querySelectorAll('#npcs [data-ref]')].find(b => b.textContent === '測試路人甲').dataset.ref.slice(4)")
        p.click(f'#scr-game #npcs [data-ref="npc:{cid}"]')
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        pick("#menu-pop .pop-item.extra", "詳細資訊")
        p.wait(f"{g}.querySelector('#dlg-card').open", 5)
        self.assertFalse(p.js(f"{g}.querySelector('#card-export').hidden"))
        self.assertTrue(p.js(f"{g}.querySelector('#card-known').hidden"))   # 自己新增的人物一開始就認識
        p.js(f"{g}.querySelector('#dlg-card').close()")
        # 新增地點：和目前的地點相連，路線圖上看得到；編輯時可以改相連的地點
        p.click("#scr-game #btn-map")
        p.wait(f"{g}.querySelector('#dlg-map').open", 10)
        p.click("#scr-game #btn-add-loc")
        p.wait(f"{g}.querySelector('#dlg-add').open", 5)
        p.set_value("#scr-game #add-body [name=name]", "測試小屋")
        p.click("#scr-game #add-ok")
        node = f"[...{g}.querySelectorAll('#map-box .rm-node')].find(n => n.textContent === '測試小屋')"
        p.wait(f"!{g}.querySelector('#dlg-add').open && {node}", 10)
        p.js(f"{node}.dispatchEvent(new MouseEvent('click'))")
        p.wait(f"[...{g}.querySelectorAll('#map-acts button')].some(b => b.textContent === '編輯…')", 5)
        pick("#map-acts button", "編輯")
        p.wait(f"{g}.querySelector('#dlg-edit').open && {g}.querySelectorAll('#edit-body [name=exit]:checked').length === 1", 5)
        p.js(f"{g}.querySelector('#edit-body [name=exit]:checked').click()")
        p.click("#scr-game #edit-ok")
        self.assertIn("至少要連著一個地方", p.js(f"{g}.querySelector('#edit-note').textContent"))
        p.js(f"{g}.querySelector('#dlg-edit').close()")
        p.js(f"{g}.querySelector('#dlg-map').close()")
        # 還不認識的人（星見學園的喫茶店店長）：未登場角色顯示稱呼與「還不認識」，選單可以標記知道名字
        api("/api/new", {"scenario": "星見學園.青春三年戀愛物語"})
        self.go("menu")
        p = self.go("game")
        row = f"[...{g}.querySelectorAll('#pool .pool-row')].find(r => r.textContent.includes('還不認識'))"
        p.wait(f"{row}", 20)
        self.assertNotIn("葉山千鶴", p.js(f"{g}.querySelector('#pool').textContent"))
        self.assertIn("年輕女子", p.js(f"{row}.textContent"))
        p.js(f"{row}.querySelector('[data-ref]').click()")
        p.wait(f"!{g}.querySelector('#menu-pop').hidden")
        pick("#menu-pop .pop-item.extra", "我知道他的名字了")
        p.wait(f"{g}.querySelector('#pool').textContent.includes('葉山千鶴')", 10)
        api("/api/new", {"scenario": _paths.SID})   # 換回測試世界（之後的測試照目前的劇本開新局）
        self.no_errors(p)

    def api_new(self):
        """把測試改過的局面換掉（人物簡介、排隊）：開新局。"""
        self.srv.api("/api/new", {})

    def test_4e_older_turns(self):
        """故事很長時只顯示最後幾十回合；最上面的按鈕往前載入更早的回合，載完按鈕消失。"""
        import app
        self.srv.api("/api/new", {})
        for _ in range(app.STORY_PAGE + 3):
            self.srv.api("/api/turn", {"action": "等待", "target": "here"})
        self.go("menu")
        p = self.go("game")
        g = "document.querySelector('#scr-game')"
        p.wait(f"{g}.querySelector('#story .older-turns')", 20)
        self.assertEqual(p.js(f"{g}.querySelectorAll('#story .turn').length"), app.STORY_PAGE)
        p.click("#scr-game #story .older-turns")
        p.wait(f"{g}.querySelectorAll('#story .turn').length === {app.STORY_PAGE + 4}", 10)
        self.assertFalse(p.js(f"!!{g}.querySelector('#story .older-turns')"))
        self.api_new()
        self.no_errors(p)

    def test_4f_saves_redo_keys(self):
        """遊戲畫面：Ctrl+Z 撤回、Ctrl+Y 重做（重做鈕只在撤回後出現）；Ctrl+S 開存檔對話框，在對話框裡存檔、讀取、刪除。"""
        api = self.srv.api
        api("/api/new", {})
        for _ in range(2):
            api("/api/turn", {"action": "等待", "target": "here"})
        self.go("menu")
        p = self.go("game")
        g = "document.querySelector('#scr-game')"
        turns = f"{g}.querySelectorAll('#story .turn').length"
        p.wait(f"{turns} === 3", 20)

        def key(k, shift=False):
            for kind in ("keyDown", "keyUp"):
                p.call("Input.dispatchKeyEvent", {"type": kind, "key": k, "code": "Key" + k.upper(),
                                                  "windowsVirtualKeyCode": ord(k.upper()), "modifiers": 2 | (8 if shift else 0)})
        self.assertTrue(p.js(f"{g}.querySelector('#btn-redo').hidden"))
        p.js(f"{g}.querySelector('#input').value = ''; document.activeElement.blur()")
        key("z")
        p.wait(f"{turns} === 2 && !{g}.querySelector('#btn-redo').hidden", 10)
        key("z")
        p.wait(f"{turns} === 1", 10)
        key("y")
        p.wait(f"{turns} === 2", 10)
        key("z", shift=True)
        p.wait(f"{turns} === 3 && {g}.querySelector('#btn-redo').hidden", 10)
        # 輸入框有字時 Ctrl+Z 是輸入框自己的復原
        p.js(f"{g}.querySelector('#input').value = '還沒送出'; {g}.querySelector('#input').focus()")
        p.wait(f"document.activeElement === {g}.querySelector('#input')", 5)
        key("z")
        time.sleep(0.5)
        self.assertEqual(p.js(turns), 3, p.js(f"JSON.stringify({{active: document.activeElement?.id, value: {g}.querySelector('#input').value}})"))
        p.js(f"{g}.querySelector('#input').value = ''")
        # Ctrl+S：儲存紀錄視窗；另存一份、再玩一回合、從主選單的「讀取紀錄」讀回來、覆蓋、刪除
        key("s")
        p.wait(f"{g}.querySelector('#dlg-saves').open", 5)
        p.set_value("#scr-game #save-name", "UI測試存檔")
        p.click("#scr-game #btn-save")
        row = f"[...{g}.querySelectorAll('#save-list .save')].find(r => r.textContent.includes('UI測試存檔'))"
        p.wait(row, 10)
        p.screenshot(SHOTS / "14_saves.png")
        p.js(f"{g}.querySelector('#dlg-saves').close()")
        api("/api/turn", {"action": "等待", "target": "here"})
        self.go("menu")
        p = self.go("game")
        p.wait(f"{turns} === 4", 20)
        self.nav(p, "game", '[data-panel="saves"]')
        p.wait("!document.querySelector('#scr-menu').hidden && !document.querySelector('#scr-menu [data-name=\"saves\"]').hidden", 10)
        mrow = "[...document.querySelectorAll('#scr-menu #save-list .save')].find(r => r.textContent.includes('UI測試存檔'))"
        p.wait(mrow, 10)
        p.js(f"{mrow}.querySelector('button.primary').click()")
        p.wait(f"!document.querySelector('#scr-game').hidden && {turns} === 3", 10)
        self.nav(p, "game", "#btn-savegame")
        p.wait(row, 10)
        p.js(f"{row}.querySelector('[data-op=\"overwrite\"]').click()")
        p.wait(f"{g}.querySelector('#status-msg').textContent === '已存檔：UI測試存檔'", 10)
        p.js(f"{row}.querySelector('[data-op=\"delete\"]').click()")
        p.wait(f"!{row}", 10)
        p.js(f"{g}.querySelector('#dlg-saves').close()")
        self.api_new()
        self.no_errors(p)

    def test_4c_new_game_steps(self):
        """開新局三步：選世界（只有一個也要顯示）→ 選劇本（卡片）→ 選主角（清單＋預覽）；步驟列可以點回去。"""
        p = self.go("menu")
        p.click('#mainnav [data-panel="new"]')
        step = "document.querySelector('#scr-menu .step:not([hidden])').dataset.step"
        p.wait(f"{step} === 'world' && document.querySelectorAll('#new-worlds .pick').length === {_paths.world_count()}", 10)
        self.assertTrue(p.js("document.querySelector('#new-steps [data-step=scenario]').disabled"))
        p.click(f'#new-worlds .pick[data-id="{_paths.WORLD}"]')
        p.wait(f"{step} === 'scenario' && document.querySelectorAll('#new-scens .pick').length === 2", 10)
        self.assertFalse(p.js("document.querySelector('#new-steps [data-step=world]').disabled"))
        self.assertEqual(p.js("document.querySelector('#new-steps [data-step=world] small').textContent"), "赤焰龍谷")
        self.assertEqual(p.js("getComputedStyle(document.querySelector('#new-steps [data-step=world] b'), '::after').content"), "none")   # 不標「（改）」
        self.assertIn("接續", p.js("document.querySelector('#new-scens').textContent"))
        p.screenshot(SHOTS / "11a_new_scenario.png")
        p.click(f'#new-scens .pick[data-id="{_paths.SID}"]')
        p.wait(f"{step} === 'hero' && !document.querySelector('#new-preview').hidden", 10)
        self.assertIn("起始地點", p.js("document.querySelector('#new-preview').textContent"))
        heroes = p.js("[...document.querySelectorAll('#new-heroes .hero:not(.custom)')].map(b => b.dataset.id)")
        self.assertGreater(len(heroes), 1)
        p.click(f'#new-heroes .hero[data-id="{heroes[1]}"]')
        p.wait(f"document.querySelector('#new-heroes .hero.chosen').dataset.id === '{heroes[1]}'", 5)
        p.screenshot(SHOTS / "11b_new_hero.png")
        p.click("#new-steps [data-step=scenario]")
        p.wait(f"{step} === 'scenario'", 5)
        # 0.11.0：自創主角（空白人物卡表單，描述欄位依世界的 sheet.desc）→ 開新局，主角是自己寫的人
        p.click(f'#new-scens .pick[data-id="{_paths.SID}"]')
        p.wait(f"{step} === 'hero'", 10)
        p.click("#new-heroes .hero.custom")
        p.wait("!document.querySelector('#new-custom').hidden && document.querySelectorAll('#custom-desc [data-desc]').length > 0", 10)
        self.assertTrue(p.js("document.querySelector('#new-name-row').hidden"))
        p.set_value("#custom-name", "流浪劍客")
        p.set_value("#custom-brief", "背著斷劍的旅人")
        p.screenshot(SHOTS / "11c_custom_hero.png")
        p.click("#btn-new")
        p.wait("!document.querySelector('#scr-game').hidden", 10)
        g = "document.querySelector('#scr-game')"
        p.wait(f"{g}.querySelector('#player-name').textContent === '流浪劍客'", 20)
        # 測試伺服器是離線模式＝無 AI 的版面：沒有輸入模式切換、重寫敘事與建議按鈕
        self.assertTrue(p.js(f"{g}.querySelector('#composer').classList.contains('no-ai')"))
        self.assertEqual(p.js(f"getComputedStyle({g}.querySelector('#input-mode')).display"), "none")
        self.assertEqual(p.js(f"getComputedStyle({g}.querySelector('#btn-reroll')).display"), "none")
        # 主角的詳細資訊有「匯出人物卡」
        p.click("#scr-game #player-name")
        p.wait(f"{g}.querySelector('#menu-pop .pop-item.extra')")
        p.js(f"[...{g}.querySelectorAll('#menu-pop .pop-item.extra')].find(b => b.textContent.startsWith('詳細資訊')).click()")
        p.wait(f"{g}.querySelector('#dlg-card').open && !{g}.querySelector('#card-export').hidden", 5)
        p.js(f"{g}.querySelector('#dlg-card').close()")
        self.srv.api("/api/new", {"scenario": _paths.SID})
        self.no_errors(p)

    def test_4d_new_game_worlds(self):
        """有兩個世界時兩張卡片；只有一個劇本的世界也要選劇本，開始後玩的是那個劇本。"""
        n = _paths.world_count() + 1
        dst = _paths.DATA / "worlds" / "mini"
        shutil.copytree(_paths.TESTS / "fixtures" / "worlds" / "mini", dst)
        self.addCleanup(shutil.rmtree, dst, True)
        p = self.go("menu")
        p.click('#mainnav [data-panel="new"]')
        step = "document.querySelector('#scr-menu .step:not([hidden])').dataset.step"
        p.wait(f"{step} === 'world' && document.querySelectorAll('#new-worlds .pick').length === {n}", 10)
        p.screenshot(SHOTS / "11c_new_world.png")
        p.click('#new-worlds .pick[data-id="mini"]')
        p.wait(f"{step} === 'scenario' && document.querySelectorAll('#new-scens .pick').length === 1", 10)
        p.click('#new-scens .pick[data-id="mini.night"]')
        p.wait(f"{step} === 'hero' && !document.querySelector('#new-preview').hidden", 10)
        self.assertEqual(p.js("document.querySelector('#new-steps [data-step=scenario] small').textContent"), "Night Watch")
        p.click("#new-steps [data-step=world]")
        p.wait(f"{step} === 'world'", 5)
        p.click('#new-worlds .pick[data-id="mini"]')
        p.wait(f"{step} === 'scenario'", 5)
        p.click('#new-scens .pick[data-id="mini.night"]')
        p.wait(f"{step} === 'hero'", 5)
        p.js("LB.confirm = async () => true")
        p.click("#btn-new")
        p.wait("!document.querySelector('#scr-game').hidden", 15)
        self.assertEqual(self.srv.api("/api/current")["scenario_id"], "mini.night")
        self.srv.api("/api/new", {"scenario": _paths.SID})
        self.no_errors(p)

    def test_5_workshop(self):
        p = self.ws_home()
        self.assertIn("赤焰龍谷", p.js("document.querySelector('#scr-workshop #home-worlds').innerText"))
        p.screenshot(SHOTS / "05_workshop_home.png")
        p = self.ws_edit(_paths.WORLD)
        self.assertEqual(p.js("document.querySelector('#scr-workshop #world-title').textContent"), "赤焰龍谷")
        # 驗證結果（{ok, errors:[{file, path, field_path, msg}]}）：範例世界通過，分頁沒有紅點
        p.wait("document.querySelector('#scr-workshop #val-summary').textContent.startsWith('驗證通過')", 10)
        tabs = p.js("[...document.querySelectorAll('#scr-workshop #tabs .tab')].map(b => b.dataset.tab)")
        self.assertEqual(len(tabs), 14)   # 0.13.0：「AI 新增」移到世界設定的進階
        self.assertEqual(p.js("[...document.querySelectorAll('#scr-workshop #tabs .tab-group')].map(g => g.dataset.group).join()"),
                         "world,content,play,scenario")
        self.assertEqual(p.js("document.querySelectorAll('#scr-workshop #tabs .tab.invalid').length"), 0)
        # 0.13.0：工坊的 AI 輔助在沒有 AI 時停用並說明原因，名稱旁的骰子不顯示
        p.wait("document.querySelector('#scr-workshop #btn-ai-fill').disabled", 10)
        self.assertIn("AI 還沒就緒", p.js("document.querySelector('#scr-workshop #btn-ai-polish').title"))
        self.assertTrue(p.js("document.querySelector('#scr-workshop').classList.contains('no-ai')"))
        # 逐一打開每個分頁；有清單的分頁（角色、地點、劇本）再逐一打開左邊的每一項。表單都要畫得出來、沒有錯誤
        opened = 0
        for tab in tabs:
            p.click(f'#scr-workshop #tabs [data-tab="{tab}"]')
            p.wait(f"document.querySelector('#scr-workshop #tabs [data-tab=\"{tab}\"]').classList.contains('active') && !document.querySelector('#scr-workshop #editor').hidden", 10)
            if tab in ("items", "moves", "enemies", "actions", "events", "keywords", "quests"):   # 0.14.1：清單也在左側欄
                p.wait(f"document.querySelector('#scr-workshop #doc-path').textContent.endsWith('{tab}.json')"
                       " && !!document.querySelector('#scr-workshop #tree .lpanel.items')", 10)
                self.assertFalse(p.js("document.querySelector('#scr-workshop #side').hidden"))
            if tab == "calendar":   # 季節和規則同一個檔案，等表單換掉再截圖；0.14.1 新增「星期與假日」
                p.wait("document.querySelector('#scr-workshop #editor').textContent.includes('星期與假日')", 10)
            keys = p.js("[...document.querySelectorAll('#scr-workshop #tree .litem[data-key]')].map(b => b.dataset.key)") or [None]
            for k in keys:
                with self.subTest(tab=tab, node=k):
                    if k:
                        p.click(f'#scr-workshop #tree .litem[data-key="{k}"]')
                        p.wait(f"document.querySelector('#scr-workshop #tree .litem[data-key=\"{k}\"]').classList.contains('active')", 10)
                    # 清單：打開第一筆的表單（分頁剛切換時，上一個分頁的清單可能還在畫面上，元素隨時會被換掉）
                    p.js("document.querySelector('#scr-workshop .litem')?.click()")
                    if k is None or k == keys[0]:   # 每個分頁一張（0.13.0 版面整理前後對照）
                        p.screenshot(SHOTS / f"06_workshop_{tab}.png")
                    opened += 1
                    self.no_errors(p)
                    if tab != "scenarios":
                        continue
                    # 劇本：逐一打開每個子分頁；「劇本專屬」再逐一打開第二排的每個檔案
                    for sub in p.js("[...document.querySelectorAll('#scr-workshop #subtabs .subtab')].map(b => b.dataset.sub)"):
                        p.click(f'#scr-workshop #subtabs [data-sub="{sub}"]')
                        p.wait(f"document.querySelector('#scr-workshop #subtabs [data-sub=\"{sub}\"]')?.classList.contains('active')", 10)
                        chips = p.js("[...document.querySelectorAll('#scr-workshop #subtabs .chip')].map(b => b.dataset.key)") if sub == "local" else []
                        for ck in chips:
                            p.click(f'#scr-workshop #subtabs .chip[data-key="{ck}"]')
                            p.wait(f"document.querySelector('#scr-workshop #subtabs .chip[data-key=\"{ck}\"]')?.classList.contains('active')", 10)
                            p.js("document.querySelector('#scr-workshop .litem')?.click()")
                            self.no_errors(p)
                        p.js("document.querySelector('#scr-workshop .litem')?.click()")
                        opened += 1
                        self.no_errors(p)
        self.assertGreater(opened, 20)
        # 世界設定不顯示行動預設耗時（舊資料仍相容，只是表單不列）
        p.click('#scr-workshop #tabs [data-tab="world"]')
        p.wait("document.querySelector('#scr-workshop [data-fp=\"setting\"]')", 10)
        self.assertFalse(p.js("!!document.querySelector('#scr-workshop [data-fp=\"default_action_time\"]')"))
        p.screenshot(SHOTS / "06_workshop.png")
        self.go("menu")
        self.no_errors(p)

    def test_6b_workshop_ai_and_conditions(self):
        """0.11.0：工坊欄位旁的「AI」（預覽框；離線時說明原因）與「條件…」（下拉組合 ⇄ 運算式；看不懂的維持文字）。"""
        wid = "UI測試世界AI"
        wdir = _paths.DATA / "worlds" / wid
        shutil.rmtree(wdir, ignore_errors=True)
        self.addCleanup(shutil.rmtree, wdir, True)
        w = "document.querySelector('#scr-workshop')"
        p = self.ws_home()
        p.click("#scr-workshop #btn-new-world")
        p.wait(f"{w}.querySelector('#dlg-new').open")
        p.set_value("#scr-workshop #new-name", wid)
        p.set_value("#scr-workshop #new-from", "赤焰龍谷", "change")
        p.click("#scr-workshop #new-ok")
        p.wait(f"{w}.querySelector('#world-title').textContent === '{wid}' && {w}.querySelector('.field[data-fp=\"setting\"] .ai-btn')", 15)
        p.click('#scr-workshop .field[data-fp="setting"] .ai-btn')
        p.wait(f"{w}.querySelector('#dlg-ai').open", 5)
        p.click("#scr-workshop #ai-go")
        p.wait(f"{w}.querySelector('#ai-note').textContent.includes('模型')", 10)   # 離線：模型尚未就緒
        self.assertTrue(p.js(f"{w}.querySelector('#ai-apply').disabled"))
        p.click("#scr-workshop #ai-close")
        # 0.14.1：AI 補齊／潤飾也看得到表格裡的文字格子（季節說明、陣營說明），名稱與 ID 不交給 AI
        p.click('#scr-workshop #tabs [data-tab="factions"]')
        p.wait(f"{w}.querySelector('#doc-body .field[data-fp=\"factions\"] td[data-fp$=\".desc\"]')", 10)
        keys = [k for k, _ in p.js("Workshop.aiFields()")]
        self.assertTrue(any(k.startswith("factions.") and k.endswith(".desc") for k in keys), keys)
        self.assertFalse(any(k.endswith(".name") or k.endswith(".id") for k in keys), keys)
        label = next(lb for k, lb in p.js("Workshop.aiFields()") if k.endswith(".desc"))
        self.assertIn("・", label)
        # 條件產生器：事件的條件
        p.click('#scr-workshop #tabs [data-tab="events"]')
        p.wait(f"{w}.querySelector('.litem')", 10)
        p.js(f"{w}.querySelector('.litem').click()")
        when = '#scr-workshop .itemform .field[data-fp="when"] input'
        p.wait(f"document.querySelector('{when}')", 5)
        p.set_value(when, "flags.巨龍已討伐 and inv.治療藥水 >= 2")
        p.click('#scr-workshop .itemform .field[data-fp="when"] .cond-btn')
        p.wait(f"{w}.querySelector('#dlg-cond').open && {w}.querySelectorAll('#cond-rows .cond-row').length === 2", 5)
        p.screenshot(SHOTS / "19_condition.png")
        p.set_value("#scr-workshop #cond-join", "or", "change")
        p.click("#scr-workshop #cond-ok")
        p.wait(f"document.querySelector('{when}').value === 'flags.巨龍已討伐 or inv.治療藥水 >= 2'", 5)
        p.set_value(when, "(flags.a or flags.b) and flags.c")
        p.click('#scr-workshop .itemform .field[data-fp="when"] .cond-btn')
        p.wait(f"{w}.querySelector('#dlg-cond').open && !{w}.querySelector('#cond-unknown').hidden", 5)
        p.click("#scr-workshop #cond-close")
        self.no_errors(p)

    def test_6d_workshop_week_schedule(self):
        """0.14.1：星期與假日、休息日行程、AI 排行程、地點開放條件的表單（複製星見學園來看）。"""
        wid = "UI測試世界星期"
        wdir = _paths.DATA / "worlds" / wid
        shutil.rmtree(wdir, ignore_errors=True)
        self.addCleanup(shutil.rmtree, wdir, True)
        w = "document.querySelector('#scr-workshop')"
        p = self.ws_home()
        p.click("#scr-workshop #btn-new-world")
        p.wait(f"{w}.querySelector('#dlg-new').open")
        p.set_value("#scr-workshop #new-name", wid)
        p.set_value("#scr-workshop #new-from", "星見學園", "change")
        p.click("#scr-workshop #new-ok")
        p.wait(f"{w}.querySelector('#world-title').textContent === '{wid}' && !{w}.querySelector('#frame').hidden && {w}.querySelector('#doc-path').textContent.endsWith('world.json')", 15)
        p.click('#scr-workshop #tabs [data-tab="calendar"]')
        p.wait(f"{w}.querySelector('#editor').textContent.includes('星期與假日') && {w}.querySelector('tr[data-fp^=\"calendar.week.\"]')", 10)
        self.assertEqual(p.js(f"{w}.querySelectorAll('tr[data-fp^=\"calendar.week.\"]').length"), 7)
        self.assertEqual(p.js(f"{w}.querySelectorAll('tr[data-fp^=\"calendar.holidays.\"]').length"), 6)
        self.assertEqual(p.js(f"{w}.querySelector('[data-fp=\"calendar.week_start\"] select').value"), "0")
        p.js(f"{w}.querySelector('tr[data-fp^=\"calendar.week.\"]').scrollIntoView()")
        p.screenshot(SHOTS / "06_workshop_week.png")
        # 人物：平日行程、休息日行程、AI 排行程
        p.click('#scr-workshop #tabs [data-tab="characters"]')
        p.wait(f"{w}.querySelector('#tree [data-path=\"chr_葉山千鶴.json\"]')", 10)
        p.click('#scr-workshop #tree [data-path="chr_葉山千鶴.json"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('chr_葉山千鶴.json') && {w}.querySelector('tr[data-fp^=\"schedule.rest.\"]')", 10)
        self.assertEqual(p.js(f"[...{w}.querySelectorAll('tr[data-fp^=\"schedule.rest.\"]')].map(r => r.dataset.fp).sort().join()"),
                         "schedule.rest.default,schedule.rest.午後,schedule.rest.白天,schedule.rest.黃昏")
        self.assertFalse(p.js(f"[...{w}.querySelectorAll('tr[data-fp^=\"schedule.\"]')].some(r => /^schedule\\.(rest|ai)$/.test(r.dataset.fp))"))
        p.js(f"{w}.querySelector('tr[data-fp^=\"schedule.rest.\"]').scrollIntoView()")
        p.screenshot(SHOTS / "06_workshop_rest_schedule.png")
        # 改平日行程的一格，休息日行程與 ai 不能被吃掉
        p.click('#scr-workshop #tree [data-path="chr_白川詩織.json"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('chr_白川詩織.json') && {w}.querySelector('[data-fp=\"schedule.ai\"] select')", 10)
        self.assertEqual(p.js(f"{w}.querySelector('[data-fp=\"schedule.ai\"] select').value"), "true")
        self.no_errors(p)
        # 地點：開放條件有「條件…」按鈕
        p.click('#scr-workshop #tabs [data-tab="locations"]')
        p.wait(f"{w}.querySelector('#tree [data-path=\"loc_教室.json\"]')", 10)
        p.click('#scr-workshop #tree [data-path="loc_教室.json"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('loc_教室.json') && {w}.querySelector('[data-fp=\"open\"] input')", 10)
        self.assertEqual(p.js(f"{w}.querySelector('[data-fp=\"open\"] input').value"), "not time.rest")
        self.assertTrue(p.js(f"!!{w}.querySelector('[data-fp=\"open\"] .cond-btn')"))
        self.no_errors(p)

    def test_6e_workshop_widths_and_preset(self):
        """0.14.1：表格的短欄位不平均撐滿；0.15.0：預設風格的文字直接顯示在說書人口氣，修改後變成自訂。"""
        wid = "UI測試世界風格"
        wdir = _paths.DATA / "worlds" / wid
        shutil.rmtree(wdir, ignore_errors=True)
        self.addCleanup(shutil.rmtree, wdir, True)
        w = "document.querySelector('#scr-workshop')"
        p = self.ws_home()
        p.click("#scr-workshop #btn-new-world")
        p.wait(f"{w}.querySelector('#dlg-new').open")
        p.set_value("#scr-workshop #new-name", wid)
        p.set_value("#scr-workshop #new-from", "赤焰龍谷", "change")
        p.click("#scr-workshop #new-ok")
        p.wait(f"{w}.querySelector('#world-title').textContent === '{wid}' && !{w}.querySelector('#frame').hidden && {w}.querySelector('#doc-path').textContent.endsWith('world.json')", 15)
        # 規則 › 人物卡欄位 › 描述：名稱欄不到表格寬度的一半
        p.click('#scr-workshop #tabs [data-tab="rules"]')
        p.wait(f"{w}.querySelector('tr[data-fp^=\"sheet.desc.\"]')", 10)
        ratio = p.js(f"(() => {{ const tr = {w}.querySelector('tr[data-fp^=\"sheet.desc.\"]'); const td = tr.querySelector('td[data-fp$=\".name\"]');"
                     " return td.getBoundingClientRect().width / tr.closest('table').getBoundingClientRect().width; })()")
        self.assertLess(ratio, 0.5)
        # 世界設定：選了預設風格，說書人口氣直接顯示風格的文字；一修改就變成自訂（0.15.0）
        sel = f"{w}.querySelector('.field[data-fp=\"narration.preset\"] select')"
        sty = f"{w}.querySelector('[name=\"narration.style\"]')"
        p.click('#scr-workshop #tabs [data-tab="world"]')
        p.wait(sel, 10)
        p.js(f"(() => {{ const s = {sel}; s.value = s.options[1].value; s.dispatchEvent(new Event('change', {{ bubbles: true }})); }})()")
        p.wait(f"{sty}.value.length > 0", 10)
        text = p.js(f"{sty}.value")
        self.assertTrue(p.js(f"{sel}.value"))
        p.js(f"(() => {{ const t = {sty}; t.value += '\\n多寫雨聲'; t.dispatchEvent(new Event('input', {{ bubbles: true }})); }})()")
        self.assertEqual(p.js(f"{sel}.value"), "")
        self.assertEqual(p.js(f"{sty}.value"), text + "\n多寫雨聲")
        # 約 1 秒後存檔：檔案裡是全文、沒有 preset
        for _ in range(50):
            nar = json.loads((wdir / "world.json").read_text(encoding="utf-8")).get("narration", {})
            if "多寫雨聲" in nar.get("style", ""):
                break
            time.sleep(0.2)
        self.assertEqual(nar.get("style"), text + "\n多寫雨聲")
        self.assertFalse(nar.get("preset"))
        world = lambda: json.loads((wdir / "world.json").read_text(encoding="utf-8"))   # noqa: E731

        def until_file(fn, what):
            for _ in range(50):
                try:
                    if fn(world()):
                        return
                except (KeyError, IndexError, TypeError, ValueError):
                    pass
                time.sleep(0.2)
            self.fail(what)

        # 地點 ↑↓（0.15.0）：連接圖固定在最上面；上移寫進 order.locations
        p.click('#scr-workshop #tabs [data-tab="locations"]')
        p.wait(f"{w}.querySelectorAll('#tree .litem[data-path^=\"loc_\"]').length >= 2", 10)
        second = p.js(f"{w}.querySelectorAll('#tree .litem[data-path^=\"loc_\"]')[1].dataset.path")
        p.click(f'#scr-workshop #tree .litem[data-path="{second}"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('{second}')", 10)
        p.click('#scr-workshop #tree [data-op="down"]')
        p.click('#scr-workshop #tree [data-op="up"]')
        p.click('#scr-workshop #tree [data-op="up"]')
        lid = second[4:-5]
        until_file(lambda d: d["order"]["locations"][0] == lid, "地點上移沒有寫進 order.locations")
        p.wait(f"{w}.querySelectorAll('#tree .litem[data-path^=\"loc_\"]')[0]?.dataset.path === '{second}'", 10)
        self.assertEqual(p.js(f"{w}.querySelector('#tree .litem').dataset.path"), "workshop_layout.json")
        # 時段：↓ 調順序、開始時刻（0.15.0）
        p.click('#scr-workshop #tabs [data-tab="calendar"]')
        sf = f"{w}.querySelector('.field[data-fp=\"calendar.time_slots\"]')"
        p.wait(sf, 10)
        names = p.js(f"[...{sf}.querySelectorAll('.crow:not(.head) input.c-name')].map(x => x.value)")
        p.js(f"{sf}.querySelector('.crow:not(.head) button[title=\"下移\"]').click()")
        n = len(names)
        p.js(f"(() => {{ const ins = [...{sf}.querySelectorAll('input.c-start')]; ins.forEach((x, i) => {{"
             f" x.value = String(Math.floor(i * 24 / {n})).padStart(2, '0') + ':00'; x.dispatchEvent(new Event('input', {{ bubbles: true }})); }}); }})()")
        want = [names[1], names[0], *names[2:]]
        until_file(lambda d: [s[0] for s in d["calendar"]["time_slots"]] == want and all(len(s) == 3 for s in d["calendar"]["time_slots"]),
                   "時段順序或開始時刻沒有存檔")
        self.assertEqual(world()["calendar"]["time_slots"][0][2], "00:00")
        # 時刻格式錯誤：欄位標紅，不存檔
        p.js(f"(() => {{ const x = {sf}.querySelector('input.c-start'); x.value = '25:00'; x.dispatchEvent(new Event('input', {{ bubbles: true }})); }})()")
        self.assertTrue(p.js(f"{sf}.querySelector('.counts').classList.contains('bad')"))
        p.js(f"(() => {{ const x = {sf}.querySelector('input.c-start'); x.value = '00:00'; x.dispatchEvent(new Event('input', {{ bubbles: true }})); }})()")
        # 季節：新增後，月份的季節選單一打開就有（不必重新整理）
        sea = f"{w}.querySelector('.field[data-fp=\"calendar.seasons\"]')"
        p.js(f"[...{sea}.querySelectorAll('button.add')].find(b => b.textContent.includes('新增一列')).click()")
        p.wait(f"{sea}.querySelector('tr[data-fp=\"calendar.seasons.\"] input')", 10)
        p.js(f"(() => {{ const x = {sea}.querySelector('tr[data-fp=\"calendar.seasons.\"] input'); x.value = '測試季'; x.dispatchEvent(new Event('input', {{ bubbles: true }})); }})()")
        ms = f"{w}.querySelector('tr[data-fp=\"calendar.months.0\"] td[data-fp$=\".season\"] select')"
        p.js(f"{ms}.dispatchEvent(new Event('focus'))")   # 背景分頁的 focus() 不一定觸發 focus 事件
        self.assertIn("測試季", p.js(f"[...{ms}.options].map(o => o.value)"))
        self.no_errors(p)

    def test_6c_workshop_refs(self):
        """0.11.0：改 ID（預覽會改的地方，檔案跟著改名）、刪除時改指向其他地點。在複製出來的測試世界裡做。"""
        wid = "UI測試世界引用"
        wdir = _paths.DATA / "worlds" / wid
        shutil.rmtree(wdir, ignore_errors=True)
        self.addCleanup(shutil.rmtree, wdir, True)
        w = "document.querySelector('#scr-workshop')"
        p = self.ws_home()
        p.click("#scr-workshop #btn-new-world")
        p.wait(f"{w}.querySelector('#dlg-new').open")
        p.set_value("#scr-workshop #new-name", wid)
        p.set_value("#scr-workshop #new-from", "赤焰龍谷", "change")
        p.click("#scr-workshop #new-ok")
        p.wait(f"{w}.querySelector('#world-title').textContent === '{wid}' && !{w}.querySelector('#frame').hidden && {w}.querySelector('#doc-path').textContent.endsWith('world.json')", 15)
        p.click('#scr-workshop #tabs [data-tab="locations"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('workshop_layout.json') && {w}.querySelector('#tree [data-path=\"loc_神殿.json\"]')", 10)
        p.click('#scr-workshop #tree [data-path="loc_神殿.json"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('loc_神殿.json') && {w}.querySelector('#btn-rename').hidden", 10)
        p.click('#scr-workshop #tree [data-op="rename"]')   # 0.14.0：改 ID、刪除在左邊的清單面板
        p.wait(f"{w}.querySelector('#dlg-refs').open", 5)
        p.set_value("#scr-workshop #refs-new", "大神殿")
        p.wait(f"{w}.querySelectorAll('#refs-list li').length >= 2 && !{w}.querySelector('#refs-ok').disabled", 10)
        self.assertIn("loc_大神殿.json", p.js(f"{w}.querySelector('#refs-list').textContent"))
        p.screenshot(SHOTS / "20_rename_id.png")
        p.click("#scr-workshop #refs-ok")
        p.wait(f"!{w}.querySelector('#dlg-refs').open && {w}.querySelector('#doc-path').textContent.endsWith('loc_大神殿.json')", 10)
        self.assertFalse((wdir / "loc_神殿.json").exists())
        self.assertIn("大神殿", appinfo.read_text(wdir / "loc_村莊廣場.json"))
        self.assertTrue(p.js(f"{w}.querySelector('#tree .litem.active')?.dataset.path === 'loc_大神殿.json'"))
        p.click('#scr-workshop #tree [data-op="del"]')
        p.wait(f"{w}.querySelector('#dlg-refs').open", 5)
        p.set_value("#scr-workshop #refs-mode", "retarget", "change")
        p.set_value("#scr-workshop #refs-target", "北門哨站", "change")
        p.wait(f"{w}.querySelector('#refs-summary').textContent.includes('北門哨站')", 10)
        p.click("#scr-workshop #refs-ok")
        p.wait(f"!{w}.querySelector('#dlg-refs').open", 10)
        self.assertFalse((wdir / "loc_大神殿.json").exists())
        village = json.loads(appinfo.read_text(wdir / "loc_村莊廣場.json"))
        self.assertEqual([e["to"] for e in village["exits"]], ["北門哨站"])   # 指向北門哨站的出口原本就有：只留一個
        # 0.11.1：物品改名稱時固定原本的 ID；「改 ID」一起改用到它的地方（0.14.0：物品改成清單面板）
        p.click('#scr-workshop #tabs [data-tab="items"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('items.json') && {w}.querySelector('.lpanel.items .litem')", 10)
        p.js(f"[...{w}.querySelectorAll('.lpanel.items .litem')].find(b => b.querySelector('.lname').textContent === '治療藥水').click()")
        p.wait(f"{w}.querySelector('.itemform input[name=\"name\"]')?.value === '治療藥水'", 5)
        p.set_value('#scr-workshop .itemform input[name="name"]', "紅色藥水")
        self.assertEqual(p.js(f"{w}.querySelector('.itemform input[name=\"id\"]').value"), "治療藥水")

        def item(pred):
            return next((x for x in json.loads(appinfo.read_text(wdir / "items.json")) if pred(x)), None)
        end = time.monotonic() + 8
        while not item(lambda x: x.get("name") == "紅色藥水"):
            if time.monotonic() > end:
                self.fail("等待自動存檔逾時：物品改名")
            time.sleep(0.1)
        self.assertEqual(item(lambda x: x.get("name") == "紅色藥水").get("id"), "治療藥水")
        p.click('#scr-workshop .lpanel.items [data-op="rename"]')
        p.wait(f"{w}.querySelector('#dlg-refs').open", 5)
        p.set_value("#scr-workshop #refs-new", "紅色藥水")
        p.wait(f"{w}.querySelectorAll('#refs-list li').length >= 2 && !{w}.querySelector('#refs-ok').disabled", 10)
        p.click("#scr-workshop #refs-ok")
        p.wait(f"!{w}.querySelector('#dlg-refs').open", 10)
        self.assertEqual(item(lambda x: x.get("name") == "紅色藥水").get("id"), "紅色藥水")
        self.assertIn('"紅色藥水"', appinfo.read_text(wdir / "scn_集結啟程.json"))   # 開場物品跟著改
        self.nav(p, "workshop", "#btn-workshop")   # 「☰」→「自訂工坊」回到首頁
        p.wait(f"!{w}.querySelector('#home').hidden", 10)
        self.no_errors(p)

    def test_6_workshop_autosave(self):
        """工坊：自動存檔、撤銷／重做、還原到開啟時、陣營立場表、驗證錯誤標紅欄位、劇本的新元件。
        在複製出來的測試世界裡修改，結束時刪掉。"""
        wid = "UI測試世界"
        wdir = _paths.DATA / "worlds" / wid
        shutil.rmtree(wdir, ignore_errors=True)
        self.addCleanup(shutil.rmtree, wdir, True)
        w = "document.querySelector('#scr-workshop')"
        p = self.ws_home()
        p.click("#scr-workshop #btn-new-world")
        p.wait(f"{w}.querySelector('#dlg-new').open")
        p.set_value("#scr-workshop #new-name", wid)
        p.set_value("#scr-workshop #new-from", "赤焰龍谷", "change")
        p.click("#scr-workshop #new-ok")
        p.wait(f"{w}.querySelector('#world-title').textContent === '{wid}' && !{w}.querySelector('#frame').hidden && {w}.querySelector('#doc-path').textContent.endsWith('world.json')", 15)
        p.js("LB.confirm = async () => true")

        def world_json():
            return json.loads(appinfo.read_text(wdir / "world.json"))

        def stance(a, b):
            fs = {f["name"]: f.get("stances", {}) for f in world_json()["factions"]}
            return fs[a].get(b) or fs[b].get(a) or "中立"

        def wait_file(cond, what):
            end = time.monotonic() + 8
            while not cond():
                if time.monotonic() > end:
                    self.fail("等待自動存檔逾時：" + what)
                time.sleep(0.1)

        # 陣營立場表（陣營分頁）：4 個陣營 → 6 格；改精靈—矮人為敵對，約 1 秒後自動存檔
        p.click('#scr-workshop #tabs [data-tab="factions"]')
        p.wait(f"{w}.querySelector('.stances select')", 10)
        self.assertEqual(p.js(f"{w}.querySelectorAll('.stances select').length"), 6)
        p.set_value('#scr-workshop .stances select[data-pair="精靈|矮人"]', "敵對", "change")
        self.assertFalse(p.js(f"{w}.querySelector('#dirty').hidden"))       # 存檔中…
        wait_file(lambda: stance("精靈", "矮人") == "敵對", "立場")
        p.wait(f"{w}.querySelector('#dirty').hidden && !{w}.querySelector('#btn-undo').disabled")
        p.js(f"{w}.querySelector('.stances').scrollIntoView({{block: 'center'}})")
        p.screenshot(SHOTS / "06_workshop_stances.png")
        p.click("#scr-workshop #btn-undo")                                    # 撤銷 → 檔案回到原樣
        wait_file(lambda: stance("精靈", "矮人") == "中立", "撤銷")
        p.wait(f"!{w}.querySelector('#btn-redo').disabled")
        p.js("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'y', ctrlKey: true}))")   # Ctrl+Y 重做
        wait_file(lambda: stance("精靈", "矮人") == "敵對", "重做")
        p.wait(f"!{w}.querySelector('#btn-revert').disabled")
        p.click("#scr-workshop #btn-revert")                                  # 還原到開啟時
        wait_file(lambda: stance("精靈", "矮人") == "中立", "還原到開啟時")
        p.wait(f"{w}.querySelector('#btn-revert').disabled")
        # 地點：連接圖畫出所有地點；拖曳後位置存進 workshop_layout.json，點一下（沒拖動）打開那個地點
        p.click('#scr-workshop #tabs [data-tab="locations"]')
        p.wait(f"{w}.querySelectorAll('svg.locmap .mnode').length === 11 && {w}.querySelectorAll('svg.locmap .edge').length > 5", 10)
        p.screenshot(SHOTS / "10_location_map.png")

        def center(sel):
            r = p.js(f"(() => {{ const b = document.querySelector('{sel}').getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; }})()")
            return r[0], r[1]

        def mouse(kind, x, y):
            p.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "buttons": 1 if kind != "mouseReleased" else 0, "clickCount": 1})

        node = '#scr-workshop svg.locmap .mnode[data-id="神殿"]'
        for attempt in range(3):   # 合成的滑鼠事件偶爾沒被當成拖曳（瀏覽器還在處理上一個畫面）：位置沒變就重拖
            before = p.js(f"document.querySelector('{node}').getAttribute('transform')")
            x, y = center(node)
            mouse("mousePressed", x, y)
            for s in range(1, 6):
                mouse("mouseMoved", x + 12 * s, y + 8 * s)
            mouse("mouseReleased", x + 60, y + 40)
            try:
                p.wait(f"document.querySelector('{node}').getAttribute('transform') !== {json.dumps(before)}", 2)
                break
            except Exception:
                if attempt == 2:
                    raise
        layout = wdir / "workshop_layout.json"
        wait_file(lambda: layout.is_file() and len(json.loads(appinfo.read_text(layout))["locations"]) == 11, "連接圖位置")
        x, y = center(node)
        mouse("mousePressed", x, y)
        mouse("mouseReleased", x, y)
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('loc_神殿.json')", 10)
        self.no_errors(p)
        # 角色：清單面板（0.14.0）：左邊一個人物一列（名稱＋簡介，配角另外標示），右邊是那個人物的表單
        def open_chars():
            p.click('#scr-workshop #tabs [data-tab="rules"]')
            p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('world.json')", 10)
            p.click('#scr-workshop #tabs [data-tab="characters"]')
            p.wait(f"{w}.querySelectorAll('#tree .litem').length === 8 && {w}.querySelector('#doc-path').textContent.includes('chr_')", 10)
            return p.js(f"[...{w}.querySelectorAll('#tree .litem')].map(b => b.dataset.path.replace(/^chr_|\\.json$/g, ''))")

        def open_char(cid):
            p.click(f'#scr-workshop #tree .litem[data-path="chr_{cid}.json"]')
            p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('chr_{cid}.json') && {w}.querySelector('#tree .litem.active')?.dataset.path === 'chr_{cid}.json'", 10)
        ids = open_chars()
        self.assertIn("配角", p.js(f"{w}.querySelector('#tree .litem[data-path=\"chr_霍格.json\"] .lbrief').textContent"))
        open_char("莉莉絲")
        legends = p.js(f"[...{w}.querySelectorAll('#doc-body fieldset > legend')].map(l => l.firstChild.textContent.trim())")
        order = [legends.index(x) for x in ("描述", "狀態", "能力值", "技能")]   # 人物卡欄位的順序（0.14.0）
        self.assertEqual(order, sorted(order), legends)
        p.set_value('#scr-workshop #doc-body [data-fp="age"] input', "120")
        chr_file = wdir / "chr_莉莉絲.json"
        wait_file(lambda: json.loads(appinfo.read_text(chr_file))["age"] == 120, "人物的年齡")
        # 生日：世界有月份時選月＋填日，存成 [月, 日]
        bd = '#scr-workshop #doc-body [data-fp="birthday"] .monthday'
        p.set_value(f"{bd} input", "15")
        p.set_value(f"{bd} select", "3", "change")
        wait_file(lambda: json.loads(appinfo.read_text(chr_file)).get("birthday") == [3, 15], "人物的生日")
        self.assertIn("（主要）", p.js(f"getComputedStyle({w}.querySelector('#doc-body [data-fp=\"factions\"] .multi label.primary'), '::after').content"))
        # 戰鬥：招式多選，可以直接「＋新增招式」（存進 moves.json 並勾起來）
        p.js("LB.prompt = async () => '冰錐術'")
        p.click('#scr-workshop #doc-body [data-fp="moves"] .multi button.add')
        p.wait(f"[...{w}.querySelectorAll('#doc-body [data-fp=\"moves\"] .multi input:checked')].some(c => c.value === '冰錐術')", 5)
        wait_file(lambda: json.loads(appinfo.read_text(chr_file)).get("moves") == ["火球術", "杖擊", "冰錐術"], "新增招式")
        self.assertIn("冰錐術", [m["name"] for m in json.loads(appinfo.read_text(wdir / "moves.json"))])
        # 改了簡介：存檔後左邊清單的摘要跟著換
        p.set_value('#scr-workshop #doc-body [data-fp="brief"] input', "表單改的簡介")
        wait_file(lambda: json.loads(appinfo.read_text(chr_file)).get("brief") == "表單改的簡介", "簡介")
        p.wait(f"{w}.querySelector('#tree .litem[data-path=\"chr_莉莉絲.json\"] .lbrief')?.textContent.includes('表單改的簡介')", 10)
        p.screenshot(SHOTS / "09_characters.png")
        # 驗證錯誤標紅：在工坊外把人物的陣營改成不存在的陣營 → 分頁、清單那一列紅點，列出問題，「陣營」欄位標紅
        orig = appinfo.read_text(chr_file)
        data = json.loads(orig)
        data["factions"] = ["不存在的陣營"]
        chr_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        p.click("#scr-workshop #btn-validate")
        p.wait(f"{w}.querySelector('#val-summary').classList.contains('bad')", 10)
        open_chars()
        open_char("莉莉絲")
        p.wait(f"{w}.querySelector('#doc-body [data-fp=\"factions\"].invalid') && !{w}.querySelector('#doc-issues').hidden", 10)
        self.assertTrue(p.js(f"{w}.querySelector('#tabs [data-tab=\"characters\"]').classList.contains('invalid')"))
        self.assertTrue(p.js(f"{w}.querySelector('#tree .litem[data-path=\"chr_莉莉絲.json\"]').classList.contains('invalid')"))
        p.screenshot(SHOTS / "06_workshop_invalid.png")
        chr_file.write_text(orig, encoding="utf-8")
        p.click("#scr-workshop #btn-validate")
        p.wait(f"{w}.querySelector('#val-summary').textContent.startsWith('驗證通過')", 10)
        open_chars()
        p.wait(f"!{w}.querySelector('#doc-body .invalid')", 10)
        # 新增人物：清單多一列並打開它；「刪除」先開處理引用的對話框
        p.js("LB.prompt = async () => '新來的'")
        p.click('#scr-workshop #tree [data-add="chr_"]')
        p.wait(f"{w}.querySelectorAll('#tree .litem').length === 9 && {w}.querySelector('#doc-path').textContent.endsWith('chr_新來的.json')", 10)
        self.assertTrue((wdir / "chr_新來的.json").is_file())
        p.js("LB.confirm = async () => true")
        p.click('#scr-workshop #tree [data-op="del"]')
        p.wait(f"{w}.querySelector('#dlg-refs').open && {w}.querySelector('#refs-summary').textContent", 10)   # 刪除前選擇怎麼處理引用
        p.click("#scr-workshop #refs-ok")
        p.wait(f"{w}.querySelectorAll('#tree .litem').length === 8", 10)
        self.assertFalse((wdir / "chr_新來的.json").exists())
        # 複製：所有欄位一起複製，ID 從新名稱產生
        open_char("霍格")
        p.js("LB.prompt = async () => '霍格二號'")
        p.click('#scr-workshop #tree [data-op="copy"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('chr_霍格二號.json')", 10)
        copy = json.loads(appinfo.read_text(wdir / "chr_霍格二號.json"))
        self.assertEqual((copy["id"], copy["name"], copy.get("minor")), ("霍格二號", "霍格二號", True))
        p.click('#scr-workshop #tree [data-op="del"]')
        p.wait(f"{w}.querySelector('#dlg-refs').open && {w}.querySelector('#refs-summary').textContent", 10)
        p.click("#scr-workshop #refs-ok")
        p.wait(f"{w}.querySelectorAll('#tree .litem').length === 8", 10)
        # ↑↓ 調整順序：寫進 world.json 的 order.characters
        open_char(ids[0])
        p.click('#scr-workshop #tree [data-op="down"]')
        wait_file(lambda: json.loads(appinfo.read_text(wdir / "world.json")).get("order", {}).get("characters", [None, None])[1] == ids[0], "人物排序")
        self.no_errors(p)
        # 劇本：物品數量元件、開局即同行；赤焰龍谷有月份 → 開局日期是「月（下拉，月份物件的名稱）／日」
        p.click('#scr-workshop #tabs [data-tab="scenarios"]')
        p.wait(f"{w}.querySelector('#tree .litem[data-scen=\"集結啟程\"]')", 10)
        p.click('#scr-workshop #tree .litem[data-scen="集結啟程"]')
        p.wait(f"{w}.querySelector('#tree .litem[data-scen=\"集結啟程\"].active')", 10)
        p.click('#scr-workshop #tree [data-op="up"]')   # 劇本上移：寫進 world.json 的 order.scenarios
        wait_file(lambda: json.loads(appinfo.read_text(wdir / "world.json")).get("order", {}).get("scenarios") == ["集結啟程", "屠龍遠征"], "劇本排序")
        p.wait(f"{w}.querySelector('#tree .litem').dataset.scen === '集結啟程'", 10)
        p.click('#scr-workshop #tree .litem[data-scen="集結啟程"]')
        p.wait(f"!{w}.querySelector('#subtabs').hidden && {w}.querySelector('#doc-title').textContent.startsWith('集結啟程')", 10)
        p.click('#scr-workshop #subtabs [data-sub="start"]')
        p.wait(f"{w}.querySelector('[data-fp=\"start.items\"] .counts select')")
        self.assertFalse(p.js(f"!!{w}.querySelector('[data-fp=\"opening\"]')"))   # 開場白在「基本與開場白」
        self.assertEqual(p.js(f"{w}.querySelector('[data-fp=\"start.items\"] .counts select').value"), "治療藥水")
        self.assertTrue(p.js(f"!!{w}.querySelector('[data-fp=\"start.party\"] .multi') && !!{w}.querySelector('[data-fp=\"start.date\"]')"))
        self.assertEqual(p.js(f"{w}.querySelector('[data-fp=\"start.month\"] select').selectedOptions[0].textContent"), "紅葉月")
        self.assertFalse(p.js(f"!!{w}.querySelector('[data-fp=\"start.day_of_year\"]')"))
        p.set_value('#scr-workshop [data-fp="start.items"] .counts input[type=number]', "3")
        wait_file(lambda: json.loads(appinfo.read_text(wdir / "scn_集結啟程.json"))["start"]["items"] == {"治療藥水": 3, "金幣": 30}, "起始物品")
        p.js(f"{w}.querySelector('[data-fp=\"start.month\"]').scrollIntoView({{block: 'center'}})")
        p.screenshot(SHOTS / "06_workshop_scenario.png")
        scn = lambda sid: json.loads(appinfo.read_text(wdir / f"scn_{sid}.json"))  # noqa: E731
        # 出場人物的「只在這個劇本改」：不必寫 JSON
        p.click('#scr-workshop #subtabs [data-sub="cast"]')
        p.wait(f"{w}.querySelector('td[data-fp=\"cast.0.override\"] .sub-btn')", 10)
        p.click('#scr-workshop td[data-fp="cast.0.override"] .sub-btn')
        p.wait(f"{w}.querySelector('dialog.sub[open] [data-fp=\"override.age\"] input')", 5)
        p.set_value('#scr-workshop dialog.sub[open] [data-fp="override.age"] input', "40")
        p.js(f"{w}.querySelector('dialog.sub[open]').close()")
        wait_file(lambda: scn("集結啟程")["cast"][0] == {"id": "亞瑟", "age": 40}, "出場人物覆寫")
        self.assertIn("改了 1 項", p.js(f"{w}.querySelector('td[data-fp=\"cast.0.override\"] .sub-btn').textContent"))
        # 章節接續：接在哪些劇本之後是勾選；繼承「全部」勾了存成 true，其他選項變灰
        p.click('#scr-workshop #tree .litem[data-scen="屠龍遠征"]')
        p.wait(f"{w}.querySelector('#tree .litem[data-scen=\"屠龍遠征\"].active') && {w}.querySelector('#doc-title').textContent.startsWith('屠龍遠征')", 10)
        p.click('#scr-workshop #subtabs [data-sub="continue"]')
        p.wait(f"{w}.querySelector('[data-fp=\"inherit.skills\"] input.all')", 10)
        self.assertTrue(p.js(f"{w}.querySelector('[data-fp=\"continues\"] input[value=\"集結啟程\"]').checked"))
        self.assertTrue(p.js(f"{w}.querySelector('[data-fp=\"inherit.skills\"] input.all').checked"))
        self.assertTrue(p.js(f"{w}.querySelector('[data-fp=\"inherit.skills\"] input:not(.all)').disabled"))
        p.screenshot(SHOTS / "13_scenario_continue.png")
        p.click('#scr-workshop [data-fp="inherit.skills"] input.all')
        p.click('#scr-workshop [data-fp="inherit.skills"] input[value="劍術"]')
        wait_file(lambda: scn("屠龍遠征")["inherit"]["skills"] == ["劍術"], "繼承技能")
        # 劇本專屬：第二排的檔案；複製與刪除劇本（0.14.0：在左邊的清單面板）
        p.click('#scr-workshop #subtabs [data-sub="local"]')
        p.wait(f"{w}.querySelectorAll('#subtabs .chip').length >= 4", 10)
        p.screenshot(SHOTS / "13_scenario_local.png")
        p.click('#scr-workshop #tree [data-op="copy"]')
        p.wait(f"{w}.querySelector('#dlg-new').open && {w}.querySelector('#new-from').value === '屠龍遠征'", 5)
        p.set_value("#scr-workshop #new-name", "測試副本")
        p.js(f"{w}.querySelector('#new-name').focus()")         # 在名稱欄按 Enter＝建立（原本會按到「取消」）
        for kind in ("keyDown", "keyUp"):
            p.call("Input.dispatchKeyEvent", {"type": kind, "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13,
                                              **({"text": "\r"} if kind == "keyDown" else {})})
        p.wait(f"{w}.querySelector('#tree .litem[data-scen=\"測試副本\"].active')", 10)
        self.assertTrue((wdir / "scn_測試副本__chr_馬可.json").is_file())
        p.js("LB.confirm = async () => true")
        p.js("LB.alert = async () => {}")
        p.click('#scr-workshop #tree [data-op="del"]')
        p.wait(f"!{w}.querySelector('#tree .litem[data-scen=\"測試副本\"]')", 10)
        self.assertEqual(sorted(x.name for x in wdir.glob("scn_測試副本*")), [])
        self.no_errors(p)
        # 表格每一列的刪除、上移、下移在最左邊
        p.click('#scr-workshop #tabs [data-tab="factions"]')
        p.wait(f"{w}.querySelector('.table tr[data-fp] > td')", 10)
        self.assertTrue(p.js(f"{w}.querySelector('.table tr[data-fp] > td').classList.contains('ops')"))
        self.assertEqual(p.js(f"[...{w}.querySelector('.table tr[data-fp] > td.ops').children].map(b => b.textContent).join('')"), "✕↑↓")
        # 改 ID 在表格下方的工具列（0.14.0，取代每一列的按鈕）：先選一列才能按
        self.assertFalse(p.js(f"!!{w}.querySelector('.table td[data-fp$=\".$rename\"]')"))
        self.assertTrue(p.js(f"{w}.querySelector('.table-tools [data-op=\"rename\"]').disabled"))
        p.click('#scr-workshop .table tr[data-fp] td:not(.ops) input')
        self.assertFalse(p.js(f"{w}.querySelector('.table-tools [data-op=\"rename\"]').disabled"))
        # 物品、關鍵字：清單面板（0.14.0，原本是一張表格）；新增的名稱不重複
        def file_json(name):
            return json.loads(appinfo.read_text(wdir / name))
        p.click('#scr-workshop #tabs [data-tab="items"]')
        p.wait(f"{w}.querySelector('.lpanel.items .litem') && {w}.querySelector('.itemform [data-fp=\"desc\"] textarea')", 10)
        n_items = len(file_json("items.json"))
        p.set_value('#scr-workshop .itemform [data-fp="desc"] textarea', "清單裡改的描述")
        wait_file(lambda: file_json("items.json")[0]["desc"] == "清單裡改的描述", "物品描述")
        p.wait(f"{w}.querySelector('.lpanel.items .litem.active .lbrief').textContent.includes('清單裡改的描述')", 5)
        p.click('#scr-workshop .lpanel.items [data-op="add"]')
        p.click('#scr-workshop .lpanel.items [data-op="add"]')
        wait_file(lambda: [x["name"] for x in file_json("items.json")[n_items:]] == ["新物品", "新物品2"], "新增物品")
        p.screenshot(SHOTS / "11_items.png")
        # 0.12.0：刪除物品先問怎麼處理用到它的地方，按「刪除」才從清單拿掉
        p.click('#scr-workshop .lpanel.items [data-op="del"]')
        p.wait(f"{w}.querySelector('#dlg-refs').open && {w}.querySelector('#refs-summary').textContent", 10)
        self.assertIn("物品", p.js(f"{w}.querySelector('#refs-title').textContent"))
        p.click("#scr-workshop #refs-ok")
        p.wait(f"!{w}.querySelector('#dlg-refs').open", 10)
        wait_file(lambda: [x["name"] for x in file_json("items.json")[n_items:]] == ["新物品"], "刪除物品")
        p.wait(f"{w}.querySelector('.lpanel.items .litem')", 10)
        p.click('#scr-workshop #tabs [data-tab="keywords"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('keywords.json') && {w}.querySelector('.lpanel.items .litem')", 10)
        kw = file_json("keywords.json")
        i = next(k for k, e in enumerate(kw) if e.get("type") == "secret")
        p.js(f"{w}.querySelector('.lpanel.items .litem[data-i=\"{i}\"]').click()")   # 可能捲在清單外：用程式點
        p.wait(f"{w}.querySelector('.lpanel.items .litem.active')?.dataset.i === '{i}' && {w}.querySelector('.itemform [data-fp=\"reveal.keys\"]')", 5)
        p.screenshot(SHOTS / "11_keyword_more.png")
        p.set_value('#scr-workshop .itemform [data-fp="keys"] input', "甲, 乙")
        wait_file(lambda: file_json("keywords.json")[i]["keys"] == ["甲", "乙"], "關鍵字")
        self.no_errors(p)
        # 行動：搜尋、篩選；綁定技能是一般欄位（不是 JSON）
        p.click('#scr-workshop #tabs [data-tab="actions"]')
        p.wait(f"{w}.querySelector('#doc-path').textContent.endsWith('actions.json') && {w}.querySelector('.litem') && {w}.querySelector('.lsearch')", 10)
        visible = f"[...{w}.querySelectorAll('.litem')].filter(b => !b.hidden).map(b => b.querySelector('.lname').textContent)"
        p.set_value("#scr-workshop .lsearch", "請教")
        p.wait(f"{visible}.length === 2", 5)
        self.assertEqual(p.js(visible), ["請教劍術", "請教元素魔法"])
        p.set_value("#scr-workshop .lsearch", "")
        p.set_value("#scr-workshop .lfilter", p.js(f"[...{w}.querySelector('.lfilter').options].find(o => o.text === '綁定技能').value"), "change")
        p.wait(f"{visible}.includes('自主修練') && !{visible}.includes('邀請同行')", 5)
        self.assertIn("顯示", p.js(f"{w}.querySelector('.lcount').textContent"))
        p.js(f"[...{w}.querySelectorAll('.litem')].find(b => b.querySelector('.lname').textContent === '請教劍術').click()")
        p.wait(f"{w}.querySelector('[data-fp=\"skill.id\"] select')?.value === '劍術'", 5)
        self.assertTrue(p.js(f"{w}.querySelector('[data-fp=\"skill.teach\"] input').checked"))
        p.screenshot(SHOTS / "12_action_skill.png")
        p.set_value("#scr-workshop [data-fp=\"skill.min\"] input", "20")
        wait_file(lambda: next(a for a in file_json("actions.json") if a["name"] == "請教劍術")["skill"] == {"id": "劍術", "teach": True, "grow": 3, "min": 20}, "綁定技能")
        p.set_value("#scr-workshop .lfilter", "", "change")
        # 運算式：自動完成（Enter 選第一個）、即時檢查、「{…}」可用名稱
        p.click("#scr-workshop .litem")
        req = '#scr-workshop [data-fp="requires"] input'
        p.wait(f"document.querySelector('{req}')", 10)
        p.set_value(req, "player.魅")
        p.wait("document.querySelector('.ac-pop .ac-item')", 5)
        p.screenshot(SHOTS / "07_expr_autocomplete.png")
        p.js(f"document.querySelector('{req}').dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', bubbles: true}}))")
        p.wait(f"document.querySelector('{req}').value === 'player.魅力' && !document.querySelector('.ac-pop')", 5)
        p.set_value(req, "莉莉絲 in party")
        p.wait(f"document.querySelector('{req}').classList.contains('expr-bad')", 5)
        self.assertIn("莉莉絲", p.js(f"document.querySelector('{req}').nextElementSibling.textContent"))
        p.screenshot(SHOTS / "07_expr_error.png")
        p.set_value(req, "")
        p.click('#scr-workshop [data-fp="requires"] .names-btn')
        p.wait(f"{w}.querySelector('#dlg-names').open", 5)
        p.set_value("#scr-workshop #names-filter", "魅力")
        p.wait(f"{w}.querySelector('#names-list .nitem')", 5)
        p.screenshot(SHOTS / "07_expr_names.png")
        p.click("#scr-workshop #names-list .nitem")
        p.wait(f"!{w}.querySelector('#dlg-names').open && document.querySelector('{req}').value.includes('魅力')", 5)
        p.wait(f"!document.querySelector('{req}').classList.contains('expr-bad')", 5)
        # 長文字的大視窗：改了按確定就寫回欄位並自動存檔
        p.click('#scr-workshop #tabs [data-tab="world"]')
        p.wait(f"{w}.querySelector('[data-fp=\"setting\"] .long-btn')", 10)
        p.click('#scr-workshop [data-fp="setting"] .long-btn')
        p.wait(f"{w}.querySelector('#dlg-long').open", 5)
        p.set_value("#scr-workshop #long-text", "大視窗寫的世界觀")
        p.click('#scr-workshop #dlg-long button[value="ok"]')
        wait_file(lambda: world_json()["setting"] == "大視窗寫的世界觀", "大視窗")
        self.no_errors(p)
        # 規則：分級、標籤型狀態的選項與效果、模式的退出行動都在表格與小視窗裡編輯，不用手打 JSON
        p.click('#scr-workshop #tabs [data-tab="rules"]')
        attr = '#scr-workshop tr[data-fp="sheet.attrs.0"]'
        p.wait(f"document.querySelector('{attr} .sub-btn')", 10)
        self.assertEqual(p.js(f"document.querySelector('{attr} .sub-btn').textContent"), "孱弱・精悍・英勇・無雙")
        self.assertEqual(p.js(f"[...{w}.querySelectorAll('#doc-body :is(textarea, input)')].filter(e => /^\\s*[[{{]/.test(e.value)).length"), 0)
        p.click(f"{attr} .sub-btn")
        sub = "#scr-workshop dialog.sub[open]"
        p.wait(f"document.querySelector('{sub} td[data-fp=\"tiers.1.1\"] input')", 5)
        p.set_value(f'{sub} td[data-fp="tiers.1.1"] input', "強壯")
        p.screenshot(SHOTS / "08_rules_tiers.png")
        p.click(f"{sub} .btns button")
        wait_file(lambda: world_json()["sheet"]["attrs"][0]["tiers"][1] == [35, "強壯"], "分級")
        self.assertEqual(p.js(f"document.querySelector('{attr} .sub-btn').textContent"), "孱弱・強壯・英勇・無雙")
        p.click('#scr-workshop tr[data-fp="sheet.status.2"] .sub-btn')            # 異常狀態（標籤型）
        p.wait(f"document.querySelectorAll('{sub} tr[data-fp^=\"options.\"]').length === 4", 5)
        p.click(f'{sub} tr[data-fp="options.1"] .sub-btn')                         # 龍炎灼傷：持續與效果
        p.wait(f"document.querySelectorAll('{sub}').length === 2", 5)
        self.assertEqual(p.js(f"document.querySelectorAll('{sub}')[1].querySelector('tr[data-fp^=\"per_slot.\"] input').value"), "self.status.生命")
        p.screenshot(SHOTS / "08_rules_status_option.png")
        p.js(f"document.querySelectorAll('{sub}')[1].close(); document.querySelector('{sub}').close()")
        self.assertEqual(p.js(f"{w}.querySelector('td[data-fp=\"modes.0.exit.name\"] input').value"), "撤出龍巢")
        self.assertIn("下限效果", p.js("document.querySelector('#scr-workshop tr[data-fp=\"sheet.status.0\"] .sub-btn').textContent")
                      + "下限效果" * (not world_json()["sheet"]["status"][0].get("on_min")))
        self.no_errors(p)
        # 換回赤焰龍谷
        p = self.ws_edit(_paths.WORLD)
        p.wait(f"{w}.querySelector('#val-summary').textContent.startsWith('驗證通過')", 10)
        self.go("menu")
        self.no_errors(p)

    def test_7_workshop_home(self):
        """工坊首頁：複製世界（對話框預先選好來源）、重新命名、匯出、刪除到回收桶、從回收桶還原、永久刪除。"""
        wid = "首頁測試"
        wdir = _paths.DATA / "worlds" / wid
        shutil.rmtree(wdir, ignore_errors=True)
        self.addCleanup(shutil.rmtree, wdir, True)
        w = "document.querySelector('#scr-workshop')"
        p = self.ws_home()
        # 工坊首頁：主選單固定在左邊、標出「自訂工坊」；不在遊戲中時「儲存紀錄」不能按
        self.assertEqual(p.js("document.body.dataset.nav"), "docked")
        self.assertTrue(p.js("document.querySelector('#mainnav #btn-workshop').classList.contains('active')"))
        self.assertTrue(p.js("document.querySelector('#mainnav #btn-savegame').disabled"))
        self.assertEqual(p.js("document.querySelector('#mainnav #btn-continue .label').textContent"), "繼續遊戲")
        # 從範本新增：預先選好第一個範本、名稱用範本名稱；赤焰龍谷已經存在，自動改名成「赤焰龍谷（2）」之類
        p.click("#scr-workshop #btn-from-template")
        p.wait(f"{w}.querySelector('#dlg-new').open && {w}.querySelector('#new-from').value.startsWith('tpl:')", 5)
        self.assertFalse(p.js(f"{w}.querySelector('#new-desc').hidden"))
        tname = p.js(f"{w}.querySelector('#new-name').value")
        self.assertTrue(tname)
        p.click("#scr-workshop #new-ok")
        p.wait(f"{w}.querySelector('#world-title').textContent.startsWith('{tname}（')", 15)
        made = p.js(f"{w}.querySelector('#world-title').textContent")
        from game_scenario import make_id
        self.addCleanup(shutil.rmtree, _paths.DATA / "worlds" / make_id(made), True)
        self.assertTrue((_paths.DATA / "worlds" / make_id(made) / "world.json").is_file())
        p = self.ws_home()
        self.home_btn(p, _paths.WORLD, "button:nth-child(3)")   # 複製
        p.wait(f"{w}.querySelector('#dlg-new').open")
        self.assertEqual(p.js(f"{w}.querySelector('#new-from').value"), _paths.WORLD)
        self.assertEqual(p.js(f"{w}.querySelector('#new-name').value"), "赤焰龍谷的副本")
        p.set_value("#scr-workshop #new-name", wid)
        p.click("#scr-workshop #new-ok")
        p.wait(f"{w}.querySelector('#world-title').textContent === '{wid}'", 15)
        p = self.ws_home()
        card = f'#scr-workshop .wcard[data-id="{wid}"]'
        p.wait(f"!!document.querySelector('{card}')", 10)
        p.js("LB.prompt = async () => '改名後'")
        self.home_btn(p, wid, "button:nth-child(2)")
        p.wait(f"document.querySelector('{card} .title').textContent === '改名後'", 10)
        self.home_btn(p, wid, "button:nth-child(4)")   # 匯出
        p.wait(f"{w}.querySelector('#home-msg').textContent.startsWith('已匯出')", 10)
        exported = _paths.DATA / "exports" / "改名後.zip"
        self.addCleanup(exported.unlink, True)
        self.assertTrue(exported.is_file())
        p.screenshot(SHOTS / "05_workshop_home_export.png")
        p.js("LB.confirm = async () => true")
        self.home_btn(p, wid, "button.del")
        p.wait(f"!document.querySelector('{card}') && !{w}.querySelector('#home-trash').hidden", 10)
        self.assertFalse(wdir.exists())
        p.js(f"{w}.querySelector('#home-trash').open = true")
        p.screenshot(SHOTS / "05_workshop_trash.png")
        p.click("#scr-workshop #trash-list .trow button")   # 還原
        p.wait(f"!!document.querySelector('{card}')", 10)
        self.assertTrue((wdir / "world.json").is_file())
        self.home_btn(p, wid, "button.del")
        p.wait(f"!document.querySelector('{card}')", 10)
        p.click("#scr-workshop #trash-list .trow button.del")
        p.wait(f"{w}.querySelector('#home-trash').hidden", 10)
        self.go("menu")
        self.no_errors(p)

    def test_8_manual_relay(self):
        """0.11.0：敘事來源是手動拋接時，送出回合跳出拋接視窗（完整版標示、複製），貼回後成為這一回合的敘事；
        有敘事來源時輸入模式可以切換，記在這台電腦。另開一個伺服器與瀏覽器（設定檔不同）。"""
        tmp = _paths.temp_dir(None, "lbrelay_")
        cfg = appinfo.default_config()
        cfg["game"]["scenario"] = _paths.SID
        cfg["narrative"]["source"] = "manual"
        cfg["game"]["suggestions"] = "off"
        appinfo.write_json(tmp / "config.json", cfg)
        srv = AppServer("--port", "8793", "--config", str(tmp / "config.json"),
                        env={"LOREBOX_BIN": str(self.bin)}, log=_paths.OUT / "web_ui_relay_server.log")
        browser = None
        try:
            srv.api("/api/new", {"scenario": _paths.SID})
            browser = Browser(find_browser(), _paths.TEMP / "lbui_relay_browser")
            p = browser.page()
            p.goto(srv.url, "document.readyState === 'complete' && !document.querySelector('#scr-menu').hidden")
            p.js("LB.show('game')")
            g = "document.querySelector('#scr-game')"
            p.wait(f"{g}.querySelector('#player-name').textContent && !{g}.querySelector('#btn-send').disabled", 20)
            self.assertFalse(p.js(f"{g}.querySelector('#composer').classList.contains('no-ai')"))
            p.click('#scr-game #input-mode [data-mode="say"]')
            p.wait(f"{g}.querySelector('#input-mode [data-mode=\"say\"]').classList.contains('on')", 5)
            self.assertEqual(p.js("localStorage.getItem('lorebox.inputMode')"), "say")
            p.set_value("#scr-game #input", "這裡有什麼消息嗎？")
            p.click("#scr-game #btn-send")
            p.wait(f"{g}.querySelector('#dlg-relay').open && {g}.querySelector('#relay-prompt').value", 40)
            self.assertIn("完整版", p.js(f"{g}.querySelector('#relay-kind').textContent"))
            self.assertIn("這裡有什麼消息嗎", p.js(f"{g}.querySelector('#relay-prompt').value"))
            p.screenshot(SHOTS / "18_relay.png")
            p.set_value("#scr-game #relay-reply", "酒館老闆壓低聲音說，北方的山道最近不太平靜。")
            p.click("#scr-game #relay-send")
            p.wait(f"!{g}.querySelector('#dlg-relay').open && {g}.querySelector('#story').textContent.includes('山道最近不太平靜')", 15)
            p.wait(f"!{g}.querySelector('#btn-send').hidden", 15)
            # 第二回合接得上：只送這一回合
            p.set_value("#scr-game #input", "那我去看看")
            p.click("#scr-game #btn-send")
            p.wait(f"{g}.querySelector('#dlg-relay').open && {g}.querySelector('#relay-prompt').value", 40)
            self.assertIn("只有這一回合", p.js(f"{g}.querySelector('#relay-kind').textContent"))
            p.click("#scr-game #relay-reset")                                     # 開了新對話：立刻改送完整版
            p.wait(f"{g}.querySelector('#relay-kind').textContent.includes('完整版')", 10)
            p.click("#scr-game #relay-cancel")                                    # 取消＝整回合取消
            p.wait(f"!{g}.querySelector('#dlg-relay').open && !{g}.querySelector('#btn-send').hidden", 15)
            p.wait(f"{g}.querySelector('#input').value === '那我去看看'", 10)   # 重新整理之後才放回輸入框
            p.js("localStorage.removeItem('lorebox.inputMode')")
            self.no_errors(p)
        finally:
            if browser:
                browser.close()
            srv.stop()
            shutil.rmtree(tmp, ignore_errors=True)

if __name__ == "__main__":
    unittest.main()
