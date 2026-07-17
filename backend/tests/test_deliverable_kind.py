from app.document_intelligence.deliverable import (

    COMMERCIAL_PROPOSAL,

    REPORT,
    SWOT,

    adapted_document_title,

    build_attachment_rewrite_guidance,

    build_deliverable_guidance,

    infer_deliverable_kind,

    infer_deliverable_kind_for_task,
    infer_deliverable_kinds,

    source_document_title,

)

from app.document_creation.prompt import build_creation_user_message





def test_infer_kp_from_user_input() -> None:

    assert infer_deliverable_kind("Сделай КП для Сбера") == COMMERCIAL_PROPOSAL


def test_infer_multiple_deliverable_kinds_preserves_order() -> None:
    assert infer_deliverable_kinds("сделай свот и кп для сбера") == [
        SWOT,
        COMMERCIAL_PROPOSAL,
    ]


def test_infer_kp_swot_and_analysis_as_three_kinds() -> None:
    from app.document_intelligence.deliverable import ANALYSIS

    assert infer_deliverable_kinds("сделай кп, свот и анализ для сбера") == [
        COMMERCIAL_PROPOSAL,
        SWOT,
        ANALYSIS,
    ]


def test_swot_analiz_does_not_double_count_analysis() -> None:
    from app.document_intelligence.deliverable import ANALYSIS

    kinds = infer_deliverable_kinds("сделай SWOT-анализ для втб")
    assert kinds == [SWOT]
    assert ANALYSIS not in kinds


def test_swot_guidance_is_not_empty() -> None:
    text = build_deliverable_guidance(SWOT, user_goal="свот для Сбера", client_name="Сбер")
    assert "SWOT" in text
    assert "Сильные стороны" in text


def test_analysis_guidance_is_not_swot() -> None:
    from app.document_intelligence.deliverable import ANALYSIS

    text = build_deliverable_guidance(ANALYSIS, user_goal="анализ для Сбера", client_name="Сбер")
    assert "analysis" in text.lower()
    assert "Not a SWOT" in text
    assert "Сбер" in text






def test_rewrite_report_keeps_report_kind_despite_kp_mention_in_body() -> None:
    docs = [
        {
            "title": "Отчёт_по_диагностике_отдела_продаж.pdf",
            "text": (
                "Отчёт по диагностике отдела продаж компании «Леонис».\n"
                "Нет полноценного коммерческого предложения — это одна из проблем.\n"
            ),
        }
    ]
    kind = infer_deliverable_kind_for_task(
        "переделай данный документ под яндекс",
        attached_documents=docs,
        attachment_rewrite=True,
    )
    assert kind == REPORT


def test_rewrite_report_keeps_report_kind() -> None:

    docs = [

        {

            "title": "Отчёт_по_диагностике_отдела_продаж.pdf",

            "text": "Диагностика отдела продаж и системы коммуникации",

        }

    ]

    kind = infer_deliverable_kind_for_task(

        "переделай данный документ под яндекс",

        attached_documents=docs,

        attachment_rewrite=True,

    )

    assert kind == REPORT





def test_rewrite_explicit_kp_still_kp() -> None:

    docs = [{"title": "Отчёт.pdf", "text": "Диагностика отдела продаж"}]

    kind = infer_deliverable_kind_for_task(

        "сделай КП для Яндекса на основе этого отчёта",

        attached_documents=docs,

        attachment_rewrite=True,

    )

    assert kind == COMMERCIAL_PROPOSAL





def test_adapted_title_from_report_source() -> None:

    docs = [{"title": "Отчёт_по_диагностике.pdf", "text": "x"}]

    source = source_document_title(docs)

    title = adapted_document_title(

        source_title=source,

        client_name="Яндекс",

        deliverable_kind=REPORT,

    )

    assert title is not None

    assert "Яндекс" in title

    assert "Коммерческое предложение" not in title





def test_kp_guidance_is_offer_not_overview() -> None:

    text = build_deliverable_guidance(

        COMMERCIAL_PROPOSAL,

        user_goal="Сделай КП для Сбера",

        client_name="Сбер",

    )

    assert "NOT a company profile" in text

    assert "Сбер" in text

    assert "pricing" in text.lower() or "Pricing" in text





def test_recreate_guidance_forbids_generic_report_title() -> None:
    from app.document_intelligence.deliverable import build_attachment_rewrite_guidance

    text = build_attachment_rewrite_guidance(
        kind=None,
        user_goal="Сделай такой же документ пришли мне вордом",
    )
    assert "RECREATE" in text
    assert "Do NOT invent" in text


    text = build_attachment_rewrite_guidance(

        kind=REPORT,

        user_goal="переделай под Яндекс",

        client_name="Яндекс",

        source_title="Отчёт по диагностике",

    )

    assert "ATTACHMENT REWRITE" in text

    assert "commercial proposal" in text.lower() or "КП" in text





def test_creation_prompt_includes_kp_guidance() -> None:

    msg = build_creation_user_message(

        user_goal="Сделай КП для Сбера",

        context={"deliverable_kind": COMMERCIAL_PROPOSAL, "client_name": "Сбер"},

        brand_profile=None,

        document_type="docx",

        deliverable_kind=COMMERCIAL_PROPOSAL,

        client_name="Сбер",

        requirements=[],

        capabilities=[],

    )

    assert "commercial_proposal" in msg

    assert "NOT a company profile" in msg





def test_creation_prompt_rewrite_preserves_source_mode() -> None:

    msg = build_creation_user_message(

        user_goal="переделай данный документ под яндекс",

        context={

            "deliverable_kind": REPORT,

            "attachment_rewrite": True,

            "client_name": "Яндекс",

            "attached_documents": [

                {

                    "title": "Отчёт_по_диагностике.pdf",

                    "text": "Раздел 1. Диагностика CRM\nРаздел 2. Коммуникации",

                }

            ],

        },

        brand_profile=None,

        document_type="docx",

        deliverable_kind=REPORT,

        client_name="Яндекс",

        requirements=[],

        capabilities=[],

    )

    assert "ATTACHMENT REWRITE" in msg

    assert "Диагностика CRM" in msg

    assert "Коммерческое предложение для" not in msg


