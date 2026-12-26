import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0124_admission_link"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="StarSpend",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("title", models.CharField(max_length=200, verbose_name="กิจกรรม")),
                ("spend_date", models.DateField(verbose_name="วันที่กิจกรรม")),
                ("class_ids", models.CharField(blank=True, max_length=500, verbose_name="เฉพาะห้อง (id คั่นด้วย ,)")),
                ("student_count", models.PositiveIntegerField(default=0, verbose_name="จำนวนนักเรียน")),
                ("star_count", models.PositiveIntegerField(default=0, verbose_name="จำนวนดาวที่ใช้")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("undone_at", models.DateTimeField(blank=True, null=True, verbose_name="ยกเลิกเมื่อ")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("-created_at",)},
        ),
        migrations.AddField(
            model_name="homeworkstar",
            name="spend",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="stars", to="core.starspend", verbose_name="ใช้ในกิจกรรม"),
        ),
    ]
