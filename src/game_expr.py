"""劇本規則用的安全運算式求值器。

劇本作者在 JSON 裡寫的條件與數值公式（如 "npc.affection >= 30 and player.money > 10"）
都經由這裡求值。只允許算術、比較、邏輯、欄位存取與白名單函式，不會執行任意 Python。
"""
import ast
from collections.abc import Mapping
import operator
import random
import re

class ExprError(Exception):
    pass


class Flags(dict):
    """旗標表：讀取不存在的旗標時視為 False，劇本不必預先宣告每個旗標。"""


_BIN = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
}
_CMP = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
    ast.Gt: operator.gt, ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Not: operator.not_}
_CONSTS = {"true": True, "false": False, "True": True, "False": False, "none": None, "None": None}
_ALLOWED = (
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.Name, ast.Attribute,
    ast.Constant, ast.Call, ast.IfExp, ast.Load, ast.And, ast.Or, ast.List, ast.Tuple,
    *_BIN, *_CMP, *_UNARY,
)
_DICE_RE = re.compile(r"^\s*(\d+)\s*d\s*(\d+)\s*$", re.I)
_cache: dict[str, ast.Expression] = {}


def parse_dice(spec: str) -> tuple[int, int]:
    m = _DICE_RE.match(spec)
    if not m:
        raise ExprError(f"骰子格式錯誤：{spec!r}（應為 NdM，例如 2d6）")
    n, sides = int(m.group(1)), int(m.group(2))
    if not (1 <= n <= 100 and 2 <= sides <= 1000):
        raise ExprError(f"骰子數量超出範圍：{spec!r}")
    return n, sides


def roll_dice(spec: str, rng: random.Random) -> int:
    n, sides = parse_dice(spec)
    return sum(rng.randint(1, sides) for _ in range(n))


def _make_funcs(rng: random.Random) -> dict:
    return {
        "rand": lambda a, b: rng.randint(int(a), int(b)),
        "chance": lambda p: rng.random() < p,
        "roll": lambda spec: roll_dice(spec, rng),
        "min": min, "max": max, "abs": abs, "int": int, "round": round, "len": len,
        "clamp": lambda x, lo, hi: max(lo, min(hi, x)),
    }


_FUNC_NAMES = set(_make_funcs(random.Random()))


def compile_expr(src: str) -> ast.Expression:
    """解析並驗證運算式（結果快取）。載入劇本時呼叫，可提早發現錯字。"""
    tree = _cache.get(src)
    if tree is not None:
        return tree
    try:
        tree = ast.parse(str(src).strip(), mode="eval")
    except SyntaxError as e:
        raise ExprError(f"運算式語法錯誤：{src!r}") from e
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ExprError(f"運算式含不允許的語法（{type(node).__name__}）：{src!r}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _FUNC_NAMES or node.keywords:
                raise ExprError(f"運算式呼叫了不支援的函式：{src!r}（可用：{', '.join(sorted(_FUNC_NAMES))}）")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ExprError(f"運算式不可存取底線開頭的欄位：{src!r}")
    _cache[src] = tree
    return tree


def evaluate(src, ctx: dict, rng: random.Random | None = None):
    """求值。src 為數字或布林時直接回傳；ctx 是根命名空間（player、npc、flags…）。"""
    if isinstance(src, (int, float, bool)) or src is None:
        return src
    tree = compile_expr(src)
    try:
        return _Eval(ctx, _make_funcs(rng or random.Random()), src).visit(tree.body)
    except ExprError:
        raise
    except (TypeError, ValueError, ArithmeticError, LookupError, AttributeError, RecursionError) as e:
        # 任何沒被個別攔下的執行錯誤都變成運算式錯誤（規則錯誤），不讓回合變成伺服器錯誤
        raise ExprError(f"運算式執行失敗：{e}（運算式：{src!r}）") from e


class _Eval:
    def __init__(self, ctx: dict, funcs: dict, src: str):
        self.ctx, self.funcs, self.src = ctx, funcs, src

    def fail(self, msg: str):
        raise ExprError(f"{msg}（運算式：{self.src!r}）")

    def visit(self, node):
        method = getattr(self, "v_" + type(node).__name__, None)
        if method is None:
            self.fail(f"不支援的語法 {type(node).__name__}")
        return method(node)

    def v_Constant(self, n):
        return n.value

    def v_List(self, n):
        return [self.visit(e) for e in n.elts]

    v_Tuple = v_List

    def v_Name(self, n):
        if n.id in _CONSTS:
            return _CONSTS[n.id]
        if n.id in self.ctx:
            val = self.ctx[n.id]
            if val is None:
                self.fail(f"「{n.id}」在此情境下不存在")
            return val
        self.fail(f"未知的名稱「{n.id}」")

    def v_Attribute(self, n):
        base = self.visit(n.value)
        if isinstance(base, Mapping):
            if n.attr in base:
                return base[n.attr]
            if isinstance(base, Flags):
                return False
        self.fail(f"找不到欄位「{n.attr}」")

    def v_BinOp(self, n):
        left, right = self.visit(n.left), self.visit(n.right)
        if isinstance(n.op, ast.Mult) and any(isinstance(x, (str, list)) for x in (left, right)) \
                and any(isinstance(x, int) and x > 1000 for x in (left, right)):
            self.fail("文字或清單重複太多次（上限 1000）")
        try:
            return _BIN[type(n.op)](left, right)
        except ZeroDivisionError:
            self.fail("除以零")
        except TypeError as e:
            self.fail(f"型別錯誤：{e}")

    def v_UnaryOp(self, n):
        try:
            return _UNARY[type(n.op)](self.visit(n.operand))
        except TypeError as e:
            self.fail(f"型別錯誤：{e}")

    def v_BoolOp(self, n):
        if isinstance(n.op, ast.And):
            val = True
            for v in n.values:
                val = self.visit(v)
                if not val:
                    return val
            return val
        val = False
        for v in n.values:
            val = self.visit(v)
            if val:
                return val
        return val

    def v_Compare(self, n):
        left = self.visit(n.left)
        for op, comp in zip(n.ops, n.comparators):
            right = self.visit(comp)
            try:
                if not _CMP[type(op)](left, right):
                    return False
            except TypeError as e:
                self.fail(f"無法比較：{e}")
            left = right
        return True

    def v_IfExp(self, n):
        return self.visit(n.body) if self.visit(n.test) else self.visit(n.orelse)

    def v_Call(self, n):
        args = [self.visit(a) for a in n.args]
        try:
            return self.funcs[n.func.id](*args)
        except ExprError:
            raise
        except Exception as e:
            self.fail(f"函式 {n.func.id}() 執行失敗：{e}")


_TEMPLATE_RE = re.compile(r"\{([^{}]+)\}")


def render(template: str, ctx: dict, rng: random.Random | None = None) -> str:
    """把文字中的 {npc.name}、{player.money} 等替換成實際值。"""
    return _TEMPLATE_RE.sub(lambda m: str(evaluate(m.group(1), ctx, rng)), template or "")
