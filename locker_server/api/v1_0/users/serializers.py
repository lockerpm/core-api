import base64
import binascii
import re

from rest_framework import serializers

from locker_server.shared.constants.account import LOGIN_METHOD_PASSWORD, LOGIN_METHOD_PASSWORDLESS, \
    DEFAULT_KDF_ITERATIONS, DEFAULT_KDF_MEMORY, DEFAULT_KDF_PARALLELISM, PQ_PUBLIC_KEY_SIZE, \
    PQ_ENCRYPTED_PRIVATE_KEY_MAX_LENGTH
from locker_server.shared.constants.ciphers import KDF_TYPE, KDF_TYPE_PBKDF2_SHA256, KDF_TYPE_ARGON2ID
from locker_server.shared.constants.device_type import LIST_CLIENT_ID, LIST_DEVICE_TYPE
from locker_server.shared.constants.factor2 import LIST_FA2_METHOD
from locker_server.shared.constants.lang import LANG_ENGLISH, LANG_VIETNAM
from locker_server.shared.constants.transactions import *


class UserMeSerializer(serializers.Serializer):
    def to_representation(self, instance):
        data = {
            "email": instance.email,
            "name": instance.full_name,
            "timeout": instance.timeout,
            "timeout_action": instance.timeout_action,
            "is_pwd_manager": instance.activated,
            "pwd_user_id": str(instance.user_id),
            "language": instance.language,
            "sync_all_platforms": instance.sync_all_platforms,
            "is_password_changed": instance.is_password_changed,
            "login_method": instance.login_method,
            "avatar": instance.get_avatar(),
            "is_super_admin": instance.is_super_admin,
            "kdf": instance.kdf,
            "kdf_iterations": instance.kdf_iterations,
            "hide_master_password": instance.hide_master_password,
        }
        show_key_param = self.context["request"].query_params.get("show_key", "0")
        if show_key_param == "1":
            data.update({
                "key": instance.key,
                "public_key": instance.public_key,
                "private_key": instance.private_key,
                "pq_public_key": instance.pq_public_key,
                "pq_private_key": instance.pq_encrypted_private_key,
            })
        return data


class UserScoreUpdateSerializer(serializers.Serializer):
    cipher0 = serializers.IntegerField(min_value=0, required=False)
    cipher1 = serializers.IntegerField(min_value=0, required=False)
    cipher2 = serializers.IntegerField(min_value=0, required=False)
    cipher3 = serializers.IntegerField(min_value=0, required=False)
    cipher4 = serializers.IntegerField(min_value=0, required=False)
    cipher5 = serializers.IntegerField(min_value=0, required=False)
    cipher6 = serializers.IntegerField(min_value=0, required=False)
    cipher7 = serializers.IntegerField(min_value=0, required=False)


class UserUpdateMeSerializer(serializers.Serializer):
    timeout = serializers.IntegerField(allow_null=True, min_value=-1, required=False)
    timeout_action = serializers.ChoiceField(choices=["lock", "logOut"], required=False)
    scores = UserScoreUpdateSerializer(allow_null=True, required=False, many=False)
    language = serializers.ChoiceField(choices=[LANG_ENGLISH, LANG_VIETNAM], required=False)
    name = serializers.CharField(required=False, max_length=512, allow_blank=False)
    sync_all_platforms = serializers.BooleanField(required=False)
    hide_master_password = serializers.BooleanField(required=False)

    def to_internal_value(self, data):
        # Only keep the declared fields, the other fields (is_super_admin, email, etc.) must not be updated
        validated_data = super().to_internal_value(data)
        # The repository reads the scores by the cipher types ("0".."7"), not by the serializer field names
        scores = data.get("scores")
        if isinstance(scores, dict):
            validated_data["scores"] = {
                key: value for key, value in scores.items()
                if key in [str(i) for i in range(8)] and isinstance(value, int) and not isinstance(value, bool)
                and value >= 0
            }
        name = validated_data.pop("name", None)
        if name:
            validated_data["full_name"] = name
        return validated_data


class EncryptedPairKey(serializers.Serializer):
    encrypted_private_key = serializers.CharField()
    public_key = serializers.CharField()


# EncString type 2 (AES-CBC-256 + HMAC-SHA256): "2.<iv>|<data>|<mac>", each part is base64
PQ_ENC_STRING_REGEX = re.compile(r"^2\.[A-Za-z0-9+/=]+\|[A-Za-z0-9+/=]+\|[A-Za-z0-9+/=]+$")


def validate_pq_public_key(value: str) -> str:
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise serializers.ValidationError("The public key is not valid base64")
    if len(decoded) != PQ_PUBLIC_KEY_SIZE:
        raise serializers.ValidationError(f"The public key must be {PQ_PUBLIC_KEY_SIZE} bytes")
    return value


def validate_pq_encrypted_private_key(value: str) -> str:
    if not PQ_ENC_STRING_REGEX.fullmatch(value):
        raise serializers.ValidationError("The encrypted private key is not a valid EncString")
    return value


class EncryptedPQPairKey(serializers.Serializer):
    """
    The post-quantum (ML-KEM-768 + ECDH P-384) key pair of a user
    """
    public_key = serializers.CharField(validators=[validate_pq_public_key])
    encrypted_private_key = serializers.CharField(
        max_length=PQ_ENCRYPTED_PRIVATE_KEY_MAX_LENGTH, validators=[validate_pq_encrypted_private_key]
    )


class UserPQKeysSerializer(EncryptedPQPairKey):
    master_password_hash = serializers.CharField()


class UserRegisterSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=255)
    full_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    kdf = serializers.IntegerField(default=KDF_TYPE_PBKDF2_SHA256)
    kdf_iterations = serializers.IntegerField(default=DEFAULT_KDF_ITERATIONS)
    kdf_memory = serializers.IntegerField(required=False, allow_null=True)
    kdf_parallelism = serializers.IntegerField(required=False, allow_null=True)
    key = serializers.CharField()
    keys = EncryptedPairKey(many=False)
    pq_keys = EncryptedPQPairKey(many=False, required=False, allow_null=True)
    master_password_hash = serializers.CharField(allow_blank=False)
    master_password_hint = serializers.CharField(allow_blank=True, max_length=128)
    score = serializers.FloatField(required=False, allow_null=True, default=0)
    trial_plan = serializers.ChoiceField(
        choices=[PLAN_TYPE_PM_FREE, PLAN_TYPE_PM_PREMIUM, PLAN_TYPE_PM_FAMILY, PLAN_TYPE_PM_ENTERPRISE],
        required=False, allow_null=True
    )
    is_trial_promotion = serializers.BooleanField(default=False, allow_null=True, required=False)
    enterprise_name = serializers.CharField(required=False, allow_null=True)

    def validate(self, data):
        kdf_type = data.get("kdf", KDF_TYPE_PBKDF2_SHA256)
        if not KDF_TYPE.get(kdf_type):
            raise serializers.ValidationError(detail={"kdf": ["This KDF Type is not valid"]})
        kdf_iterations = data.get("kdf_iterations", DEFAULT_KDF_ITERATIONS)
        if kdf_iterations < 1 or kdf_iterations > 1000000:
            raise serializers.ValidationError(detail={
                "kdf_iterations": ["KDF iterations must be between 1 and 1000000"]
            })
        kdf_memory = data.get("kdf_memory")
        kdf_parallelism = data.get("kdf_parallelism")
        if kdf_type == KDF_TYPE_ARGON2ID:
            if not kdf_memory:
                data["kdf_memory"] = DEFAULT_KDF_MEMORY
            if not kdf_parallelism:
                data["kdf_parallelism"] = DEFAULT_KDF_PARALLELISM

        return data


class UserSessionSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=255)
    password = serializers.CharField()
    client_id = serializers.ChoiceField(choices=LIST_CLIENT_ID)
    device_identifier = serializers.CharField()
    device_name = serializers.CharField(required=False, allow_blank=True)
    device_type = serializers.IntegerField(required=False)

    def validate(self, data):
        device_type = data.get("device_type")
        if device_type and device_type not in LIST_DEVICE_TYPE:
            raise serializers.ValidationError(detail={"device_type": ["The device type is not valid"]})
        return data


class UserSessionByOtpSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=255)
    password = serializers.CharField()
    client_id = serializers.ChoiceField(choices=LIST_CLIENT_ID)
    device_identifier = serializers.CharField()
    device_name = serializers.CharField(required=False, allow_blank=True)
    device_type = serializers.IntegerField(required=False)
    otp = serializers.CharField(required=True)
    method = serializers.ChoiceField(choices=LIST_FA2_METHOD)
    save_device = serializers.BooleanField(default=False)

    def validate(self, data):
        device_type = data.get("device_type")
        if device_type and device_type not in LIST_DEVICE_TYPE:
            raise serializers.ValidationError(detail={"device_type": ["The device type is not valid"]})
        return data


class DeviceFcmSerializer(serializers.Serializer):
    fcm_id = serializers.CharField(max_length=255, allow_null=True)
    device_identifier = serializers.CharField(max_length=128)


class UserChangePasswordSerializer(serializers.Serializer):
    key = serializers.CharField()
    master_password_hash = serializers.CharField()
    new_master_password_hash = serializers.CharField()
    new_master_password_hint = serializers.CharField(allow_blank=True, max_length=128, required=False)
    score = serializers.FloatField(required=False, allow_null=True)
    login_method = serializers.ChoiceField(choices=[LOGIN_METHOD_PASSWORD, LOGIN_METHOD_PASSWORDLESS], required=False)
    kdf = serializers.IntegerField(required=False)
    kdf_iterations = serializers.IntegerField(required=False)
    kdf_memory = serializers.IntegerField(required=False, allow_null=True)
    kdf_parallelism = serializers.IntegerField(required=False, allow_null=True)

    def validate(self, data):
        kdf_iterations = data.get("kdf_iterations")
        if kdf_iterations and (kdf_iterations < 1 or kdf_iterations > 1000000):
            raise serializers.ValidationError(detail={
                "kdf_iterations": ["KDF iterations must be between 1 and 1000000"]
            })
        kdf_type = data.get("kdf")
        if kdf_type and not KDF_TYPE.get(kdf_type):
            raise serializers.ValidationError(detail={"kdf": ["This KDF Type is not valid"]})
        kdf_memory = data.get("kdf_memory")
        kdf_parallelism = data.get("kdf_parallelism")
        if kdf_type and kdf_type == KDF_TYPE_ARGON2ID:
            if not kdf_memory:
                data["kdf_memory"] = DEFAULT_KDF_MEMORY
            if not kdf_parallelism:
                data["kdf_parallelism"] = DEFAULT_KDF_PARALLELISM
        return data


class UserCheckPasswordSerializer(serializers.Serializer):
    master_password_hash = serializers.CharField()
    email = serializers.EmailField()


class UserMasterPasswordHashSerializer(serializers.Serializer):
    master_password_hash = serializers.CharField()


class UpdateOnboardingProcessSerializer(serializers.Serializer):
    vault_to_dashboard = serializers.BooleanField(required=False)
    welcome = serializers.BooleanField(required=False)
    tutorial = serializers.BooleanField(required=False)
    tutorial_process = serializers.ListField(
        child=serializers.CharField(max_length=128), required=False, allow_empty=True, max_length=16
    )
    enterprise_onboarding = serializers.ListField(
        child=serializers.IntegerField(), required=False, max_length=10
    )
    enterprise_onboarding_skip = serializers.BooleanField(required=False)

    def validate(self, data):
        enterprise_onboarding = data.get("enterprise_onboarding")
        if enterprise_onboarding:
            if len([e for e in enterprise_onboarding if e > 10]) > 0:
                raise serializers.ValidationError(detail={
                    "enterprise_onboarding": ["The enterprise onboarding is not valid"]
                })
        return data


class UserDeviceSerializer(serializers.Serializer):
    def to_representation(self, instance):
        data = {
            "client_id": instance.client_id,
            "device_name": instance.device_name,
            "device_type": instance.device_type,
            "device_identifier": instance.device_identifier,
            "last_login": instance.last_login,
            "os": instance.os,
            "browser": instance.browser,
            "is_active": instance.is_active
        }
        return data


class PreloginSerializer(serializers.Serializer):
    email = serializers.EmailField(required=True)


class UserResetPasswordSerializer(serializers.Serializer):
    token = serializers.CharField()
    new_password = serializers.CharField(max_length=256)
    new_key = serializers.CharField(required=False)
    keys = EncryptedPairKey(many=False)
    pq_keys = EncryptedPQPairKey(many=False, required=False, allow_null=True)
    kdf = serializers.IntegerField(default=KDF_TYPE_PBKDF2_SHA256)
    kdf_iterations = serializers.IntegerField(default=DEFAULT_KDF_ITERATIONS, required=False)
    kdf_memory = serializers.IntegerField(required=False, allow_null=True)
    kdf_parallelism = serializers.IntegerField(required=False, allow_null=True)
    full_name = serializers.CharField(required=False, allow_blank=False)
    login_method = serializers.ChoiceField(choices=[LOGIN_METHOD_PASSWORD, LOGIN_METHOD_PASSWORDLESS])

    def validate(self, data):
        kdf_type = data.get("kdf", KDF_TYPE_PBKDF2_SHA256)
        if not KDF_TYPE.get(kdf_type):
            raise serializers.ValidationError(detail={"kdf": ["This KDF Type is not valid"]})
        kdf_iterations = data.get("kdf_iterations")
        if kdf_iterations and (kdf_iterations < 1 or kdf_iterations > 1000000):
            raise serializers.ValidationError(detail={
                "kdf_iterations": ["KDF iterations must be between 1 and 1000000"]
            })
        kdf_memory = data.get("kdf_memory")
        kdf_parallelism = data.get("kdf_parallelism")
        if kdf_type == KDF_TYPE_ARGON2ID:
            if not kdf_memory:
                data["kdf_memory"] = DEFAULT_KDF_MEMORY
            if not kdf_parallelism:
                data["kdf_parallelism"] = DEFAULT_KDF_PARALLELISM

        return data


class UserAccessTokenSerializer(serializers.Serializer):
    token = serializers.CharField()
    client_id = serializers.ChoiceField(choices=LIST_CLIENT_ID)
    device_identifier = serializers.CharField()
    device_name = serializers.CharField(required=False, allow_blank=True)
    device_type = serializers.IntegerField(required=False)


class DetailUserSerializer(serializers.Serializer):
    def to_representation(self, instance):
        data = {
            "id": instance.user_id,
            "internal_id": instance.internal_id,
            "creation_date": instance.creation_date,
            "revision_date": instance.revision_date,
            "first_login": instance.first_login,
            "activated": instance.activated,
            "activated_date": instance.activated_date,
            "account_revision_date": instance.account_revision_date,
            "master_password_score": instance.master_password_score,
            "timeout": instance.timeout,
            "timeout_action": instance.timeout_action
        }
        return data


class ListUserSerializer(DetailUserSerializer):
    def to_representation(self, instance):
        return super().to_representation(instance)
