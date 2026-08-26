from __future__ import annotations

import io
import json
import re
from pathlib import Path
from xml.sax.saxutils import escape


def timestamp(ms: int) -> str:
    total = max(0, int(ms or 0))
    hours, rest = divmod(total, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{millis:03}"


def display_timestamp(ms: int) -> str:
    total_seconds = max(0, int(ms or 0) // 1000)
    hours, rest = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def study_markdown(source, base_url: str = "") -> bytes:
    lines = [
        "---",
        f'title: "{source.title.replace(chr(34), chr(39))}"',
        f"type: {source.kind}",
        f"language: {source.lang or 'unknown'}",
        "---",
        "",
        f"# {source.title}",
        "",
        source.summary_md or "",
        "",
    ]
    for section in source.sections:
        link = f"{base_url}/source/{source.id}?t={section.start_ms}"
        lines.extend([f"## [{section.title}]({link})", "", section.summary_md, ""])
        for term in json.loads(section.terms_json or "[]"):
            lines.append(f"- **{term.get('term', '')}:** {term.get('definition', '')}")
        lines.append("")
    if source.quiz_items:
        lines.extend(["## Practice questions", ""])
        for index, item in enumerate(source.quiz_items, 1):
            options = json.loads(item.options_json or "[]")
            if len(options) != 4:
                continue
            lines.append(f"### {index}. {item.stem}")
            for letter, option in zip("ABCD", options):
                lines.append(f"- {letter}. {option}")
            lines.extend(["", f"**Answer:** {item.answer}", f"**Why:** {item.explanation}", ""])
    return "\n".join(lines).encode("utf-8")


def lecture_study_notes_pdf(source, translations: dict | None = None) -> bytes:
    pdf = _PdfDocument(source, "Detailed study notes", translations)
    tr = pdf.translated

    pdf.cover([
        ("Source", "Lecture"),
        ("Duration", _duration(source.duration_s)),
        ("Language", (source.lang or "Unknown").upper()),
        ("Sections", str(len(source.sections))),
        ("Practice questions", str(sum(_valid_mcq(item) for item in source.quiz_items))),
        ("Review prompts", str(sum(not card.suspended and not card.flagged_bad for card in source.cards))),
    ])

    pdf.section_heading("Detailed summary", "The central ideas and learning outcome")
    pdf.body(source.summary_md or "No summary is available yet.")
    pdf.translation(tr("source", source.id, "summary_md"))

    pdf.section_heading("Study roadmap", "Use the timestamps to revisit each explanation")
    roadmap = [[pdf.p("Time", "table_head"), pdf.p("Topic", "table_head"), pdf.p("Coverage", "table_head")]]
    for section in source.sections:
        roadmap.append([
            pdf.p(display_timestamp(section.start_ms), "table"),
            pdf.bilingual_cell(section.title, tr("section", section.id, "title")),
            pdf.p(_time_range(section.start_ms, section.end_ms), "table"),
        ])
    pdf.table(roadmap, [62, 310, 94])

    pdf.section_heading("Detailed study notes", "Explanations, definitions, and review cues by topic")
    for index, section in enumerate(source.sections, 1):
        pdf.topic_heading(
            f"{index}. {section.title}",
            _time_range(section.start_ms, section.end_ms),
            tr("section", section.id, "title"),
        )
        pdf.body(section.summary_md)
        pdf.translation(tr("section", section.id, "summary_md"))
        terms = json.loads(section.terms_json or "[]")
        if terms:
            rows = [[pdf.p("Key term", "table_head"), pdf.p("Meaning", "table_head")]]
            for term_index, term in enumerate(terms):
                term_my = tr("section", section.id, f"term_{term_index}")
                definition_my = tr("section", section.id, f"definition_{term_index}")
                rows.append([
                    pdf.bilingual_cell(term.get("term", ""), term_my),
                    pdf.bilingual_cell(term.get("definition", ""), definition_my),
                ])
            pdf.table(rows, [150, 316])

    valid_questions = [item for item in source.quiz_items if _valid_mcq(item)]
    if valid_questions:
        pdf.section_heading("Practice questions", "Choose one answer for each four-option question")
        for index, item in enumerate(valid_questions, 1):
            pdf.question(index, item, tr)

        pdf.section_heading("Answer key and explanations", "Check your reasoning after completing the practice set")
        for index, item in enumerate(valid_questions, 1):
            pdf.answer(index, item, tr)

    review_cards = [card for card in source.cards if not card.suspended and not card.flagged_bad]
    if review_cards:
        pdf.page_break()
        pdf.section_heading("Quick review prompts", "Short retrieval prompts for another study pass")
        review_rows = [[pdf.p("Prompt", "table_head"), pdf.p("Answer", "table_head"), pdf.p("Time", "table_head")]]
        for index, card in enumerate(review_cards, 1):
            review_rows.append([
                pdf.bilingual_cell(f"{index}. {card.front}", tr("card", card.id, "front")),
                pdf.bilingual_cell(card.back, tr("card", card.id, "back")),
                pdf.p(display_timestamp(card.ts_ms), "table"),
            ])
        pdf.table(review_rows, [205, 211, 50])

    return pdf.build()


def meeting_minutes_pdf(source, translations: dict | None = None) -> bytes:
    from app.models import ActionItem, Commitment, Decision, OpenQuestion

    pdf = _PdfDocument(source, "Detailed meeting minutes", translations)
    tr = pdf.translated
    actions = ActionItem.query.filter(
        ActionItem.source_id == source.id,
        ActionItem.status != "dismissed",
    ).order_by(ActionItem.due_date, ActionItem.id).all()
    decisions = Decision.query.filter_by(source_id=source.id).order_by(Decision.ts_ms).all()
    questions = OpenQuestion.query.filter_by(source_id=source.id).order_by(OpenQuestion.ts_ms).all()
    commitments = Commitment.query.filter_by(source_id=source.id).order_by(Commitment.ts_ms).all()
    total_talk = sum(speaker.talk_ms for speaker in source.speakers) or 1

    pdf.cover([
        ("Source", "Meeting"),
        ("Duration", _duration(source.duration_s)),
        ("Language", (source.lang or "Unknown").upper()),
        ("Speakers", str(len(source.speakers))),
        ("Action items", str(len(actions))),
        ("Decisions", str(len(decisions))),
    ])

    pdf.section_heading("Detailed summary", "What the meeting covered and why it matters")
    pdf.body(source.summary_md or "No meeting summary is available yet.")
    pdf.translation(tr("source", source.id, "summary_md"))

    pdf.section_heading("Action plan and to-do", "Owners, deadlines, status, and source moments")
    action_rows = [[
        pdf.p("To-do", "table_head"), pdf.p("Owner", "table_head"),
        pdf.p("Due", "table_head"), pdf.p("Status", "table_head"),
    ]]
    for item in actions:
        status = item.status.title()
        if not item.confirmed:
            status += " - review"
        action_rows.append([
            pdf.bilingual_cell(item.text, tr("action_item", item.id, "text"), display_timestamp(item.ts_ms)),
            pdf.p(item.owner.display_name if item.owner else "Unassigned", "table"),
            pdf.p(item.due_date.isoformat() if item.due_date else "No date", "table"),
            pdf.p(status, "table"),
        ])
    if len(action_rows) == 1:
        pdf.note("No action items were identified in this meeting.")
    else:
        pdf.table(action_rows, [240, 82, 76, 68])

    pdf.section_heading("Decisions", "Agreements recorded with their source moments")
    pdf.item_list([
        (item.text, tr("decision", item.id, "text"), display_timestamp(item.ts_ms))
        for item in decisions
    ], "No decisions were recorded.")

    pdf.section_heading("Commitments", "Verbal promises that may not have a formal due date")
    pdf.item_list([
        (
            item.text,
            tr("commitment", item.id, "text"),
            " | ".join(filter(None, [
                item.owner.display_name if item.owner else "Unassigned",
                item.soft_deadline or "No deadline",
                display_timestamp(item.ts_ms),
            ])),
        )
        for item in commitments
    ], "No commitments were recorded.")

    pdf.section_heading("Open questions", "Items that remain unresolved")
    pdf.item_list([
        (
            item.text,
            tr("open_question", item.id, "text"),
            f"{'Resolved' if item.resolved else 'Open'} | {display_timestamp(item.ts_ms)}",
        )
        for item in questions
    ], "No open questions were recorded.")

    pdf.section_heading("Speaker participation", "Talk time and number of transcript contributions")
    participation = [[
        pdf.p("Speaker", "table_head"), pdf.p("Talk time", "table_head"),
        pdf.p("Share", "table_head"), pdf.p("Mentions", "table_head"),
    ]]
    for speaker in sorted(source.speakers, key=lambda row: row.talk_ms, reverse=True):
        turns = sum(1 for segment in source.segments if segment.speaker_id == speaker.id)
        participation.append([
            pdf.p(speaker.display_name, "table"),
            pdf.p(_duration(speaker.talk_ms / 1000), "table"),
            pdf.p(f"{speaker.talk_ms / total_talk:.0%}", "table"),
            pdf.p(str(turns), "table"),
        ])
    pdf.table(participation, [190, 98, 80, 98])

    pdf.page_break()
    pdf.section_heading("Speaker mentions", "What each participant contributed")
    for speaker in source.speakers:
        contributions = [segment for segment in source.segments if segment.speaker_id == speaker.id]
        pdf.topic_heading(speaker.display_name, f"{len(contributions)} transcript mentions")
        for segment in contributions:
            pdf.prompt(0, segment.text, "", display_timestamp(segment.start_ms))

    pdf.section_heading("Meeting script", "Complete chronological transcript with speaker attribution")
    script = [[pdf.p("Time", "table_head"), pdf.p("Speaker", "table_head"), pdf.p("Transcript", "table_head")]]
    for segment in source.segments:
        script.append([
            pdf.p(display_timestamp(segment.start_ms), "table"),
            pdf.p(segment.speaker.display_name if segment.speaker else "Speaker", "table"),
            pdf.p(segment.text, "table"),
        ])
    if len(script) == 1:
        pdf.note("No transcript is available for this meeting.")
    else:
        pdf.table(script, [58, 90, 318], repeat_rows=1)

    return pdf.build()


def _valid_mcq(item) -> bool:
    try:
        options = json.loads(item.options_json or "[]")
    except (TypeError, json.JSONDecodeError):
        return False
    return item.type == "mcq" and len(options) == 4 and item.answer in options


def _duration(seconds: int | float | None) -> str:
    total = max(0, int(seconds or 0))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h {minutes}m {secs}s" if hours else f"{minutes}m {secs}s"


def _time_range(start_ms: int, end_ms: int) -> str:
    return f"{display_timestamp(start_ms)} - {display_timestamp(end_ms)}"


def _clean(value) -> str:
    text = str(value or "")
    text = text.replace("\u2011", "-").replace("\u2013", "-").replace("\u2014", "-")
    text = re.sub(r"(?m)^#{1,6}\s*", "", text)
    text = text.replace("**", "").replace("__", "")
    return text.strip()


def _contains_myanmar(value: str) -> bool:
    return any("\u1000" <= char <= "\u109f" or "\uaa60" <= char <= "\uaa7f" for char in value)


class _PdfDocument:
    def __init__(self, source, document_type: str, translations: dict | None = None):
        try:
            import uharfbuzz  # noqa: F401 - activates ReportLab complex-script shaping
        except ImportError as exc:  # pragma: no cover - deployment dependency check
            raise RuntimeError("Install the uharfbuzz dependency to render Myanmar PDFs correctly.") from exc
        try:
            from reportlab.lib import colors
            from reportlab.lib.enums import TA_CENTER
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import ParagraphStyle
            from reportlab.lib.units import mm
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.pdfmetrics import registerFontFamily
            from reportlab.pdfbase.ttfonts import TTFont
            from reportlab.platypus import SimpleDocTemplate
        except ImportError as exc:  # pragma: no cover - deployment dependency check
            raise RuntimeError("Install the reportlab dependency to export PDFs.") from exc

        root = Path(__file__).resolve().parents[2]
        regular = root / "fonts" / "NotoSansMyanmar-Regular.ttf"
        bold = root / "fonts" / "NotoSansMyanmar-Bold.ttf"
        if not regular.exists() or not bold.exists():
            raise RuntimeError("Myanmar PDF fonts are missing from the fonts folder.")
        if "UniSynNotoMyanmar" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("UniSynNotoMyanmar", str(regular), shapable=True))
            pdfmetrics.registerFont(TTFont("UniSynNotoMyanmarBold", str(bold), shapable=True))
            registerFontFamily(
                "UniSynNotoMyanmar",
                normal="UniSynNotoMyanmar",
                bold="UniSynNotoMyanmarBold",
                italic="UniSynNotoMyanmar",
                boldItalic="UniSynNotoMyanmarBold",
            )

        self.source = source
        self.document_type = document_type
        self.translations = translations or {}
        self.colors = colors
        self.A4 = A4
        self.mm = mm
        self.story = []
        self.output = io.BytesIO()
        self.doc = SimpleDocTemplate(
            self.output,
            pagesize=A4,
            leftMargin=18 * mm,
            rightMargin=18 * mm,
            topMargin=22 * mm,
            bottomMargin=19 * mm,
            title=_clean(source.title),
            author="UniSyn",
            subject=document_type,
        )
        ink = colors.HexColor("#17223B")
        muted = colors.HexColor("#596981")
        primary = colors.HexColor("#533AFD")
        self.styles = {
            "title": ParagraphStyle("PdfTitle", fontName="Helvetica-Bold", fontSize=25, leading=31, textColor=ink, spaceAfter=8),
            "title_my": ParagraphStyle("PdfTitleMy", fontName="UniSynNotoMyanmarBold", fontSize=27, leading=38, textColor=ink, wordWrap="CJK", shaping=True, spaceAfter=9),
            "subtitle": ParagraphStyle("PdfSubtitle", fontName="Helvetica", fontSize=11.5, leading=17, textColor=muted, spaceAfter=13),
            "h1": ParagraphStyle("PdfH1", fontName="Helvetica-Bold", fontSize=17, leading=22, textColor=ink, spaceBefore=18, spaceAfter=6, keepWithNext=True),
            "h2": ParagraphStyle("PdfH2", fontName="Helvetica-Bold", fontSize=13.5, leading=18, textColor=ink, spaceBefore=13, spaceAfter=5, keepWithNext=True),
            "h2_my": ParagraphStyle("PdfH2My", fontName="UniSynNotoMyanmarBold", fontSize=15, leading=23, textColor=ink, wordWrap="CJK", shaping=True, spaceAfter=6, keepWithNext=True),
            "body": ParagraphStyle("PdfBody", fontName="Helvetica", fontSize=12, leading=18.5, textColor=ink, spaceAfter=10),
            "myanmar": ParagraphStyle("PdfMyanmar", fontName="UniSynNotoMyanmar", fontSize=13, leading=22, textColor=colors.HexColor("#374967"), wordWrap="CJK", shaping=True, spaceAfter=12),
            "meta": ParagraphStyle("PdfMeta", fontName="Helvetica", fontSize=8.5, leading=12, textColor=muted),
            "table": ParagraphStyle("PdfTable", fontName="Helvetica", fontSize=10, leading=14.5, textColor=ink),
            "table_my": ParagraphStyle("PdfTableMy", fontName="UniSynNotoMyanmar", fontSize=11.5, leading=19.5, textColor=ink, wordWrap="CJK", shaping=True),
            "table_head": ParagraphStyle("PdfTableHead", fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=colors.white),
            "question": ParagraphStyle("PdfQuestion", fontName="Helvetica-Bold", fontSize=12, leading=17, textColor=ink, spaceAfter=7),
            "question_my": ParagraphStyle("PdfQuestionMy", fontName="UniSynNotoMyanmarBold", fontSize=13.5, leading=22, textColor=ink, wordWrap="CJK", shaping=True, spaceAfter=7),
            "option": ParagraphStyle("PdfOption", fontName="Helvetica", fontSize=11, leading=16, leftIndent=13, firstLineIndent=-13, textColor=ink, spaceAfter=3),
            "option_my": ParagraphStyle("PdfOptionMy", fontName="UniSynNotoMyanmar", fontSize=12.5, leading=20, leftIndent=13, firstLineIndent=-13, textColor=colors.HexColor("#374967"), wordWrap="CJK", shaping=True, spaceAfter=4),
            "cover_label": ParagraphStyle("CoverLabel", fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=primary, alignment=TA_CENTER),
            "cover_value": ParagraphStyle("CoverValue", fontName="Helvetica-Bold", fontSize=11, leading=15, textColor=ink, alignment=TA_CENTER),
        }

    def translated(self, entity_type: str, entity_id: int, field: str) -> str | None:
        return self.translations.get((entity_type, entity_id, field))

    def p(self, text, style: str = "body"):
        from reportlab.platypus import Paragraph

        clean = _clean(text)
        selected = style
        if _contains_myanmar(clean):
            selected = {
                "title": "title_my", "h2": "h2_my", "body": "myanmar",
                "table": "table_my", "question": "question_my", "option": "option_my",
            }.get(style, style)
        return Paragraph(escape(clean).replace("\n", "<br/>"), self.styles[selected])

    def cover(self, metadata: list[tuple[str, str]]) -> None:
        from reportlab.platypus import Spacer, Table, TableStyle

        self.story.extend([
            self.p(self.document_type.upper(), "meta"),
            Spacer(1, 4 * self.mm),
            self.p(self.source.title, "title"),
            self.p("A structured UniSyn export designed for focused review and reliable follow-through.", "subtitle"),
            Spacer(1, 4 * self.mm),
        ])
        cells = [[self.p(label.upper(), "cover_label"), self.p(value, "cover_value")] for label, value in metadata]
        columns = 3
        rows = []
        for start in range(0, len(cells), columns):
            chunk = cells[start:start + columns]
            while len(chunk) < columns:
                chunk.append([self.p("", "cover_label"), self.p("", "cover_value")])
            rows.append([Table([[part] for part in cell], colWidths=[self.doc.width / columns - 8], style=TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), self.colors.HexColor("#F4F2FF")),
                ("BOX", (0, 0), (-1, -1), 0.7, self.colors.HexColor("#DDD8FF")),
                ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
            ])) for cell in chunk])
        table = Table(rows, colWidths=[self.doc.width / columns] * columns, hAlign="LEFT")
        table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        self.story.extend([table, Spacer(1, 5 * self.mm)])

    def section_heading(self, title: str, subtitle: str | None = None) -> None:
        from reportlab.platypus import CondPageBreak, KeepTogether, Spacer

        self.story.append(CondPageBreak(45 * self.mm))
        content = [Spacer(1, 2 * self.mm), self.p(title, "h1")]
        if subtitle:
            content.append(self.p(subtitle, "meta"))
        self.story.append(KeepTogether(content))

    def topic_heading(self, title: str, meta: str = "", translation: str | None = None) -> None:
        from reportlab.platypus import CondPageBreak, KeepTogether, Spacer

        self.story.append(CondPageBreak(45 * self.mm))
        content = [Spacer(1, 1.5 * self.mm), self.p(title, "h2")]
        if translation:
            content.append(self.p(translation, "h2_my"))
        if meta:
            content.append(self.p(meta, "meta"))
        self.story.append(KeepTogether(content))

    def body(self, text: str) -> None:
        self.story.append(self.p(text or "", "body"))

    def translation(self, text: str | None) -> None:
        if text:
            self.story.append(self.p(text, "myanmar"))

    def bilingual_cell(self, text: str, translation: str | None = None, meta: str | None = None):
        parts = [self.p(text, "table")]
        if translation:
            parts.append(self.p(translation, "table_my"))
        if meta:
            parts.append(self.p(meta, "meta"))
        return parts

    def table(self, rows, widths, repeat_rows: int = 1) -> None:
        from reportlab.platypus import LongTable, Spacer, TableStyle

        table = LongTable(rows, colWidths=widths, repeatRows=repeat_rows, hAlign="LEFT", splitByRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), self.colors.HexColor("#302A78")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [self.colors.white, self.colors.HexColor("#F7F8FC")]),
            ("GRID", (0, 0), (-1, -1), 0.45, self.colors.HexColor("#DCE2EC")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ]))
        self.story.extend([table, Spacer(1, 3 * self.mm)])

    def question(self, index, item, translated) -> None:
        from reportlab.platypus import KeepTogether, Spacer

        options = json.loads(item.options_json or "[]")
        parts = [self.p(f"{index}. {item.stem}", "question")]
        stem_my = translated("quiz_item", item.id, "stem")
        if stem_my:
            parts.append(self.p(stem_my, "question_my"))
        for option_index, (letter, option) in enumerate(zip("ABCD", options)):
            parts.append(self.p(f"{letter}. {option}", "option"))
            option_my = translated("quiz_item", item.id, f"option_{option_index}")
            if option_my:
                parts.append(self.p(f"{letter}. {option_my}", "option_my"))
        parts.extend([self.p(f"Source moment: {display_timestamp(item.ts_ms)} | Skill: {item.bloom.title()}", "meta"), Spacer(1, 4 * self.mm)])
        self.story.append(KeepTogether(parts))

    def answer(self, index, item, translated) -> None:
        from reportlab.platypus import KeepTogether, Spacer

        parts = [self.p(f"{index}. {item.answer}", "question")]
        answer_my = translated("quiz_item", item.id, "answer")
        if answer_my:
            parts.append(self.p(answer_my, "question_my"))
        parts.append(self.p(item.explanation or "No explanation is available.", "body"))
        explanation_my = translated("quiz_item", item.id, "explanation")
        if explanation_my:
            parts.append(self.p(explanation_my, "myanmar"))
        parts.append(Spacer(1, 3 * self.mm))
        self.story.append(KeepTogether(parts))

    def prompt(self, index: int, question: str, answer: str, meta: str, question_my: str | None = None, answer_my: str | None = None) -> None:
        from reportlab.platypus import KeepTogether, Spacer

        label = f"{index}. " if index else ""
        parts = [self.p(label + question, "question")]
        if question_my:
            parts.append(self.p(question_my, "question_my"))
        if answer:
            parts.append(self.p(answer, "body"))
        if answer_my:
            parts.append(self.p(answer_my, "myanmar"))
        if meta:
            parts.append(self.p(meta, "meta"))
        parts.append(Spacer(1, 2.5 * self.mm))
        self.story.append(KeepTogether(parts))

    def item_list(self, items: list[tuple[str, str | None, str]], empty: str) -> None:
        if not items:
            self.note(empty)
            return
        for index, (text, translated, meta) in enumerate(items, 1):
            self.prompt(index, text, "", meta, translated)

    def note(self, text: str) -> None:
        from reportlab.platypus import Table, TableStyle

        table = Table([[self.p(text, "body")]], colWidths=[self.doc.width])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), self.colors.HexColor("#F4F2FF")),
            ("BOX", (0, 0), (-1, -1), 0.6, self.colors.HexColor("#D8D2FF")),
            ("LEFTPADDING", (0, 0), (-1, -1), 12), ("RIGHTPADDING", (0, 0), (-1, -1), 12),
            ("TOPPADDING", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
        ]))
        self.story.append(table)

    def page_break(self) -> None:
        from reportlab.platypus import PageBreak

        self.story.append(PageBreak())

    def build(self) -> bytes:
        def decorate(canvas, doc):
            width, height = self.A4
            canvas.saveState()
            canvas.setStrokeColor(self.colors.HexColor("#E1E5EE"))
            canvas.line(18 * self.mm, height - 13 * self.mm, width - 18 * self.mm, height - 13 * self.mm)
            canvas.setFillColor(self.colors.HexColor("#637086"))
            canvas.setFont("Helvetica", 8)
            canvas.drawString(18 * self.mm, height - 10 * self.mm, self.document_type)
            canvas.drawRightString(width - 18 * self.mm, 11 * self.mm, f"UniSyn | Page {doc.page}")
            canvas.restoreState()

        self.doc.build(self.story, onFirstPage=decorate, onLaterPages=decorate)
        return self.output.getvalue()
