"""Public pages of EasyOffice: answering forms (/f/form/<token>/).
Anyone with the link or the QR; no account unless the form asks."""
from .forms import public_urlpatterns

urlpatterns = public_urlpatterns
