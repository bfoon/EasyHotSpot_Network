

class WanTextFieldsTests(__import__("django.test").test.TestCase):
    def test_a_field_the_form_left_out_is_saved_empty(self):
        """Adding a DHCP WAN crashed: pppoe_parent came as None (null value in column "pppoe_parent")."""
        from apps.network.models import WanLink
        w = WanLink(name="backup link", iface="wlp2s0", proto="dhcp")
        w.pppoe_parent = None
        w.save()
        w.refresh_from_db()
        self.assertEqual(w.pppoe_parent, "")
