import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0119_attendance_moved_to_class"),
    ]

    operations = [
        migrations.CreateModel(
            name="SeatCourse",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=200, verbose_name="ชื่อคอร์ส")),
                ("schedule", models.CharField(blank=True, max_length=200, verbose_name="วันเวลาเรียน")),
                ("seats", models.PositiveIntegerField(default=10, verbose_name="จำนวนที่นั่ง")),
                ("note", models.TextField(blank=True, verbose_name="หมายเหตุ")),
                ("is_open", models.BooleanField(default=True, verbose_name="เปิดรับจอง")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={"verbose_name": "Seat Course", "verbose_name_plural": "Seat Courses", "ordering": ("-is_open", "-created_at")},
        ),
        migrations.CreateModel(
            name="SeatBooking",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=200, verbose_name="ชื่อ")),
                ("phone", models.CharField(blank=True, max_length=100, verbose_name="เบอร์ / LINE")),
                ("note", models.CharField(blank=True, max_length=300, verbose_name="หมายเหตุ")),
                ("status", models.CharField(choices=[("booked", "จองแล้ว"), ("waiting", "คิวสำรอง"), ("cancelled", "ยกเลิก")], default="booked", max_length=10, verbose_name="สถานะ")),
                ("is_paid", models.BooleanField(default=False, verbose_name="ชำระเงินแล้ว")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("course", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="bookings", to="core.seatcourse")),
                ("student", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="seat_bookings", to="core.student", verbose_name="นักเรียนเดิม")),
            ],
            options={"verbose_name": "Seat Booking", "verbose_name_plural": "Seat Bookings", "ordering": ("created_at", "id")},
        ),
        migrations.AddConstraint(
            model_name="seatbooking",
            constraint=models.UniqueConstraint(fields=("course", "student"), name="uniq_seat_booking_student"),
        ),
    ]
