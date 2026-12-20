"""The file server chat makes a sound for new messages (TapTap K, 20 Dec 2026): every page of the box learns the
newest message through the page feed (/bg/feed/), so it can chime and show a toast; muted chats and your own
messages never do; the scripts are on every page."""
from django.contrib.auth import get_user_model
from django.core.cache import cache

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.files.models import ChatMember
from apps.files.services import chat

from .test_files import Base

U = get_user_model()


class ChatSoundTests(Base):
    def feed(self, u):
        cache.clear()
        r = self.as_(u).get("/bg/feed/", HTTP_ACCEPT="application/json")
        self.assertEqual(r.status_code, 200)
        return r.json()["chat"]

    def test_the_feed_tells_every_page_of_a_new_message(self):
        self.assertEqual(self.feed(self.awa), {"unread": 0, "last": "", "chat": "", "title": "", "sender": "", "text": ""})
        c = chat.direct(self.lamin, self.awa)
        m = chat.send(self.lamin, c, "Hello Awa, the invoice is ready")
        got = self.feed(self.awa)
        self.assertEqual((got["unread"], got["chat"], got["title"], got["sender"]), (1, str(c.pk), "Lamin", "Lamin"))
        self.assertEqual(got["last"], m.created.isoformat())        # the same time the chat page keys its chime on
        self.assertEqual(got["text"], "Hello Awa, the invoice is ready")
        self.assertEqual(self.feed(self.lamin)["last"], "")          # your own messages make no sound
        g = chat.group(self.boss, "Office", [self.awa, self.lamin])
        chat.send(self.boss, g, "Meeting at 10")
        got = self.feed(self.awa)
        self.assertEqual((got["title"], got["sender"], got["unread"]), ("Office", "boss", 3))   # a group: its name (+ "made the group")

    def test_muted_chats_are_silent(self):
        c = chat.direct(self.lamin, self.awa)
        ChatMember.objects.filter(conversation=c, user=self.awa).update(muted=True)
        chat.send(self.lamin, c, "psst")
        got = self.feed(self.awa)
        self.assertEqual((got["last"], got["unread"]), ("", 0))

    def test_only_for_people_with_chat(self):
        viewer = U.objects.create_user("look", password="pw-pw-pw-pw")
        self.assertIsNone(self.feed(viewer))                         # not a file server person
        Module.objects.filter(key="files").update(enabled=False)
        invalidate()
        self.assertIsNone(self.feed(self.awa))                       # the file server is off

    def test_the_sound_scripts_are_on_every_page(self):
        page = self.as_(self.awa).get("/files/chat/")
        self.assertContains(page, "js/ehs-chime.js")
        self.assertContains(page, "js/ehs-bg.js")
        self.assertContains(self.as_(self.boss).get("/"), "js/ehs-chime.js")
        anon = self.client_class().get("/login/")
        self.assertNotContains(anon, "js/ehs-chime.js")
