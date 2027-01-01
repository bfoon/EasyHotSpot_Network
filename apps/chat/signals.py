"""Whatever writes a message, in the browser, in a program or in the app: everybody's phone hears it."""
import datetime

from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.files.models import ChatMember, Message

from . import line


def members(chat_id):
    return list(ChatMember.objects.filter(conversation=chat_id, left_at=None).values_list("user_id", flat=True))


@receiver(post_save, sender=Message, dispatch_uid="chat.message")
def message(sender, instance, created, raw=False, **_):
    if raw:
        return
    if created and instance.kind != "system":
        from .models import More, Room
        r = Room.objects.filter(chat=instance.conversation_id).only("vanish").first()
        if r and r.vanish:
            More.objects.get_or_create(message=instance, defaults={"ends": instance.created + datetime.timedelta(seconds=r.vanish)})
    line.ring(members(instance.conversation_id), k="m", c=str(instance.conversation_id), m=str(instance.pk), new=created, by=instance.sender_id or 0)


def told_read(user, c, at):
    """The ticks of the others, and this person's other devices."""
    from .models import Me
    hidden = Me.objects.filter(user=user, receipts=False).exists()
    line.ring([user.pk] if hidden else members(c.pk), k="r", c=str(c.pk), u=user.pk, at=at.isoformat())
