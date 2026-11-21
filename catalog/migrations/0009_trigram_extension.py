from django.contrib.postgres.operations import TrigramExtension
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0008_product_long_description_product_original_name_and_more'),
    ]

    operations = [
        TrigramExtension(),
    ]
