"""Reference numbers and confirmation emails for website enquiries."""
from . import email as mail


def reference(enquiry):
    return f"ENQ-{enquiry.id:05d}"


def send(enquiry):
    """Fixed wording only: nothing the sender typed is repeated, so the form cannot be used to send spam."""
    if not mail.configured():
        return False
    return mail.send(enquiry.email, f"We received your enquiry ({reference(enquiry)})",
                     f"Hello,\n\nThank you for contacting The Brains & Brawn Consultancy Limited. "
                     f"Your reference is {reference(enquiry)}.\n\nOur team will read your message and reply. "
                     "If you did not send it, you can ignore this email.")
