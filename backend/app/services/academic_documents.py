
"""PDF text extraction and section-aware chunking for academic RAG."""

import re
from collections import Counter
from dataclasses import dataclass
from io import BytesIO



@dataclass(frozen=True)
class ExtractedPage:
    page_number: int
    text: str


@dataclass(frozen=True)
class AcademicChunk:
    chunk_index: int
    page_start: int
    page_end: int
    content: str


# Repeated Google Docs publishing artifacts.
_BOILERPLATE_PATTERNS = [
    re.compile(r"^Published using Google Docs$", re.I),
    re.compile(r"^Report abuse$", re.I),
    re.compile(r"^Learn more$", re.I),
    re.compile(r"^Updated automatically every 5 minutes$", re.I),
]


def _normalize_page_text(text: str) -> str:
    """Normalize extracted text without flattening line boundaries."""
    text = text.replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_with_pypdf(pdf_bytes: bytes) -> list[str]:
    from pypdf import PdfReader  # PDF libraries load only when a PDF is read (keeps cold starts short)

    reader = PdfReader(BytesIO(pdf_bytes), strict=False)

    if reader.is_encrypted:
        raise ValueError("Encrypted PDFs are not supported.")

    return [
        _normalize_page_text(
            page.extract_text(extraction_mode="layout") or ""
        )
        for page in reader.pages
    ]


def _extract_with_pdfplumber(pdf_bytes: bytes) -> list[str]:
    import pdfplumber

    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        return [
            _normalize_page_text(page.extract_text(layout=True) or "")
            for page in pdf.pages
        ]


def _extract_annexure_schedule_rows(pdf_bytes: bytes) -> list[dict]:
    """Extract reliable course metadata and term flags from Annexure I."""
    import pdfplumber

    course_id_pattern = re.compile(
        r"^(BS[A-Z]{2,3}\d{4}|EE\d{4})$"
    )

    rows = []

    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        # PDF pages 42 and 43 contain the course schedule.
        for page_number in (42, 43):
            if len(pdf.pages) < page_number:
                continue

            page = pdf.pages[page_number - 1]
            words = page.extract_words(
                x_tolerance=2,
                y_tolerance=3,
                keep_blank_chars=False,
            )

            course_ids = [
                word for word in words
                if 180 <= word["x0"] <= 195
                and course_id_pattern.match(word["text"])
            ]

            for course in sorted(
                course_ids,
                key=lambda word: word["top"],
            ):
                course_y = course["top"]

                # Metadata and term flags share a row, although
                # their vertical position can differ from the ID.
                metadata_candidates = [
                    word for word in words
                    if 315 <= word["x0"] < 350
                    and abs(word["top"] - course_y) <= 14
                ]

                if not metadata_candidates:
                    metadata = None
                    metadata_y = None
                else:
                    metadata = min(
                        metadata_candidates,
                        key=lambda word: abs(
                            word["top"] - course_y
                        ),
                    )
                    metadata_y = metadata["top"]

                if metadata_y is None:
                    term_flags = [None, None, None, None]
                    credits = None
                    trailing_value = None
                else:
                    row_words = [
                        word for word in words
                        if abs(word["top"] - metadata_y) <= 1.5
                    ]

                    def value_in_column(
                        lower: float,
                        upper: float,
                    ):
                        matches = [
                            word for word in row_words
                            if lower <= word["x0"] < upper
                        ]
                        return (
                            matches[0]["text"]
                            if matches else None
                        )

                    term_flags = [
                        value_in_column(465, 480),
                        value_in_column(488, 500),
                        value_in_column(508, 520),
                        value_in_column(528, 540),
                    ]

                    credits = value_in_column(440, 460)
                    trailing_value = value_in_column(545, 565)

                rows.append({
                    "page": page_number,
                    "course_id": course["text"],
                    "course_type": (
                        metadata["text"] if metadata else None
                    ),
                    "credits": credits,
                    "terms": term_flags,
                    "trailing_value": trailing_value,
                })

    return rows

def _format_annexure_schedule(
    rows: list[dict],
    *,
    include_heading: bool = True,
) -> str:
    """Format extracted schedule rows as retrieval-friendly text."""
    terms = [
        "September 2026",
        "January 2027",
        "May 2027",
        "September 2027",
    ]

    lines = []

    if include_heading:
        lines.extend([
            "ANNEXURE I: COURSE OFFERING SCHEDULE",
            "The following table lists course availability by term.",
            (
                "Y means the course is offered; N and - are "
                "preserved exactly as printed in the source."
            ),
            "",
        ])

    for row in rows:
        term_details = " | ".join(
            f"{term}: {flag if flag is not None else 'Unknown'}"
            for term, flag in zip(terms, row["terms"])
        )

        lines.extend([
            (
                f"Course ID: {row['course_id']} | "
                f"Course type: {row['course_type'] or 'Unknown'} | "
                f"Credits: {row['credits'] or 'Unknown'} | "
                f"{term_details} | "
                f"Additional numeric field: "
                f"{row['trailing_value'] or 'Unknown'}"
            ),
            "",
        ])

    return "\n".join(lines).strip()

def _is_usable(text: str) -> bool:
    return len(re.sub(r"\s+", "", text)) >= 20

def _clean_repeated_page_furniture(page_texts: list[str]) -> list[str]:
    """Remove publishing artifacts even when embedded in extracted lines."""
    cleaned_pages = []

    artifact_patterns = [
        r"Published using Google Docs",
        r"Report abuse",
        r"Learn more",
        r"Updated automatically every 5 minutes",
        r"BS-DS_\s*Sep\s*2026\s*Grading document(?:\s*\(Student\))?",
        r"IITM BS Degree Programme\s*-\s*Student Handbook"
        r"(?:\s*\(Updated\s*\d+\))?(?:\s*-\s*Student version)?",
    ]

    combined_pattern = re.compile(
        "|".join(f"(?:{pattern})" for pattern in artifact_patterns),
        re.IGNORECASE,
    )

    for text in page_texts:
        text = combined_pattern.sub(" ", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
        text = re.sub(r" *\n *", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)

        cleaned_pages.append(text.strip())

    return cleaned_pages


def extract_pdf_pages(pdf_bytes: bytes) -> list[ExtractedPage]:
    """Extract text using pdfplumber layout, with pypdf fallback."""
    if not pdf_bytes:
        raise ValueError("The uploaded PDF is empty.")

    try:
        pypdf_pages = _extract_with_pypdf(pdf_bytes)

        try:
            layout_pages = _extract_with_pdfplumber(pdf_bytes)
        except Exception:
            layout_pages = []

        selected_pages = []

        for index, fallback_text in enumerate(pypdf_pages):
            layout_text = (
                layout_pages[index]
                if index < len(layout_pages)
                else ""
            )

            text = layout_text if _is_usable(layout_text) else fallback_text
            selected_pages.append(text)

        selected_pages = _clean_repeated_page_furniture(selected_pages)

        pages = [
            ExtractedPage(page_number=index + 1, text=text)
            for index, text in enumerate(selected_pages)
            if _is_usable(text)
        ]
    
        # Add a normalized representation of Annexure I when
        # the PDF contains the expected course schedule.
        schedule_rows = _extract_annexure_schedule_rows(pdf_bytes)

        if len(schedule_rows) == 50:
            schedule_text = _format_annexure_schedule(schedule_rows)

            page_43_index = next(
                (
                    index
                    for index, page in enumerate(pages)
                    if page.page_number == 43
                ),
                None,
            )

            if page_43_index is not None:
                original_page = pages[page_43_index]
                pages[page_43_index] = ExtractedPage(
                    page_number=43,
                    text=original_page.text + "\n\n" + schedule_text,
                )
            else:
                pages.append(
                    ExtractedPage(
                        page_number=43,
                        text=schedule_text,
                    )
                )


    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(
            f"Could not read the uploaded PDF: {exc}"
        ) from exc

    if not pages:
        raise ValueError(
            "No extractable text found. Scanned PDFs require OCR, "
            "which is not supported yet."
        )

    return pages


def _is_section_heading(line: str) -> bool:
    """Identify course headings and numbered handbook subsections."""
    line = line.strip()

    # Course headings, including headings where the course code is missing.
    if re.match(
        r"^\d{1,2}\s*\.\s+[A-Z].{3,100}$",
        line,
    ):
        return True

    # Handbook subsections, e.g. 15.3 or 14.3.2.
    if re.match(r"^\d{1,2}(?:\.\d+)+\.?\s+\S", line):
        return True

    return False


def _split_paragraphs(text: str) -> list[str]:
    """Split paragraphs and isolate single-line or wrapped course headings."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")

    # Match course headings even when PDF extraction wraps them across lines.
    course_heading_pattern = re.compile(
        r"(?m)^[ \t]*"
        r"(\d{1,2}\.\s+[A-Z][\s\S]{2,180}?"
        r"\([A-Z]{2,}\d{3,}[A-Z]?\))"
        r"(?=\s|$)"
    )

    def isolate_heading(match: re.Match) -> str:
        heading = re.sub(r"\s+", " ", match.group(1)).strip()
        return f"\n{heading}\n"

    normalized = course_heading_pattern.sub(
        isolate_heading,
        normalized,
    )

    blocks = re.split(r"\n\s*\n", normalized)
    paragraphs = []

    for block in blocks:
        current_lines = []

        for line in block.splitlines():
            stripped = line.strip()

            if not stripped:
                continue

            if _is_section_heading(stripped):
                if current_lines:
                    paragraphs.append(" ".join(current_lines))
                    current_lines = []

                paragraphs.append(stripped)
            else:
                current_lines.append(stripped)

        if current_lines:
            paragraphs.append(" ".join(current_lines))

    return paragraphs

def _split_long_paragraph(
    paragraph: str,
    max_words: int,
) -> list[str]:
    """Split oversized paragraphs without exceeding the word limit."""
    words = paragraph.split()

    return [
        " ".join(words[index:index + max_words])
        for index in range(0, len(words), max_words)
    ]


def chunk_academic_pages(
    pages: list[ExtractedPage],
    max_words: int = 500,
    overlap_words: int = 150,
) -> list[AcademicChunk]:
    """Create bounded chunks without crossing recognized section boundaries."""
    if max_words <= 0:
        raise ValueError("max_words must be positive.")

    if overlap_words < 0 or overlap_words >= max_words:
        raise ValueError(
            "overlap_words must be between 0 and max_words."
        )

    # Each unit carries its page and logical section identifier.
    units: list[tuple[str, int, int]] = []
    section_id = 0

    for page in pages:
        for paragraph in _split_paragraphs(page.text):
            if _is_section_heading(paragraph):
                section_id += 1

            for part in _split_long_paragraph(paragraph, max_words):
                units.append((part, page.page_number, section_id))

    chunks = []
    current_units: list[tuple[str, int, int]] = []
    current_words = 0
    current_section = None

    def emit_chunk(chunk_units):
        if not chunk_units:
            return

        chunks.append(
            AcademicChunk(
                chunk_index=len(chunks),
                page_start=min(page for _, page, _ in chunk_units),
                page_end=max(page for _, page, _ in chunk_units),
                content="\n".join(text for text, _, _ in chunk_units),
            )
        )

    for unit, page_number, unit_section in units:
        unit_words = len(unit.split())

        # Never combine two different recognized sections.
        if current_units and unit_section != current_section:
            emit_chunk(current_units)
            current_units = []
            current_words = 0

        if current_units and current_words + unit_words > max_words:
            emit_chunk(current_units)

            # Carry overlap only from the current section.
            overlap = []
            overlap_count = 0

            for previous in reversed(current_units):
                previous_count = len(previous[0].split())

                if overlap_count + previous_count > overlap_words:
                    break

                overlap.insert(0, previous)
                overlap_count += previous_count

            current_units = overlap
            current_words = overlap_count

        current_units.append((unit, page_number, unit_section))
        current_words += unit_words
        current_section = unit_section

    emit_chunk(current_units)

    return chunks