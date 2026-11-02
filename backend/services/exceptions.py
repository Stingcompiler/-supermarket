"""أخطاء أوامر الاعتماد.

2ب تحوّلها إلى رموز HTTP: 409 للتكرار المتعارض، 403 للصلاحية، 422 للباقي.
"""


class PostingError(Exception):
    code = "posting_error"

    def __init__(self, message: str, **extra):
        super().__init__(message)
        self.message = message
        self.extra = extra


class IdempotencyConflict(PostingError):
    code = "idempotency_conflict"


class PermissionDeniedError(PostingError):
    code = "permission_denied"


class ShiftError(PostingError):
    code = "shift_error"


class InvalidDocument(PostingError):
    code = "invalid_document"


class InsufficientStock(PostingError):
    code = "insufficient_stock"


class CreditLimitExceeded(PostingError):
    code = "credit_limit_exceeded"


class DiscountLimitExceeded(PostingError):
    code = "discount_over_limit"


class AlreadyReversed(PostingError):
    code = "already_reversed"
