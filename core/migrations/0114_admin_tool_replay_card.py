from django.db import migrations
from django.db.models import Max


def add_card(apps, schema_editor):
    Card = apps.get_model("core", "AdminToolCard")
    if not Card.objects.exists() or Card.objects.filter(url__startswith="/replays/admin").exists():
        return
    top = Card.objects.aggregate(m=Max("order"))["m"] or 0
    Card.objects.create(section="private", color="c-sky", icon="🎬", name="คลิปติวย้อนหลัง",
                        desc="อัปโหลดวีดีโอ 3 คลิปต่อหัวข้อ นักเรียนดูด้วยเบอร์ผู้ปกครอง หัก 1 ครั้งเมื่อเปิดครั้งแรก",
                        url="/replays/admin/", order=top + 10)


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0111_student_is_free_study"),
    ]

    operations = [migrations.RunPython(add_card, migrations.RunPython.noop)]
