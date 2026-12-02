"""Service errors for the inner knowledge retrieval API."""

from services.errors.base import BaseServiceError


class InnerKnowledgeRetrievalServiceError(BaseServiceError):
    """Base service error with a stable HTTP mapping contract."""

    error_code = "knowledge_retrieve_failed"
    status_code = 500
    default_description = "Knowledge retrieval failed."

    def __init__(self, description: str | None = None):
        self.description = description or self.default_description
        ValueError.__init__(self, self.description)


class InnerKnowledgeRetrieveAppNotFoundError(InnerKnowledgeRetrievalServiceError):
    error_code = "app_not_found"
    status_code = 404
    default_description = "App not found."


class InnerKnowledgeRetrieveAppTenantMismatchError(InnerKnowledgeRetrievalServiceError):
    error_code = "app_tenant_mismatch"
    status_code = 403
    default_description = "App does not belong to caller tenant."


class InnerKnowledgeRetrieveDatasetNotFoundError(InnerKnowledgeRetrievalServiceError):
    error_code = "dataset_not_found"
    status_code = 404
    default_description = "Dataset not found."


class InnerKnowledgeRetrieveDatasetTenantMismatchError(InnerKnowledgeRetrievalServiceError):
    error_code = "dataset_tenant_mismatch"
    status_code = 403
    default_description = "Dataset does not belong to caller tenant."


class InnerKnowledgeRetrieveAipDeniedError(InnerKnowledgeRetrievalServiceError):
    error_code = "aip_resource_access_denied"
    status_code = 403
    default_description = "AIP denied knowledge retrieval."


class InnerKnowledgeRetrieveAipUnavailableError(InnerKnowledgeRetrievalServiceError):
    error_code = "aip_authorization_unavailable"
    status_code = 503
    default_description = "AIP resource authorization is unavailable."


class InnerKnowledgeRetrieveGatewayError(InnerKnowledgeRetrievalServiceError):
    """Preserve a failed gateway/upstream response through the retrieval transport."""

    def __init__(self, error_code: str, description: str, status_code: int) -> None:
        self.error_code = error_code
        self.status_code = status_code
        super().__init__(description)


class ExternalKnowledgeRetrievalError(ValueError):
    """Raised when an external dataset retrieval dependency fails.

    This stays a ``ValueError`` subclass for compatibility with existing callers
    that already treat external retrieval failures as generic retrieval errors,
    while still giving inner API controllers a dedicated error type to map to
    ``502 external_knowledge_failed``.
    """
