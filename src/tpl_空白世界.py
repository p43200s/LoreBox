# LoreBox 世界範本「空白世界」：由 tool_make_template.py 從世界資料夾產生。
# 純資料（以 ast.literal_eval 讀取，不會執行）；要修改請改世界後重新產生，不要手改這個檔案。
{
    'name': '空白世界',
    'description': '最小的起點：一個地點、一位主角、一個劇本，沒有自訂欄位與行動',
    'files': {
        'actions.json': [],
        'chr_主角.json': {'name': '主角', 'gender': '', 'age': 20},
        'loc_住處.json': {'name': '住處', 'indoor': True, 'desc': '（地點描述）'},
        'scn_第一章.json': {
            'name': '第一章',
            'description': '',
            'opening': '（開場白：故事從這裡開始。）',
            'start': {'location': '住處', 'day': 1, 'slot': 0},
            'playable': [{'id': '主角'}],
        },
        'world.json': {
            'name': '空白世界',
            'description': '',
            'setting': '（在這裡描述世界觀：時代、地點、風土人情。每回合都會給說書人。）',
            'narration': {'style': '（說書人的口氣與文風）'},
            'calendar': {'time_slots': [['清晨', '黎明'], ['上午', '早晨'], ['午後', '午後'], ['黃昏', '黃昏'], ['夜晚', '夜晚']]},
        },
    },
}
