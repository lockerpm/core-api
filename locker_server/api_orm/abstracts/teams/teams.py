import uuid

from django.db import models


class AbstractTeamORM(models.Model):
    id = models.CharField(primary_key=True, max_length=128, default=uuid.uuid4)
    name = models.CharField(max_length=128, blank=True, default="My Team")
    description = models.CharField(max_length=255, blank=True, default="")
    creation_date = models.FloatField(null=True)
    revision_date = models.FloatField(null=True)
    locked = models.BooleanField(default=False)
    business_name = models.CharField(max_length=128, blank=True, default="")
    # The team key encrypted for the owner: RSA (type 4) or post-quantum hybrid (type 7, ~2.5k chars)
    key = models.TextField(null=True)
    default_collection_name = models.CharField(max_length=512, null=True)
    public_key = models.TextField(null=True)
    private_key = models.TextField(null=True)
    personal_share = models.BooleanField(default=False)
    # The last time the owner rotated the key of this share (post-quantum migration)
    key_rotation_date = models.FloatField(null=True)
    # The ID of the current share key (base64 of 16 bytes, derived by the clients). Set by the key rotation only:
    # null means the writes are not checked
    key_id = models.CharField(max_length=32, null=True, default=None)

    class Meta:
        abstract = True

    @classmethod
    def create(cls, **data):
        raise NotImplementedError

    def lock_pm_team(self, lock: bool):
        self.locked = lock
        self.save()
