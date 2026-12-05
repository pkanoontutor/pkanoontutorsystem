from django.db import migrations
from django.db.models import Max

CARDS = [
    ("c-teal", "👩‍🏫", "โปรไฟล์ติวเตอร์ / เรทค่าสอน", "ตารางเรทค่าสอนและค่าเดินทางตามช่วงชม. เรทออนไลน์ และข้อมูลบัญชีของติวเตอร์ทุกคนในหน้าเดียว", "/tutor-rates/"),
    ("c-sand", "🧑‍💼", "ค่าจ้างแอดมินรายเดือน", "กรอกค่าจ้างประจำ ประจำพิเศษ ค่ารีวิว ค่าอื่นๆ รายเดือน ระบบหารจ่ายรายสัปดาห์ให้", "/admin-pay/"),
    ("c-sage", "💸", "รายงานจ่ายเงินรายสัปดาห์", "สัปดาห์นี้ต้องจ่ายใคร เท่าไร ค่าอะไรบ้าง แจกแจงรายวัน Copy/Save รูปรายคน", "/pay-report/"),
]


def forwards(apps, schema_editor):
    Card = apps.get_model("core", "AdminToolCard")
    if not Card.objects.exists():
        return
    old = Card.objects.filter(url__startswith="/tutor-pay").first()
    base = old.order if old else (Card.objects.aggregate(m=Max("order"))["m"] or 0) + 10
    section = old.section if old else "private"
    for i, (color, icon, name, desc, url) in enumerate(CARDS):
        if not Card.objects.filter(url=url).exists():
            Card.objects.create(section=section, color=color, icon=icon, name=name, desc=desc, url=url, order=base + i)
    # the old audit page stays reachable by its link; only its card goes
    Card.objects.filter(url__startswith="/tutor-pay").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0109_tutor_rates_admin_pay"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
