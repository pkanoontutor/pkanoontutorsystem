from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0116_copy_replay_clips"),
    ]

    operations = [
        migrations.AddField(
            model_name="attendance", name="extra_reason",
            field=models.CharField(blank=True, default="", help_text="มีข้อความ = เป็นครั้งที่หักเพิ่มนอกวันเรียนปกติ (ผู้ปกครองเห็นเหตุผลนี้)", max_length=200, verbose_name="เหตุผลที่หักเพิ่ม"),
        ),
    ]
