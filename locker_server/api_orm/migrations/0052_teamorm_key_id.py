from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api_orm', '0051_teamorm_key_rotation_date'),
    ]

    operations = [
        migrations.AddField(
            model_name='teamorm',
            name='key_id',
            field=models.CharField(default=None, max_length=32, null=True),
        ),
    ]
