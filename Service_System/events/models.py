from django.conf import settings
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

from .media import discard_files


class EventKey(models.Model):
    """Retained after expiry so late deliveries cannot recreate an event."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    event_id = models.UUIDField()
    retired = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "event_id"], name="unique_owner_event")
        ]


class EventQuerySet(models.QuerySet):
    def visible_to(self, user):
        return self.filter(key__owner=user, expires_at__gt=timezone.now()).select_related("key")


class Event(models.Model):
    key = models.OneToOneField(EventKey, primary_key=True, on_delete=models.CASCADE)
    title = models.CharField(max_length=200)
    zone_name = models.CharField(max_length=100)
    target_class = models.CharField(max_length=80)
    first_detected_at = models.DateTimeField()
    last_detected_at = models.DateTimeField()
    detected_ms = models.PositiveBigIntegerField()
    clip_duration_ms = models.PositiveBigIntegerField()
    registered_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)
    payload_digest = models.CharField(max_length=64)

    objects = EventQuerySet.as_manager()

    class Meta:
        ordering = ["-first_detected_at", "-pk"]


@receiver(post_delete, sender=Event)
def retire_deleted_event(sender, instance, using, **kwargs):
    # ORM deletions (including account deletion through admin) also retire the ID.
    key = instance.key
    EventKey.objects.using(using).filter(pk=key.pk).update(retired=True)
    cleanup_after_commit(key, using)


@receiver(post_delete, sender=EventKey)
def discard_deleted_reservation(sender, instance, using, **kwargs):
    # A deleted account may have had a partial upload and no published Event.
    cleanup_after_commit(instance, using)


def cleanup_after_commit(key, using):
    transaction.on_commit(lambda: discard_files(key), using=using)
