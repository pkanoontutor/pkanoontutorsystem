from django.db import migrations
from django.db.models import Max


def add_card(apps, schema_editor):
    Card = apps.get_model("core", "AdminToolCard")
    if not Card.objects.exists() or Card.objects.filter(url__startswith="/announcements").exists():
        return  # empty table -> seeded with defaults (already includes it)
    top = Card.objects.aggregate(m=Max("order"))["m"] or 0
    Card.objects.create(
        section="private", color="c-sand", icon="📢", name="สร้างประกาศ (รูปภาพ)",
        desc="พิมพ์หัวข้อและเนื้อหา แบบข้อๆ หรือเรียงความ ระบบจัดวางและปรับขนาดตัวอักษรให้อัตโนมัติ ลากย้ายได้ แล้วดาวน์โหลดเป็นรูป",
        url="/announcements/", order=top + 10,
    )


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0107_weeklytestscore_full_plus"),
    ]

    operations = [migrations.RunPython(add_card, migrations.RunPython.noop)]
