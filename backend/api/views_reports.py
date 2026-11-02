"""التقارير (أمر العمل 6.6): قائمة بحسب الصلاحية، تشغيل JSON، وتصدير CSV محمي من حقن الصيغ."""

from __future__ import annotations

from django.http import Http404, HttpResponse
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from backend.accounts.permissions import has_perm
from backend.core import i18n
from backend.reports.base import ReportError, execute, parse_params, to_csv
from backend.reports.definitions import GROUPS, REPORTS

from . import permissions as P
from .audit import record
from .renderers import request_language


def _allowed(user, report) -> bool:
    if not has_perm(user, report.perm):
        return False
    if report.needs_cost and not has_perm(user, "cost.view"):
        return False
    # تقارير السجلات والمخزون والديون تحتاج أيضاً صلاحية التقارير العامة
    return report.perm != "reports.view" or has_perm(user, "reports.view")


def _get(user, code):
    report = REPORTS.get(code)
    if report is None:
        raise Http404
    return report


class ReportListView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def get(self, request):
        lang = request_language(request)
        items = [
            {
                "code": r.code,
                "title": i18n.translate(r.title, lang),
                "group": r.group,
                "period": r.period,
            }
            for r in REPORTS.values()
            if _allowed(request.user, r)
        ]
        groups = {k: i18n.translate(v, lang) for k, v in GROUPS.items()}
        return Response({"groups": groups, "reports": items})


def localize(result: dict, lang: str) -> dict:
    """عنوان التقرير وعناوين أعمدته وملاحظاته بلغة المستخدم (البيانات كما هي)."""
    tr = lambda s: i18n.translate(s, lang)  # noqa: E731
    return {
        **result,
        "title": tr(result["title"]),
        "columns": [{**c, "label": tr(c["label"])} for c in result["columns"]],
        "notes": [tr(n) for n in result["notes"]],
    }


class ReportRunView(APIView):
    permission_classes = [P.roles(P.READ_ALL)]

    def _run(self, request, code):
        report = _get(request.user, code)
        if not _allowed(request.user, report):
            return None, Response(
                {"error": "permission_denied", "detail": "لا تملك صلاحية هذا التقرير"}, status=403
            )
        try:
            params = parse_params(request.query_params, has_perm(request.user, "cost.view"))
        except ReportError as exc:
            return None, Response({"error": "invalid", "detail": str(exc)}, status=422)
        return execute(report, params), None

    def get(self, request, code):
        result, error = self._run(request, code)
        return error or Response(localize(result, request_language(request)))


class ReportCsvView(ReportRunView):
    def get(self, request, code):
        result, error = self._run(request, code)
        if error:
            return error
        body = to_csv(result, request_language(request))
        stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
        resp = HttpResponse(body, content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="raf-{code}-{stamp}.csv"'
        record(request.user, "report.export", "report", None, {"code": code})
        return resp
