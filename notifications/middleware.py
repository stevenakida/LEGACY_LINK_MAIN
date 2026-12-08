"""Lets already-installed Android apps register for push over HTTPS.

The Android app (PushTokenSender.kt, app versions before the fix) POSTs to
/push/register-device/ from native code with the WebView's session cookie
and a valid X-CSRFToken header, but no Referer or Origin header. On HTTPS,
Django's CsrfViewMiddleware rejects any POST without one of those
("Referer checking failed - no Referer"), so no production device was ever
registered for push.

For that single path only, when the request is HTTPS, carries an
X-CSRFToken header, and has neither Referer nor Origin, this stamps the
request with our own Origin. CsrfViewMiddleware still runs afterwards and
still requires the header token to match the csrftoken cookie, which a
cross-site attacker can neither read nor set, so the token check (the real
CSRF defence) is unchanged. Browsers always send Origin on cross-site
POSTs, so they never reach this branch.

Newer app versions send Origin themselves; this shim can be removed once
old installs have updated. Must sit before CsrfViewMiddleware.
"""

PUSH_REGISTER_PATH = '/push/register-device/'


class PushRegisterOriginShim:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        meta = request.META
        if (
            request.path == PUSH_REGISTER_PATH
            and request.method == 'POST'
            and request.is_secure()
            and meta.get('HTTP_X_CSRFTOKEN')
            and not meta.get('HTTP_REFERER')
            and not meta.get('HTTP_ORIGIN')
        ):
            meta['HTTP_ORIGIN'] = f'https://{request.get_host()}'
        return self.get_response(request)
