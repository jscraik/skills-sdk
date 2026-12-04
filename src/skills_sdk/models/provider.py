"""Stable import locations for portable provider identity models."""

from skills_sdk.models.provider_inputs import (
    IdentityText as IdentityText,
)
from skills_sdk.models.provider_inputs import (
    ModelIdentityText as ModelIdentityText,
)
from skills_sdk.models.provider_inputs import (
    ProviderIdentity,
    ProviderIdentityV2,
)
from skills_sdk.models.provider_inputs import (
    ProviderSlug as ProviderSlug,
)

__all__ = ["ProviderIdentity", "ProviderIdentityV2"]
