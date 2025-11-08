import pandas as pd
from io import BytesIO

def build_xlsx(report_rows: list[dict]) -> bytes:
    buf = BytesIO()
    df = pd.DataFrame(report_rows)
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, index=False, sheet_name="Диагностика")
    return buf.getvalue()