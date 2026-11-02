"""JSON بلغة المستخدم: رسائل الخادم تُترجم للإنجليزية حين تكون لغة الموظف الإنجليزية."""

from rest_framework.renderers import JSONRenderer

from backend.core import i18n


def request_language(request) -> str:
    user = getattr(request, "user", None)
    lang = getattr(user, "language", None) if getattr(user, "is_authenticated", False) else None
    if lang in i18n.LANGS:
        return lang
    from backend.core import store_settings

    lang = store_settings.load().get("language", "ar")
    return lang if lang in i18n.LANGS else "ar"


class LocalizedJSONRenderer(JSONRenderer):
    def render(self, data, accepted_media_type=None, renderer_context=None):
        request = (renderer_context or {}).get("request")
        if request is not None and data is not None:
            data = i18n.translate_payload(data, request_language(request))
        return super().render(data, accepted_media_type, renderer_context)
