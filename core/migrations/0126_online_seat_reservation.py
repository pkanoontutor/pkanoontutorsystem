import django.db.models.deletion
from django.db import migrations, models

GRADES = [("p4", "ป.4"), ("p5", "ป.5"), ("p6", "ป.6"), ("m1", "ม.1"), ("m2", "ม.2"), ("m3", "ม.3"), ("m4", "ม.4")]
SLOTS = [("sat_morning", "เสาร์เช้า (08.30-12.30)"), ("sat_afternoon", "เสาร์บ่าย (13.30-17.30)"), ("sun_morning", "อาทิตย์เช้า (08.30-12.30)"), ("sun_afternoon", "อาทิตย์บ่าย (13.30-17.30)"), ("weekday_holiday", "รอบปิดเทอมวันธรรมดา (จันทร์-ศุกร์)")]


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0125_star_spend"),
    ]

    operations = [
        migrations.AddField("seatcourse", "is_public", models.BooleanField(default=False, verbose_name="แสดงในหน้าจองออนไลน์")),
        migrations.AddField("seatcourse", "grade_level", models.CharField(blank=True, choices=GRADES, max_length=20, verbose_name="ระดับชั้น")),
        migrations.AddField("seatcourse", "time_slot", models.CharField(blank=True, choices=SLOTS, max_length=20, verbose_name="รอบเวลา")),
        migrations.AddField("seatcourse", "tutoring_class", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="seat_courses", to="core.tutoringclass", verbose_name="ผูกกับ Class")),
        migrations.AddField("seatcourse", "start_date", models.DateField(blank=True, null=True, verbose_name="เริ่มเรียนประมาณ")),
        migrations.AddField("seatbooking", "full_name", models.CharField(blank=True, max_length=300, verbose_name="ชื่อ-นามสกุล")),
        migrations.AddField("seatbooking", "school", models.CharField(blank=True, max_length=255, verbose_name="โรงเรียน")),
        migrations.AddField("seatbooking", "source", models.CharField(default="staff", max_length=10, verbose_name="ช่องทาง")),
        migrations.AlterField("seatbooking", "status", models.CharField(choices=[("booked", "จองแล้ว"), ("waiting", "คิวสำรอง"), ("enrolled", "เข้าเรียนแล้ว"), ("cancelled", "ยกเลิก")], default="booked", max_length=10, verbose_name="สถานะ")),
    ]
