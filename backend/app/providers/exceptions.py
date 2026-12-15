class ProviderOutcomeUnknown(Exception):
    """Provider may have processed the request, but no response was received."""


class ProviderRetryableError(Exception):
    """Provider definitively rejected the request with a retryable response."""


class ProviderAvailabilityError(Exception):
    """Provider returned a confirmed availability-related HTTP failure."""