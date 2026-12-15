from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api_orm', '0049_userorm_pq_keys'),
    ]

    operations = [
        migrations.AlterField(
            model_name='teamorm',
            name='key',
            field=models.TextField(null=True),
        ),
    ]
