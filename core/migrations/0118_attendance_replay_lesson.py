import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0117_attendance_extra_reason"),
    ]

    operations = [
        migrations.AddField(
            model_name="attendance", name="replay_lesson",
            field=models.ForeignKey(blank=True, help_text="มาติว onsite ของชุดนี้แล้ว ดูคลิปชุดเดียวกันจะไม่ถูกหักซ้ำ", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="onsite_attendances", to="core.replaylesson", verbose_name="ชุดคลิปย้อนหลังของรอบนี้"),
        ),
    ]
