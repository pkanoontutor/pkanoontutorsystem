import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0112_admin_tool_sheet_labels_card"),
    ]

    operations = [
        migrations.CreateModel(
            name="ReplayLesson",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=255, verbose_name="ชื่อคลิป/หัวข้อ")),
                ("description", models.TextField(blank=True, verbose_name="รายละเอียด")),
                ("class_date", models.DateField(blank=True, null=True, verbose_name="วันที่สอน")),
                ("video1", models.CharField(blank=True, max_length=255, verbose_name="ไฟล์วีดีโอ 1")),
                ("video2", models.CharField(blank=True, max_length=255, verbose_name="ไฟล์วีดีโอ 2")),
                ("video3", models.CharField(blank=True, max_length=255, verbose_name="ไฟล์วีดีโอ 3")),
                ("video1_label", models.CharField(blank=True, max_length=120, verbose_name="ชื่อวีดีโอ 1")),
                ("video2_label", models.CharField(blank=True, max_length=120, verbose_name="ชื่อวีดีโอ 2")),
                ("video3_label", models.CharField(blank=True, max_length=120, verbose_name="ชื่อวีดีโอ 3")),
                ("is_active", models.BooleanField(default=True, verbose_name="เปิดให้ดู")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("tutoring_class", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="replay_lessons", to="core.tutoringclass", verbose_name="คลาส (ถ้ามี)")),
            ],
            options={"verbose_name": "Replay Lesson", "verbose_name_plural": "Replay Lessons", "ordering": ("-class_date", "-created_at")},
        ),
        migrations.CreateModel(
            name="ReplayView",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("phone", models.CharField(blank=True, max_length=50, verbose_name="เบอร์ที่ใช้เข้า")),
                ("viewed_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("last_seen_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("open_count", models.PositiveIntegerField(default=1)),
                ("adjustment", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to="core.sessionadjustment")),
                ("attendance", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to="core.attendance")),
                ("enrollment", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="replay_views", to="core.enrollment")),
                ("lesson", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="views", to="core.replaylesson")),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="replay_views", to="core.student")),
            ],
            options={"verbose_name": "Replay View", "verbose_name_plural": "Replay Views", "ordering": ("-viewed_at",)},
        ),
        migrations.AddConstraint(
            model_name="replayview",
            constraint=models.UniqueConstraint(fields=("lesson", "student"), name="uniq_replay_view_per_student"),
        ),
    ]
