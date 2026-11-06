from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0012_normalize_person_slugs"),
    ]

    operations = [
        migrations.AddField(
            model_name="person",
            name="image_attribution_url",
            field=models.URLField(blank=True),
        ),
        migrations.AddField(
            model_name="person",
            name="wikipedia_url",
            field=models.URLField(blank=True),
        ),
    ]
