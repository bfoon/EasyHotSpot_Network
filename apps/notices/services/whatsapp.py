"""WhatsApp from the box, with the account from System › WhatsApp. send(to, text) for every feature that needs it.

CallMeBot: free, for your own people: each one switches it on from their phone and gets a key. Meta's own API: the shop's
WhatsApp Business number; outside 24 hours after somebody wrote to it, only a template Meta approved goes out, so the box
can make that template. Twilio: the same rule, with their account."""
import re

from django.db.models import F

from ..models import WhatsAppSettings
from . import phones
from .net import SendError, ask, busy, data

GRAPH = "https://graph.facebook.com"                 # no version: the newest this app may use
TEMPLATE = "ehs_box_alert"
TEMPLATE_BODY = "Message from your EasyHotSpot box: {{1}} Open the box to see more."

PRESETS = {
    "callmebot": {"name": "Free, for my own team", "icon": "bi-lightning-charge",
                  "say": "CallMeBot. Ready in 2 minutes, no account and no approval. For a few people of your own, not for customers.",
                  "steps": ["Open callmebot.com on your phone and see the bot's present WhatsApp number (it changes at times). Save it in your contacts.",
                            "Send it this message on WhatsApp: I allow callmebot to send me messages",
                            "It answers with your key. Paste it next to your name under Notifications › People.",
                            "Every person does this once with their own phone."],
                  "link": "https://www.callmebot.com/blog/free-api-whatsapp-messages/"},
    "meta": {"name": "My business number", "icon": "bi-building-check",
             "say": "WhatsApp Business, from Meta itself. Your own name and number, for any number of people. Needs a Meta business account.",
             "steps": ["On developers.facebook.com make an app of the type Business and add WhatsApp to it.",
                       "Under WhatsApp › API Setup copy the Phone number ID and the WhatsApp Business Account ID into this page.",
                       "Under Business settings › System users make a token that does not expire, with whatsapp_business_messaging and whatsapp_business_management. Paste it here.",
                       "Save, then press “Make the message template”. Meta usually approves it within minutes; from then on alerts reach everybody."],
             "link": "https://developers.facebook.com/docs/whatsapp/cloud-api/get-started"},
    "twilio": {"name": "Twilio", "icon": "bi-cloud", "say": "With a Twilio account, also to try it out with their sandbox number.",
               "steps": ["In the Twilio console copy the Account SID and the Auth Token.",
                         "Under Messaging › Try it out › WhatsApp you find the sandbox number; each phone joins it once with the word shown there.",
                         "With a number of your own, also put the Content SID of an approved template here."],
               "link": "https://console.twilio.com/"}}


def account():
    return WhatsAppSettings.get()


def ready(s=None):
    s = s or account()
    return bool(s.enabled and (s.provider == "callmebot" or s.secret_enc and s.account))


def one_line(text, limit):
    """A template's variable takes no new lines and no long gaps."""
    t = re.sub(r"\s*\n+\s*", " · ", text.strip())
    return re.sub(r"\s{2,}", " ", t)[:limit]


def send(to, text, key="", s=None):
    """One message. Raises SendError."""
    s = s or account()
    if not s.enabled:
        raise SendError("WhatsApp is not set up (System › WhatsApp).")
    n = phones.number(to, s.country)
    if not n:
        raise SendError(f"“{to}” is no phone number.")
    {"callmebot": _callmebot, "meta": _meta, "twilio": _twilio}[s.provider](s, n, text, key)
    WhatsAppSettings.objects.filter(pk=s.pk).update(sent=F("sent") + 1, last_error="")


def _callmebot(s, n, text, key):
    key = key or s.secret
    if not key:
        raise SendError("This person has no CallMeBot key yet (Notifications › People).")
    r = ask("GET", "https://api.callmebot.com/whatsapp.php", "CallMeBot", params={"source": "easyhotspot", "phone": n, "text": text[:1500], "apikey": key}, timeout=40)
    t = re.sub(r"<[^>]+>", " ", r.text or "")
    if busy(r):
        raise SendError("CallMeBot is busy.", again=True)
    if r.status_code >= 400 or re.search(r"apikey is invalid|invalid apikey|not activated|ERROR", t, re.I):
        raise SendError("CallMeBot refused it: the key belongs to another number, or this phone has not allowed the bot yet.")


def _meta(s, n, text, key):
    body = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": n}
    if s.template:
        body.update(type="template", template={"name": s.template, "language": {"code": s.language or "en"}, "components": [
            {"type": "body", "parameters": [{"type": "text", "text": one_line(text, 900)}]}]})
    else:
        body.update(type="text", text={"preview_url": False, "body": text[:4000]})
    r = ask("POST", f"{GRAPH}/{s.account}/messages", "WhatsApp (Meta)", json=body, headers={"Authorization": f"Bearer {s.secret}"})
    if r.status_code >= 400:
        raise _meta_error(r)


def _meta_error(r):
    e = data(r).get("error") or {}
    code, said = e.get("code"), str((e.get("error_data") or {}).get("details") or e.get("message") or r.status_code)
    words = {190: "Meta does not accept the token any more: make a new one that does not expire, and paste it.",
             131047: "This person has not written to your number in the last 24 hours, so Meta only lets a template through: press “Make the message template”.",
             131030: "Your number is still Meta's test number: add this phone under API Setup › To, or use your own number.",
             132001: "Meta does not know this template (or not in this language), or has not approved it yet.",
             132000: "The template must have exactly one variable.", 131026: "This number has no WhatsApp, or an old version of it.",
             100: "Meta does not know this Phone number ID, or the token may not use it.", 10: "The token may not send: it needs whatsapp_business_messaging.",
             200: "The token may not do this: it needs whatsapp_business_messaging and whatsapp_business_management.",
             131042: "Meta wants a payment method for your WhatsApp Business account."}
    return SendError(words.get(code) or f"WhatsApp refused it: {said[:200]}", again=busy(r) or code in (130429, 131056, 4, 80007))


def _twilio(s, n, text, key):
    d = {"From": f"whatsapp:{phones.number(s.sender, s.country) or s.sender}", "To": f"whatsapp:{n}"}
    if s.template:
        import json
        d.update(ContentSid=s.template, ContentVariables=json.dumps({"1": one_line(text, 900)}))
    else:
        d["Body"] = text[:1500]
    twilio_post(s, d)


def twilio_post(s, d):
    if not re.fullmatch(r"AC[0-9a-fA-F]{32}", s.account or ""):
        raise SendError("Twilio's Account SID starts with AC and has 34 characters.")
    r = ask("POST", f"https://api.twilio.com/2010-04-01/Accounts/{s.account}/Messages.json", "Twilio", data=d, auth=(s.account, s.secret))
    if r.status_code >= 400:
        e = data(r)
        words = {20003: "Twilio does not accept the Account SID and Auth Token.", 21608: "A Twilio trial account only sends to numbers you verified there.",
                 63016: "Outside 24 hours after their last message WhatsApp only takes a template: put its Content SID here.",
                 63015: "This phone has not joined the Twilio sandbox yet.", 21211: "Twilio says this is no valid number.",
                 21408: "Twilio may not send to this country: allow it under Messaging › Geo permissions."}
        raise SendError(words.get(e.get("code")) or f"Twilio refused it: {str(e.get('message') or r.status_code)[:200]}", again=busy(r))


def make_template(s):
    """Ask Meta for the one template the box needs. → what to tell"""
    if s.provider != "meta" or not s.business or not s.secret_enc:
        raise SendError("Fill in the WhatsApp Business Account ID and the token first, and save.")
    head = {"Authorization": f"Bearer {s.secret}"}
    r = ask("GET", f"{GRAPH}/{s.business}/message_templates", "WhatsApp (Meta)", params={"name": TEMPLATE, "fields": "name,status,language"}, headers=head)
    if r.status_code >= 400:
        raise _meta_error(r)
    have = next((t for t in data(r).get("data") or [] if t.get("name") == TEMPLATE), None)
    if have is None:
        r = ask("POST", f"{GRAPH}/{s.business}/message_templates", "WhatsApp (Meta)", headers=head, json={
            "name": TEMPLATE, "language": "en", "category": "UTILITY", "components": [
                {"type": "BODY", "text": TEMPLATE_BODY, "example": {"body_text": [["The internet line fibre is down."]]}}]})
        if r.status_code >= 400:
            raise _meta_error(r)
        have = {"status": data(r).get("status") or "PENDING", "language": "en"}
    if have["status"] == "APPROVED":
        s.template, s.language = TEMPLATE, have.get("language") or "en"
        s.save(update_fields=["template", "language", "updated"])
        return True, "Meta approved the template: alerts now reach everybody, at any time."
    if have["status"] == "REJECTED":
        return False, "Meta rejected the template. Make one of your own in WhatsApp Manager, with one variable, and type its name here."
    return False, "Meta is looking at the template. Press this again in a few minutes."
