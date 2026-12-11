import re

from django.core.exceptions import ValidationError


IDENTIFICATION = r"01(?P<gtin>[0-9]{14})21[!-~]{13}"
UPD_CODE = re.compile(rf"(?P<identity>{IDENTIFICATION})")
SEPARATOR = r"(?:\x1d|<GS>)"
SCAN = re.compile(
    rf"(?:\]d2)?(?P<identity>{IDENTIFICATION}){SEPARATOR}"
    rf"91[!-~]{{4}}{SEPARATOR}92[!-~]{{44}}"
)


def has_valid_gtin(gtin):
    return bool(re.fullmatch(r"[0-9]{14}", gtin)) and sum(
        int(digit) * (1 if position % 2 == 0 else 3)
        for position, digit in enumerate(reversed(gtin))
    ) % 10 == 0


def read_codes(text, pattern, label, gtin):
    codes = set()
    for number, line in enumerate(text.split("\n"), start=1):
        line = line.strip(" \t\r")
        if not line:
            continue
        match = pattern.fullmatch(line)
        if not match:
            raise ValidationError(f"{label}, строка {number}. Код не читается или имеет неверный формат.")
        if match["gtin"] != gtin:
            raise ValidationError(f"{label}, строка {number}. GTIN не совпадает с выбранной строкой УПД.")
        code = match["identity"]
        if code in codes:
            raise ValidationError(f"{label}, строка {number}. Код указан повторно.")
        codes.add(code)
    if not codes:
        raise ValidationError(f"{label}. Укажите хотя бы один код.")
    return codes


def reconcile_codes(*, gtin, upd_codes, scans):
    if not has_valid_gtin(gtin):
        raise ValidationError("Введите GTIN из выбранной строки УПД с верной контрольной цифрой.")
    expected = read_codes(upd_codes, UPD_CODE, "Коды УПД", gtin)
    scanned = read_codes(scans, SCAN, "Сканирование", gtin)
    if scanned != expected:
        raise ValidationError(
            "Сканы расходятся с УПД. "
            f"Отсутствует кодов из УПД: {len(expected - scanned)}. "
            f"Лишних кодов: {len(scanned - expected)}."
        )
    return scanned
