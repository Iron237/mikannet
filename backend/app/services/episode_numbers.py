"""正片集号与季内序号的换算。"""
import re
from math import isfinite


def season_episode_marker(filename: str) -> tuple[int, float] | None:
    """读取明确的 SxxExx 季内编号，保留旧文件名里的负号供调用方拒绝。"""
    match = re.search(r"(?<![A-Za-z0-9])S(\d{1,2})E(-?\d{1,4}(?:\.\d+)?)", filename, re.I)
    return (int(match[1]), float(match[2])) if match else None


def canonical_episode_number(number: float, *, ep_start: int | None,
                             eps_total: int | None, offset: int | None = None,
                             season_relative: bool = False) -> float | None:
    """把原始正片集号换算到条目编号，无法确认时留给人工匹配。

    订阅明示偏移优先。只有已知季内序号的来源才传 season_relative；
    连续编号与季内序号重叠时，不能用一个普通续作标题判断采用哪一种。
    """
    if not isfinite(number) or number <= 0:
        return None
    start = ep_start or 1
    if offset is not None:
        number -= offset
    elif season_relative:
        number += start - 1
    if number < start or (eps_total and number > start + eps_total - 1):
        return None
    return number
