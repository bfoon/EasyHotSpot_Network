def qr(text):
    """A QR code as a picture for a page."""
    from apps.link.views import qr_data_uri
    return qr_data_uri(text, 5)
