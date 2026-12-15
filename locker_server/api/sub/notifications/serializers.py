from rest_framework import serializers


class ListNotificationSerializer(serializers.Serializer):
    def to_representation(self, instance):
        return instance.to_json()


class DetailNotificationSerializer(ListNotificationSerializer):
    def to_representation(self, instance):
        return super().to_representation(instance)


class UpdateNotificationMetadataSerializer(serializers.Serializer):
    clicked = serializers.BooleanField(required=False, allow_null=True)
    # member_to_group_share: the emails added so far after a partial add (the notification stays open)
    added_emails = serializers.ListField(
        child=serializers.EmailField(max_length=255), required=False, allow_null=True, max_length=1000
    )


class UpdateNotificationSerializer(serializers.Serializer):
    read = serializers.BooleanField(required=True)
    metadata = UpdateNotificationMetadataSerializer(required=False, allow_null=True)
