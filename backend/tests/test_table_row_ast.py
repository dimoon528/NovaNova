import json

from app.document_intelligence.ast.models import ASTNodeType
from app.document_renderer.models import OutputFormat, RenderRequest
from app.document_renderer.renderers.docx_renderer import DocxRenderer
from app.document_writing.parsers.writer_parser import parse_writer_response


def test_writer_parser_accepts_table_row_cells() -> None:
    payload = {
        "status": "ready",
        "document_type": "docx",
        "metadata": {"title": "КП"},
        "ast": {
            "node_type": "document",
            "content": "КП",
            "children": [
                {
                    "node_type": "section",
                    "content": "Пакеты",
                    "children": [
                        {"node_type": "heading", "content": "Пакеты", "children": []},
                        {
                            "node_type": "table",
                            "content": "Пакеты",
                            "children": [
                                {
                                    "node_type": "table_row",
                                    "children": [
                                        {"node_type": "table_cell", "content": "Базовый", "children": []},
                                        {"node_type": "table_cell", "content": "50 000", "children": []},
                                    ],
                                }
                            ],
                        },
                    ],
                }
            ],
        },
    }
    document_ast, metadata, document_type = parse_writer_response(json.dumps(payload, ensure_ascii=False))
    assert document_type == "docx"
    table = document_ast.root.children[0].children[1]
    assert table.node_type == ASTNodeType.TABLE
    assert table.children[0].node_type == ASTNodeType.TABLE_ROW

    result = DocxRenderer().render(
        RenderRequest(document_structure=document_ast, output_format=OutputFormat.DOCX, metadata=metadata)
    )
    assert result.file_bytes
    assert len(result.file_bytes) > 1000
