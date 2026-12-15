from app.providers.openai_provider import OpenAIProvider
from app.services.provider_secrets import resolve_provider_credentials


def create_provider(provider_record):
    provider_type = provider_record.provider_type.lower()

    if provider_type == "openai_compatible":
        api_key, base_url = resolve_provider_credentials(provider_record)
        return OpenAIProvider(
            api_key=api_key,
            base_url=base_url,
        )

    raise ValueError(
        f"Unsupported provider type: {provider_type}"
    )
