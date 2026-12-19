import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0118_attendance_replay_lesson"),
    ]

    operations = [
        migrations.AddField(
            model_name="attendance", name="moved_to_class",
            field=models.ForeignKey(blank=True, help_text="มีค่า = วันนี้นักเรียนย้ายไปเรียนกับห้องนี้แทนห้องของตัวเอง (หักจากคอร์สเดิม)", null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="moved_in_attendances", to="core.tutoringclass", verbose_name="ย้ายรอบไปเรียนห้อง"),
        ),
    ]
