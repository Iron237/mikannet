import re
from datetime import date


def library_period(year: int | None, season: str | None,
                    air_date: str | None) -> tuple[int | None, int | None]:
    """优先使用首播日，兼容只保存季度或年份的旧记录。"""
    raw_date = (air_date or "").strip().replace("/", "-")
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}", raw_date):
            raw_date += "-01"
        start = date.fromisoformat(raw_date[:10])
    except ValueError:
        pass
    else:
        return start.year, (start.month - 1) // 3 + 1

    match = re.fullmatch(r"([0-9]{4})[年 ]?([冬春夏秋])", (season or "").strip())
    if match and int(match[1]) > 0:
        return int(match[1]), "冬春夏秋".index(match[2]) + 1
    if year is not None and 1 <= year <= 9999:
        return year, None
    if re.fullmatch(r"[0-9]{4}", raw_date) and int(raw_date) > 0:
        return int(raw_date), None
    return None, None
