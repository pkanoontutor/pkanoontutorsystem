import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0121_admin_tool_seat_card"),
    ]

    operations = [
        migrations.AddField(
            model_name="tutorpayrollentry",
            name="schedule_sent_at",
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name="ส่งจากตารางสอนเมื่อ"),
        ),
        migrations.AddField(
            model_name="tutorpayrollentry",
            name="online_sent_at",
            field=models.DateTimeField(blank=True, editable=False, null=True, verbose_name="ส่งจากตารางออนไลน์เมื่อ"),
        ),
        migrations.CreateModel(
            name="TutorDayAvailability",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("date", models.DateField(verbose_name="วันที่")),
                ("slots", models.CharField(blank=True, max_length=40, verbose_name="คาบที่ว่าง")),
                ("tutor", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="day_availabilities", to="core.teachingtutor", verbose_name="ติวเตอร์")),
            ],
            options={
                "verbose_name": "Tutor Day Availability",
                "verbose_name_plural": "Tutor Day Availabilities",
                "ordering": ("-date", "tutor__name"),
            },
        ),
        migrations.AddConstraint(
            model_name="tutordayavailability",
            constraint=models.UniqueConstraint(fields=("date", "tutor"), name="uniq_tutor_day_availability"),
        ),
    ]
