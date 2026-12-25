import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0122_schedule_resend_and_availability"),
    ]

    operations = [
        migrations.CreateModel(
            name="PretestResult",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("seat_no", models.CharField(max_length=20, unique=True, verbose_name="เลขที่นั่งสอบ")),
                ("first_name", models.CharField(blank=True, max_length=150, verbose_name="ชื่อจริง")),
                ("last_name", models.CharField(blank=True, max_length=150, verbose_name="นามสกุล")),
                ("grade", models.CharField(blank=True, max_length=10, verbose_name="ชั้น")),
                ("school", models.CharField(blank=True, max_length=150, verbose_name="โรงเรียน")),
                ("total", models.FloatField(default=0, verbose_name="คะแนนรวม")),
                ("total_full", models.PositiveIntegerField(default=0, verbose_name="คะแนนเต็ม")),
                ("t_score", models.FloatField(blank=True, null=True, verbose_name="คะแนน T รวม (ในชั้น)")),
                ("rank_grade", models.PositiveIntegerField(blank=True, null=True, verbose_name="ลำดับในชั้น")),
                ("grade_count", models.PositiveIntegerField(blank=True, null=True, verbose_name="ผู้สอบในชั้น")),
                ("rank_all", models.PositiveIntegerField(blank=True, null=True, verbose_name="ลำดับรวมทุกชั้น")),
                ("all_count", models.PositiveIntegerField(blank=True, null=True, verbose_name="ผู้สอบทั้งหมด")),
                ("subjects", models.JSONField(blank=True, default=dict, verbose_name="คะแนนรายวิชา")),
                ("manual_link", models.BooleanField(default=False, verbose_name="ผูกนักเรียนเอง")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("application", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="results", to="core.pretestapplication", verbose_name="ใบสมัคร")),
                ("student", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="pretest_results", to="core.student", verbose_name="นักเรียนในระบบ")),
            ],
            options={"ordering": ("grade", "-total")},
        ),
    ]
