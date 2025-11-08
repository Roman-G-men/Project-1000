import csv
from io import StringIO

def build_csv(report_rows: list[dict]) -> bytes:
    if not report_rows:
        report_rows = [{"Раздел": "", "Вопрос": "", "Ответ": ""}]
    fieldnames = list(report_rows[0].keys())
    out_str = StringIO()
    writer = csv.DictWriter(out_str, fieldnames=fieldnames)
    writer.writeheader()
    for r in report_rows:
        writer.writerow(r)
    return out_str.getvalue().encode("utf-8")