import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from docx import Document

from app.brand_style.interfaces.extractor import StyleExtractor
from app.document_intelligence.models import DocumentRepresentation


def _rgb_to_hex(rgb_value: object | None) -> str | None:
    if rgb_value is None:
        return None
    text = str(rgb_value).replace("RGBColor(", "").replace(")", "").strip()
    if not text:
        return None
    parts = [part.strip() for part in text.split(",") if part.strip()]
    if len(parts) != 3:
        return None
    try:
        red, green, blue = (int(part) for part in parts)
    except ValueError:
        return None
    return f"#{red:02x}{green:02x}{blue:02x}"


def _is_heading_style(style_name: str | None) -> bool:
    if not style_name:
        return False
    lowered = style_name.lower()
    return "heading" in lowered or lowered.startswith("заголовок")


def _most_common(counter: Counter[str | float]) -> str | float | None:
    if not counter:
        return None
    return counter.most_common(1)[0][0]


class DocxStyleExtractor(StyleExtractor):
    def extract(
        self,
        document_representation: DocumentRepresentation,
        *,
        file_bytes: bytes | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        if not file_bytes:
            return self._extract_from_representation(document_representation)

        suffix = Path(filename or "document.docx").suffix or ".docx"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name

        try:
            document = Document(tmp_path)
        finally:
            Path(tmp_path).unlink(missing_ok=True)

        fonts: set[str] = set()
        font_sizes: set[float] = set()
        text_colors: set[str] = set()
        heading_styles: set[str] = set()
        body_fonts: Counter[str] = Counter()
        heading_fonts: Counter[str] = Counter()
        body_sizes: Counter[float] = Counter()
        heading_sizes: Counter[float] = Counter()

        for paragraph in document.paragraphs:
            style_name = paragraph.style.name if paragraph.style is not None else None
            is_heading = _is_heading_style(style_name)
            if is_heading and style_name:
                heading_styles.add(style_name)
            for run in paragraph.runs:
                if run.font.name:
                    fonts.add(run.font.name)
                    if is_heading:
                        heading_fonts[run.font.name] += 1
                    else:
                        body_fonts[run.font.name] += 1
                if run.font.size is not None:
                    size_pt = float(run.font.size.pt)
                    font_sizes.add(size_pt)
                    if is_heading:
                        heading_sizes[size_pt] += 1
                    else:
                        body_sizes[size_pt] += 1
                color_hex = _rgb_to_hex(getattr(run.font.color, "rgb", None))
                if color_hex:
                    text_colors.add(color_hex)

        table_count = len(document.tables)
        image_count = sum(1 for rel in document.part.rels.values() if "image" in rel.reltype)

        margins: dict[str, float | None] = {}
        has_header = False
        has_footer = False
        if document.sections:
            section = document.sections[0]
            margins = {
                "top": float(section.top_margin.pt) if section.top_margin is not None else None,
                "bottom": float(section.bottom_margin.pt) if section.bottom_margin is not None else None,
                "left": float(section.left_margin.pt) if section.left_margin is not None else None,
                "right": float(section.right_margin.pt) if section.right_margin is not None else None,
            }
            header_text = "".join(p.text for p in section.header.paragraphs).strip()
            footer_text = "".join(p.text for p in section.footer.paragraphs).strip()
            has_header = bool(header_text)
            has_footer = bool(footer_text)

        body_font = _most_common(body_fonts) or _most_common(Counter(fonts))
        heading_font = _most_common(heading_fonts) or body_font
        body_size = _most_common(body_sizes)
        heading_size = _most_common(heading_sizes)
        if heading_size is None and font_sizes:
            heading_size = max(font_sizes)
        if body_size is None and font_sizes:
            body_size = min(font_sizes)

        return {
            "format": "docx",
            "fonts": sorted(fonts),
            "font_sizes": sorted(font_sizes),
            "text_colors": sorted(text_colors),
            "heading_styles": sorted(heading_styles),
            "body_font": body_font,
            "heading_font": heading_font,
            "body_size": body_size,
            "heading_size": heading_size,
            "table_count": table_count,
            "image_count": image_count,
            "page_margins": margins,
            "has_header": has_header,
            "has_footer": has_footer,
            "paragraph_count": len(document.paragraphs),
        }

    def _extract_from_representation(self, representation: DocumentRepresentation) -> dict[str, Any]:
        metadata = representation.metadata
        structure = representation.structure
        return {
            "format": "docx",
            "fonts": metadata.get("fonts", []),
            "font_sizes": metadata.get("font_sizes", []),
            "text_colors": metadata.get("text_colors", []),
            "heading_styles": metadata.get("heading_styles", []),
            "table_count": structure.get("tables", 0),
            "paragraph_count": len(representation.elements),
        }
