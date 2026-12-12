from django.db import migrations
from django.db.models import Max


def add_card(apps, schema_editor):
    Card = apps.get_model("core", "AdminToolCard")
    if not Card.objects.exists() or Card.objects.filter(url__startswith="/sheet-labels").exists():
        return
    top = Card.objects.aggregate(m=Max("order"))["m"] or 0
    Card.objects.create(section="private", color="c-teal", icon="🏷️", name="บัตรติดชั้นวางชีท",
                        desc="เลือกชีทจากระบบ เลือกจำนวนช่องต่อ A4 แล้วปรินท์บัตรรหัสชีท วิชา ระดับชั้น",
                        url="/sheet-labels/", order=top + 10)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0111_student_is_free_study"),
    ]

    operations = [migrations.RunPython(add_card, migrations.RunPython.noop)]
