from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api_orm', '0050_alter_teamorm_key'),
    ]

    operations = [
        migrations.AddField(
            model_name='teamorm',
            name='key_rotation_date',
            field=models.FloatField(null=True),
        ),
    ]
