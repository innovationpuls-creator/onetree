from uuid import uuid4

from app.models import (
    UserCustomModel,
    UserModelPreferences,
    UserModelProvider,
    UserModelUsageLog,
)


def personal_model_rows(
    uid: str,
) -> tuple[UserModelProvider, UserCustomModel, UserModelPreferences, UserModelUsageLog]:
    return (
        UserModelProvider(
            id=uuid4().hex,
            user_uid=uid,
            provider_id="test-provider",
            secret_encrypted="synthetic-ciphertext",
        ),
        UserCustomModel(
            id=uuid4().hex,
            user_uid=uid,
            provider_id="test-provider",
            model_id="test-model",
        ),
        UserModelPreferences(
            user_uid=uid,
            default_model_ref={
                "provider_id": "test-provider",
                "model_id": "test-model",
            },
        ),
        UserModelUsageLog(
            usage_id=uuid4().hex,
            user_uid=uid,
            provider_id="test-provider",
            model_id="test-model",
            scene="chat_profile",
            input_tokens=12,
        ),
    )
