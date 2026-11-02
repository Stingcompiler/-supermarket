import uuid

from rest_framework.response import Response
from rest_framework.views import APIView

from backend.catalog import importer

from . import permissions as P
from .audit import record


def _rows_json(rows):
    return [{"line": r.line, "status": r.status, "errors": r.errors, "data": r.data} for r in rows]


class ImportTemplateView(APIView):
    permission_classes = [P.perm("catalog.manage")]

    def get(self, request):
        return Response({"columns": importer.COLUMNS, "csv": importer.template()})


class ImportPreviewView(APIView):
    permission_classes = [P.perm("catalog.manage")]

    def post(self, request):
        rows, general = importer.parse(str(request.data.get("csv", "")))
        counts = {s: sum(1 for r in rows if r.status == s) for s in ("valid", "error", "duplicate")}
        return Response({"rows": _rows_json(rows), "general": general, "counts": counts})


class ImportCommitView(APIView):
    permission_classes = [P.perm("catalog.manage")]

    def post(self, request):
        rows, general = importer.parse(str(request.data.get("csv", "")))
        if not any(r.status == "valid" for r in rows):
            return Response(
                {"error": "nothing_valid", "detail": "لا صفوف صالحة للاستيراد", "general": general},
                status=422,
            )
        import_id = str(request.data.get("import_id") or uuid.uuid4())
        created = importer.commit(rows, request.user, import_id)
        skipped = [r.line for r in rows if r.status != "valid"]
        record(
            request.user,
            "catalog.import",
            "import",
            None,
            {"import_id": import_id, "created": len(created), "skipped": len(skipped)},
        )
        return Response(
            {"created": created, "skipped_lines": skipped, "import_id": import_id}, status=201
        )
