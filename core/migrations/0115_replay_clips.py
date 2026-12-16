import django.core.validators
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0114_admin_tool_replay_card"),
    ]

    operations = [
        migrations.AddField(
            model_name="replaylesson", name="planned_clips",
            field=models.PositiveIntegerField(default=3, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(50)], verbose_name="จำนวนคลิปทั้งหมดที่จะใส่"),
        ),
        migrations.AddField(
            model_name="replaylesson", name="deduct_sessions",
            field=models.PositiveIntegerField(default=1, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(20)], verbose_name="หักทั้งหมดกี่ครั้ง (ครั้งเดียวตอนเข้าดูครั้งแรก)"),
        ),
        migrations.AddField(
            model_name="replayview", name="sessions_deducted",
            field=models.PositiveIntegerField(default=1, verbose_name="จำนวนครั้งที่หัก"),
        ),
        migrations.AlterField(model_name="replaylesson", name="video1", field=models.CharField(blank=True, max_length=255, verbose_name="ลิงก์ YouTube 1")),
        migrations.AlterField(model_name="replaylesson", name="video2", field=models.CharField(blank=True, max_length=255, verbose_name="ลิงก์ YouTube 2")),
        migrations.AlterField(model_name="replaylesson", name="video3", field=models.CharField(blank=True, max_length=255, verbose_name="ลิงก์ YouTube 3")),
        migrations.CreateModel(
            name="ReplayClip",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("position", models.PositiveIntegerField(verbose_name="คลิปที่")),
                ("title", models.CharField(blank=True, max_length=120, verbose_name="ชื่อคลิป")),
                ("url", models.CharField(max_length=255, verbose_name="ลิงก์ YouTube")),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now, verbose_name="วันที่ใส่คลิป")),
                ("lesson", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="clips", to="core.replaylesson")),
            ],
            options={"verbose_name": "Replay Clip", "verbose_name_plural": "Replay Clips", "ordering": ("position",)},
        ),
        migrations.AddConstraint(
            model_name="replayclip",
            constraint=models.UniqueConstraint(fields=("lesson", "position"), name="uniq_replay_clip_position"),
        ),
    ]
