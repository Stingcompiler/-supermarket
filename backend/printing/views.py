import logging

from rest_framework import serializers, status
from rest_framework.response import Response

from backend.core.api import LocalAPIView
from backend.platform import printing

from .receipt import PAPER_WIDTHS, build_test_receipt

log = logging.getLogger(__name__)


class PrintTestSerializer(serializers.Serializer):
    printer_id = serializers.CharField(max_length=500)
    paper_mm = serializers.ChoiceField(choices=sorted(PAPER_WIDTHS))


class PrintersView(LocalAPIView):
    def get(self, request):
        return Response(
            [{"id": p.id, "name": p.name, "kind": p.kind} for p in printing.list_printers()]
        )


class PrintTestView(LocalAPIView):
    """فاتورة تجريبية: الترسيم ثم الإرسال، والنتيجة الحقيقية تُعاد كما هي."""

    def post(self, request):
        ser = PrintTestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        printer_id = ser.validated_data["printer_id"]
        paper_mm = ser.validated_data["paper_mm"]

        # لا يُقبل إلا معرّف من القائمة المعروضة (يمنع كتابة file: إلى مسار يختاره العميل).
        if printer_id not in {p.id for p in printing.list_printers()}:
            return Response(
                {"ok": False, "detail": "الطابعة غير موجودة في قائمة هذا الجهاز."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        _img, data = build_test_receipt(paper_mm)
        try:
            detail = printing.send_raw(printer_id, data)
        except printing.PrintError as exc:
            log.warning("print-test failed printer=%s paper=%s: %s", printer_id, paper_mm, exc)
            return Response({"ok": False, "detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        log.info("print-test sent printer=%s paper=%s bytes=%d", printer_id, paper_mm, len(data))
        return Response({"ok": True, "detail": detail})
