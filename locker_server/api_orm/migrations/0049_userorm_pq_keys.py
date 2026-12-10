from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api_orm', '0048_quickshareorm_disabled_boolean'),
    ]

    operations = [
        migrations.AddField(
            model_name='userorm',
            name='pq_public_key',
            field=models.TextField(null=True),
        ),
        migrations.AddField(
            model_name='userorm',
            name='pq_encrypted_private_key',
            field=models.CharField(max_length=512, null=True),
        ),
    ]
