import re

TIME_HHMM_RE = re.compile(r"^\d{1,2}:\d{2}$")


def format_operational_car_excel(val: str | None) -> str:
    s = (val or "").strip()
    if not s:
        return "Нет"
    if TIME_HHMM_RE.match(s):
        return f"до {s}"
    return s
