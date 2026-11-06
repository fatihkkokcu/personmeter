from django.db import migrations


def publish_existing_persons(apps, schema_editor):
    """Mevcut profillerin görünürlüğünü koru.

    publication_status alanının varsayılanı "pending" olduğu için, veri
    taşıması yapılmazsa şemayı güncelleyen her kurulumda tüm katalog aniden
    görünmez olurdu. Bu geçiş mevcut kayıtları yayında bırakır; yani bu
    migration DAVRANIŞI DEĞİŞTİRMEZ, yalnızca bundan sonra eklenecek
    profilleri onay kuyruğuna alır.

    Kamu figürü işareti yalnızca Wikipedia bağlantısı olan kayıtlara verilir
    (bunlar seed komutuyla gelen, kamusal kimliği doğrulanabilir kişilerdir).
    Kalanlar yayında kalır ama işaretsizdir; operatörün bunları elden
    geçirmesi gerekir — `review_unverified_persons` komutu bu listeyi verir.
    """
    Person = apps.get_model("core", "Person")

    Person.objects.update(publication_status="published")
    Person.objects.exclude(wikipedia_url="").update(
        is_public_figure=True,
        public_figure_basis="Wikipedia kaynaklı kayıt (otomatik işaretlendi)",
    )


def unpublish_all(apps, schema_editor):
    Person = apps.get_model("core", "Person")
    Person.objects.update(publication_status="pending", is_public_figure=False)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0014_person_is_public_figure_person_public_figure_basis_and_more"),
    ]

    operations = [
        migrations.RunPython(publish_existing_persons, unpublish_all),
    ]
