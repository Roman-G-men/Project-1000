# app/services/reporting/pdf.py
from io import BytesIO
from typing import List, Tuple
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle, KeepTogether
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.platypus import Spacer
from PIL import Image as PILImage

def _first_existing_path(paths: List[Path]) -> Path | None:
    for p in paths:
        if p and p.exists():
            return p
    return None

def _register_cyrillic_fonts() -> Tuple[str, str]:
    app_dir = Path(__file__).resolve().parents[2]
    assets_fonts = app_dir / "assets" / "fonts"

    dejavu_regular = _first_existing_path([assets_fonts / "DejaVuSans.ttf"])
    dejavu_bold = _first_existing_path([assets_fonts / "DejaVuSans-Bold.ttf"])
    if dejavu_regular and dejavu_bold:
        pdfmetrics.registerFont(TTFont("DejaVuSans", str(dejavu_regular)))
        pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", str(dejavu_bold)))
        registerFontFamily("DejaVuSans",
                           normal="DejaVuSans",
                           bold="DejaVuSans-Bold",
                           italic="DejaVuSans",
                           boldItalic="DejaVuSans-Bold")
        return "DejaVuSans", "DejaVuSans-Bold"

    sys_dejavu_regular = _first_existing_path([
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/local/share/fonts/DejaVuSans.ttf")
    ])
    sys_dejavu_bold = _first_existing_path([
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/local/share/fonts/DejaVuSans-Bold.ttf")
    ])
    if sys_dejavu_regular and sys_dejavu_bold:
        pdfmetrics.registerFont(TTFont("DejaVuSans", str(sys_dejavu_regular)))
        pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", str(sys_dejavu_bold)))
        registerFontFamily("DejaVuSans",
                           normal="DejaVuSans",
                           bold="DejaVuSans-Bold",
                           italic="DejaVuSans",
                           boldItalic="DejaVuSans-Bold")
        return "DejaVuSans", "DejaVuSans-Bold"

    win_arial_regular = Path("C:/Windows/Fonts/arial.ttf")
    win_arial_bold = Path("C:/Windows/Fonts/arialbd.ttf")
    mac_arial_regular = Path("/Library/Fonts/Arial.ttf")
    mac_arial_bold = Path("/Library/Fonts/Arial Bold.ttf")

    arial_regular = _first_existing_path([win_arial_regular, mac_arial_regular])
    arial_bold = _first_existing_path([win_arial_bold, mac_arial_bold])

    if arial_regular and arial_bold:
        pdfmetrics.registerFont(TTFont("Arial", str(arial_regular)))
        pdfmetrics.registerFont(TTFont("Arial-Bold", str(arial_bold)))
        registerFontFamily("Arial",
                           normal="Arial",
                           bold="Arial-Bold",
                           italic="Arial",
                           boldItalic="Arial-Bold")
        return "Arial", "Arial-Bold"

    return "Helvetica", "Helvetica-Bold"

BASE_FONT, BOLD_FONT = _register_cyrillic_fonts()

def _normalize_pil(img: PILImage.Image) -> PILImage.Image:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        bg = PILImage.new("RGBA", img.size, (255, 255, 255, 255))
        img = PILImage.alpha_composite(bg, img).convert("RGB")
    elif img.mode not in ("RGB",):
        img = img.convert("RGB")
    return img

def _pil_from_bytes(img_bytes: bytes) -> PILImage.Image:
    img = PILImage.open(BytesIO(img_bytes))
    img.load()
    return _normalize_pil(img)

def _pil_to_jpeg_bytes(img: PILImage.Image, max_px: int = 1600, quality: int = 85) -> bytes:
    img = img.copy()
    img.thumbnail((max_px, max_px), PILImage.LANCZOS)
    out = BytesIO()
    img.save(out, format="JPEG", quality=quality, optimize=True)
    return out.getvalue()

def _image_flowable_from_bytes(img_bytes: bytes, max_w=7*cm, max_h=7*cm) -> Image:
    pil = _pil_from_bytes(img_bytes)
    jpeg_bytes = _pil_to_jpeg_bytes(pil, max_px=1600, quality=85)
    pil = PILImage.open(BytesIO(jpeg_bytes))
    iw, ih = pil.size
    scale_w = max_w / iw
    scale_h = max_h / ih
    scale = min(scale_w, scale_h, 1.0)
    bio = BytesIO()
    pil.save(bio, format="JPEG", quality=85)
    bio.seek(0)
    return Image(bio, width=iw * scale, height=ih * scale)

from reportlab.platypus import Table
from reportlab.platypus import TableStyle

def _images_grid(photo_bytes_list: List[bytes], cols: int = 2, cell_w=7*cm, cell_h=7*cm) -> Table:
    cells = []
    row = []
    for b in photo_bytes_list:
        try:
            img_flow = _image_flowable_from_bytes(b, max_w=cell_w, max_h=cell_h)
        except Exception:
            continue
        row.append(img_flow)
        if len(row) == cols:
            cells.append(row)
            row = []
    if row:
        while len(row) < cols:
            row.append(Spacer(1, 0.1 * cm))
        cells.append(row)

    table = Table(cells, colWidths=[cell_w] * cols)
    table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return table

def build_pdf(report_data: dict) -> bytes:
    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        rightMargin=24, leftMargin=24, topMargin=24, bottomMargin=24
    )
    styles = getSampleStyleSheet()
    styles["Normal"].fontName = BASE_FONT
    styles["Title"].fontName = BOLD_FONT
    styles["Heading1"].fontName = BOLD_FONT
    styles["Heading2"].fontName = BOLD_FONT
    styles["Heading3"].fontName = BOLD_FONT

    styles.add(ParagraphStyle(
        name="Note",
        parent=styles["Normal"],
        fontName=BASE_FONT,
        fontSize=9,
        textColor=colors.grey
    ))

    story = []

    report_id = report_data.get("report_id", "")
    story.append(Paragraph("Диагностический отчёт", styles["Title"]))
    story.append(Spacer(1, 0.1 * cm))
    story.append(Paragraph(f"Отчёт № <b>{report_id}</b>", styles["Normal"]))
    story.append(Spacer(1, 0.3 * cm))

    meta = report_data.get("meta", {}) or {}
    story.extend([
        Paragraph(
            f"Авто: <b>{meta.get('plate','-')}</b> | Пробег: <b>{meta.get('mileage','-')} км</b><br/>"
            f"Режим: <b>{meta.get('mode_human','-')}</b> | Дата: <b>{meta.get('created_at','-')}</b>",
            styles["Normal"]
        ),
    ])

    tech = meta.get("technician", {}) or {}
    fio = tech.get("fio") or "-"
    shift = tech.get("shift") or ""
    username = tech.get("username") or ""
    uid = tech.get("user_id") or ""
    line = f"Исполнитель: <b>{fio}</b>"
    if shift:
        line += f" | Смена: <b>{shift}</b>"
    if username:
        line += f" | @{username}"
    if uid:
        line += f" | ID: {uid}"
    story.append(Paragraph(line, styles["Normal"]))

    pre_cmt = (meta.get("prework_comment") or "").strip()
    if pre_cmt:
        story.append(Paragraph(f"Комментарий перед началом: {pre_cmt}", styles["Note"]))

    story.append(Spacer(1, 0.4 * cm))

    rn = report_data.get("replace_now", [])
    story.append(Paragraph(f"К замене сейчас ({len(rn)}):", styles["Heading2"]))
    for item in rn:
        block = [Paragraph(f"• {item['question']} — <b>{item['answer_label']}</b>", styles["Normal"])]
        if item.get("note"):
            block.append(Paragraph(f"{item['note']}", styles["Note"]))
        photos = item.get("photo_bytes_list") or ([] if not item.get("photo_bytes") else [item["photo_bytes"]])
        if photos:
            block.append(Spacer(1, 0.15 * cm))
            try:
                block.append(_images_grid(photos, cols=2, cell_w=7*cm, cell_h=7*cm))
            except Exception:
                pass
        block.append(Spacer(1, 0.35 * cm))
        story.append(KeepTogether(block))

    att = report_data.get("attention", [])
    story.append(Spacer(1, 0.2 * cm))
    story.append(Paragraph(f"Под наблюдение ({len(att)}):", styles["Heading2"]))
    for item in att:
        block = [Paragraph(f"• {item['question']} — {item['answer_label']}", styles["Normal"])]
        if item.get("note"):
            block.append(Paragraph(f"{item['note']}", styles["Note"]))
        photos = item.get("photo_bytes_list") or ([] if not item.get("photo_bytes") else [item["photo_bytes"]])
        if photos:
            block.append(Spacer(1, 0.15 * cm))
            try:
                block.append(_images_grid(photos, cols=2, cell_w=7*cm, cell_h=7*cm))
            except Exception:
                pass
        block.append(Spacer(1, 0.1 * cm))
        story.append(KeepTogether(block))

    ok = report_data.get("ok", [])
    story.append(Spacer(1, 0.2 * cm))
    story.append(Paragraph(f"В норме ({len(ok)}):", styles["Heading2"]))
    for item in ok:
        block = [Paragraph(f"• {item['question']}", styles["Normal"])]
        if item.get("note"):
            block.append(Paragraph(f"{item['note']}", styles["Note"]))
        block.append(Spacer(1, 0.1 * cm))
        story.append(KeepTogether(block))

    comments = []
    for src in (rn, att, ok):
        for item in src:
            if item.get("note"):
                comments.append((item.get("category", ""), item["question"], item["note"]))
    if comments:
        story.append(Spacer(1, 0.3 * cm))
        story.append(Paragraph("Комментарии мастера", styles["Heading2"]))
        for cat, question, note in comments:
            title = f"{cat + ' — ' if cat else ''}{question}"
            story.append(Paragraph(f"• {title}", styles["Normal"]))
            story.append(Paragraph(f"{note}", styles["Note"]))
            story.append(Spacer(1, 0.1 * cm))

    doc.build(story)
    return buf.getvalue()