import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0123_pretest_result"),
    ]

    operations = [
        migrations.CreateModel(
            name="AdmissionLink",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=20, unique=True, verbose_name="รหัสลิงก์")),
                ("label", models.CharField(blank=True, max_length=200, verbose_name="ชื่อเรียก")),
                ("grade_level", models.CharField(choices=[("p4", "ป.4"), ("p5", "ป.5"), ("p6", "ป.6"), ("m1", "ม.1"), ("m2", "ม.2"), ("m3", "ม.3"), ("m4", "ม.4")], max_length=20, verbose_name="ระดับชั้น")),
                ("time_slot", models.CharField(choices=[("sat_morning", "เสาร์เช้า (08.30-12.30)"), ("sat_afternoon", "เสาร์บ่าย (13.30-17.30)"), ("sun_morning", "อาทิตย์เช้า (08.30-12.30)"), ("sun_afternoon", "อาทิตย์บ่าย (13.30-17.30)"), ("weekday_holiday", "รอบปิดเทอมวันธรรมดา (จันทร์-ศุกร์)")], max_length=20, verbose_name="รอบเวลา")),
                ("request_type", models.CharField(blank=True, choices=[("trial", "จองทดลองเรียน"), ("enroll", "สมัครเรียน"), ("queue", "จองที่นั่งล่วงหน้า")], max_length=20, verbose_name="ประเภท (ว่าง = ให้ผู้ปกครองเลือก)")),
                ("is_active", models.BooleanField(default=True, verbose_name="เปิดใช้")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("tutoring_class", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="admission_links", to="core.tutoringclass", verbose_name="ห้อง")),
            ],
            options={"ordering": ("-is_active", "tutoring_class__name", "-created_at")},
        ),
    ]
