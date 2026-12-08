"""繁體中文介面輔助：全形字寬、時間長度、argparse 與 pydantic 訊息翻譯。"""

from __future__ import annotations

import argparse
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

STATUS = {
    "changed": "有變動",
    "unchanged": "無變動",
    "baseline": "建立基準",
    "skipped": "未到期",
    "failed": "失敗",
}

DELIVERY = {
    "dry-run": "預覽，未送出",
    "sent": "已送出",
    "skipped": "略過",
    "failed": "失敗",
}

CHANNEL = {"console": "主控台", "discord": "Discord", "line": "LINE"}

LEVEL = {
    "DEBUG": "除錯",
    "INFO": "資訊",
    "WARNING": "警告",
    "ERROR": "錯誤",
    "CRITICAL": "嚴重",
}


def width(text: str) -> int:
    """終端機顯示寬度：中日韓全形字佔兩格。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def ljust(text: str, size: int) -> str:
    return text + " " * max(0, size - width(text))


def duration(seconds: int) -> str:
    for unit, name in ((86400, "天"), (3600, "小時"), (60, "分鐘")):
        if seconds % unit == 0:
            return f"{seconds // unit} {name}"
    return f"{seconds} 秒"


# -- argparse ----------------------------------------------------------------------

_ARGPARSE = {
    "usage: ": "用法：",
    "positional arguments": "指令",
    "options": "選項",
    "show this help message and exit": "顯示說明後結束",
    "show program's version number and exit": "顯示版本後結束",
    "the following arguments are required: %s": "缺少必要參數：%s",
    "unrecognized arguments: %s": "無法辨識的參數：%s",
    "invalid choice: %(value)r (choose from %(choices)s)": "無效的選項 %(value)r（可用：%(choices)s）",
    "argument %(argument_name)s: %(message)s": "參數 %(argument_name)s：%(message)s",
    "invalid %(type)s value: %(value)r": "%(value)r 不是有效的 %(type)s 值",
    "expected one argument": "需要一個值",
    "%(prog)s: error: %(message)s\n": "%(prog)s：錯誤：%(message)s\n",
    "ambiguous option: %(option)s could match %(matches)s": "選項 %(option)s 不明確，可能是 %(matches)s",
    "not allowed with argument %s": "不能和參數 %s 同時使用",
}


def install_argparse_translations() -> None:
    """argparse 的內建訊息用 gettext 包起來，換成本地對照表即可翻譯。"""

    def translate(message: str) -> str:
        return _ARGPARSE.get(message, message)

    argparse._ = translate  # type: ignore[attr-defined]  # pyright: ignore[reportAttributeAccessIssue]


class ArgumentParser(argparse.ArgumentParser):
    """說明文字的段落標題改用全形冒號。"""

    def format_help(self) -> str:
        return re.sub(r"^(選項|可用指令):$", r"\1：", super().format_help(), flags=re.MULTILINE)


class HelpFormatter(argparse.HelpFormatter):
    """依終端機顯示寬度（全形字佔兩格）對齊選項說明。"""

    def add_argument(self, action: argparse.Action) -> None:
        if action.help is not argparse.SUPPRESS:
            invocations = [self._format_action_invocation(action)]
            invocations += [
                self._format_action_invocation(sub)
                for sub in self._iter_indented_subactions(action)
            ]
            length = max(width(i) for i in invocations) + self._current_indent
            self._action_max_length = max(self._action_max_length, length)
            self._add_item(self._format_action, [action])

    def _format_action(self, action: argparse.Action) -> str:
        help_position = min(self._action_max_length + 2, self._max_help_position)
        help_width = max(self._width - help_position, 11)
        action_width = help_position - self._current_indent - 2
        header = self._format_action_invocation(action)
        indent_first = 0
        if not action.help:
            header = " " * self._current_indent + header + "\n"
        elif width(header) <= action_width:
            header = " " * self._current_indent + ljust(header, action_width) + "  "
        else:
            header = " " * self._current_indent + header + "\n"
            indent_first = help_position
        parts = [header]
        if action.help and action.help.strip():
            lines = self._split_lines(self._expand_help(action), help_width)
            if lines:
                parts.append(" " * indent_first + lines[0] + "\n")
                parts += [" " * help_position + line + "\n" for line in lines[1:]]
        elif not header.endswith("\n"):
            parts.append("\n")
        parts += [self._format_action(sub) for sub in self._iter_indented_subactions(action)]
        return self._join_parts(parts)

    def add_usage(
        self,
        usage: str | None,
        actions: Any,
        groups: Any,
        prefix: str | None = None,
    ) -> None:
        super().add_usage(usage, actions, groups, prefix if prefix is not None else "用法：")


# -- pydantic --------------------------------------------------------------------------

_PYDANTIC = {
    "missing": "必填欄位",
    "extra_forbidden": "不認得的設定項目",
    "greater_than": "必須大於 {gt}",
    "greater_than_equal": "必須大於或等於 {ge}",
    "less_than": "必須小於 {lt}",
    "less_than_equal": "必須小於或等於 {le}",
    "too_short": "至少需要 {min_length} 項",
    "string_too_short": "至少需要 {min_length} 個字元",
    "string_pattern_mismatch": "格式不符（規則：{pattern}）",
    "literal_error": "只能是 {expected}",
    "int_parsing": "必須是整數",
    "int_type": "必須是整數",
    "int_from_float": "必須是整數",
    "float_parsing": "必須是數字",
    "float_type": "必須是數字",
    "bool_parsing": "必須是 true 或 false",
    "bool_type": "必須是 true 或 false",
    "string_type": "必須是文字",
    "list_type": "必須是清單",
    "dict_type": "必須是對應表（key: value）",
    "model_type": "必須是對應表（key: value）",
}


def pydantic_message(error: Mapping[str, Any]) -> str:
    kind = str(error.get("type", ""))
    if kind == "value_error":
        return str(error["msg"]).removeprefix("Value error, ")
    template = _PYDANTIC.get(kind)
    if template is None:
        return str(error["msg"])
    ctx: dict[str, Any] = dict(error.get("ctx") or {})
    try:
        return template.format(**ctx)
    except (KeyError, IndexError):
        return template
