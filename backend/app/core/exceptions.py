class LimitlessDomainError(Exception):
    """Base exception for pure domain/business-rule failures."""


class ResourceNotFoundError(LimitlessDomainError):
    """Raised when a requested entity does not exist or is not owned by the caller."""


class InvalidSubmissionError(LimitlessDomainError):
    """Raised when client input violates domain semantics or cross-entity rules."""


class DuplicateResourceError(LimitlessDomainError):
    """Raised when creating an entity that violates uniqueness rules."""


class WorkflowConflictError(LimitlessDomainError):
    """Raised when a workflow state transition or resume is invalid for its current status."""


class LLMServiceError(LimitlessDomainError):
    """Raised when an LLM request fails due to transient outage or invalid output."""


class LLMConfigurationError(LLMServiceError):
    """Raised when LLM credentials or client configuration are missing or invalid."""
