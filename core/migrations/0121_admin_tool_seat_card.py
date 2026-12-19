from django.db import migrations
from django.db.models import Max


def add_card(apps, schema_editor):
    Card = apps.get_model("core", "AdminToolCard")
    if not Card.objects.exists() or Card.objects.filter(url__startswith="/seat-bookings").exists():
        return
    top = Card.objects.aggregate(m=Max("order"))["m"] or 0
    Card.objects.create(section="private", color="c-teal", icon="🪑", name="จองที่นั่งคอร์สใหม่",
                        desc="บันทึกว่าใครจองคอร์สใหม่บ้าง รับกี่ที่ เหลือกี่ที่ พร้อมคิวสำรอง",
                        url="/seat-bookings/", order=top + 10)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0120_seat_bookings"),
    ]

    operations = [migrations.RunPython(add_card, migrations.RunPython.noop)]
