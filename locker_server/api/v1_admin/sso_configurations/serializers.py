from urllib.parse import urlparse

from django.conf import settings
from rest_framework import serializers

from locker_server.shared.utils.network import validate_outbound_https_url
from locker_server.shared.constants.sso_provider import LIST_OAUTH2_BEHAVIOR, OAUTH2_BEHAVIOR_POST, \
    LIST_VALID_SSO_PROVIDERS, SSO_PROVIDER_OAUTH2


class DetailSSOConfigurationSerializer(serializers.Serializer):
    def to_representation(self, instance):
        data = {
            "id": instance.sso_configuration_id,
            "identifier": instance.identifier,
            "enabled": instance.enabled,
            "sso_provider": instance.sso_provider.sso_provider_id,
            "sso_provider_options": instance.sso_provider_options,
            "creation_date": instance.creation_date,
            "revision_date": instance.revision_date
        }
        if instance.created_by:
            data.update({
                "created_by": {
                    "id": instance.created_by.user_id,
                    "username": instance.created_by.username
                }
            })
        return data


class OAuth2OptionSerializer(serializers.Serializer):
    client_id = serializers.CharField(required=True)
    client_secret = serializers.CharField(required=True)
    authority = serializers.URLField(required=False)
    authorization_endpoint = serializers.URLField(required=True)
    token_endpoint = serializers.URLField(required=False)
    redirect_behavior = serializers.ChoiceField(choices=LIST_OAUTH2_BEHAVIOR, default=OAUTH2_BEHAVIOR_POST)
    userinfo_endpoint = serializers.URLField(required=False, allow_null=True, allow_blank=True)
    metadata_url = serializers.URLField(required=False, allow_null=True, allow_blank=True)
    scopes = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    user_id_claim_types = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    email_claim_types = serializers.CharField(required=False, allow_null=True, allow_blank=True, default="email")
    name_claim_types = serializers.CharField(required=False, allow_null=True, allow_blank=True, default="name")

    @staticmethod
    def _require_https(value):
        if value and urlparse(value).scheme != "https":
            raise serializers.ValidationError("Only https urls are allowed")
        return value

    @staticmethod
    def _require_outbound_url(value):
        """ The backend calls this url, so it must not point to the internal network """
        if not value:
            return value
        try:
            return validate_outbound_https_url(value, allowed_hosts=settings.SSO_ALLOWED_HOSTS)
        except ValueError as e:
            raise serializers.ValidationError(str(e))

    def validate_authority(self, value):
        return self._require_https(value)

    def validate_authorization_endpoint(self, value):
        return self._require_https(value)

    def validate_metadata_url(self, value):
        return self._require_https(value)

    def validate_token_endpoint(self, value):
        return self._require_outbound_url(value)

    def validate_userinfo_endpoint(self, value):
        return self._require_outbound_url(value)


class UpdateSSOConfigurationSerializer(serializers.Serializer):
    sso_provider = serializers.ChoiceField(choices=LIST_VALID_SSO_PROVIDERS, required=True)
    identifier = serializers.CharField(max_length=255, required=True, allow_blank=False)
    enabled = serializers.BooleanField(required=False, default=False)
    sso_provider_options = serializers.DictField(required=False, allow_null=True)

    def validate(self, data):
        sso_provider = data.get("sso_provider")
        sso_provider_options = data.get("sso_provider_options")
        option_srl = None
        option_is_valid = None
        if sso_provider == SSO_PROVIDER_OAUTH2:
            option_srl = OAuth2OptionSerializer(data=sso_provider_options)
        if option_srl:
            option_is_valid = option_srl.is_valid(raise_exception=False)
        if option_is_valid is not None and option_is_valid is False:
            # option_srl.errors
            raise serializers.ValidationError(detail={"sso_provider_options": option_srl.errors})
        data["sso_provider_options"] = option_srl.validated_data
        return data
