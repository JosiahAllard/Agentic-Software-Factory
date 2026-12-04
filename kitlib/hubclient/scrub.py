"""kitlib.hubclient.scrub: text with no `user:password@` of a URL in it (the hub tool and the
server print their lines through it)."""
import re

# the user and password part of a URL: everything between `://` and the last `@` of its host
# part. A quote does not end it (a password may hold `'`); a space, `"`, `<` and `>` do. So in
# `'https://h','x@y'` (a URL with no user part, then other text with an `@` and no space or
# `/` before it) what stands between is lost: too much is taken out, never a password left
# in. No rule here tells that text from a password that holds `','`.
_USERINFO = re.compile(r'(?<=://)[^/?#\s"<>]*@')


def scrub(text):
    """`text` without the `user:password@` part of any URL in it. git's own words may quote a
    remote URL, and a remote URL may carry a token: nothing shown or logged here keeps one."""
    return _USERINFO.sub('', str(text))
