"""
RouterOS API wire protocol (the one MikroTik serves on TCP 8728) — server side.

A sentence is a list of words ending with an empty word; each word is prefixed
by a variable-length length.  Replies: !re (one row), !done, !trap, !fatal;
every reply echoes the request's .tag.
"""


def encode_length(n):
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return (n | 0x8000).to_bytes(2, "big")
    if n < 0x200000:
        return (n | 0xC00000).to_bytes(3, "big")
    if n < 0x10000000:
        return (n | 0xE0000000).to_bytes(4, "big")
    return b"\xf0" + n.to_bytes(4, "big")


def encode_word(word):
    if isinstance(word, str):
        word = word.encode("utf-8", "replace")
    return encode_length(len(word)) + word


def encode_sentence(words):
    return b"".join(encode_word(w) for w in words) + b"\x00"


class Reader:
    def __init__(self, sock):
        self.sock = sock

    def _exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("closed")
            buf += chunk
        return buf

    def _length(self):
        b = self._exact(1)[0]
        if b < 0x80:
            return b
        if b < 0xC0:
            return ((b & 0x3F) << 8) | self._exact(1)[0]
        if b < 0xE0:
            return ((b & 0x1F) << 16) | int.from_bytes(self._exact(2), "big")
        if b < 0xF0:
            return ((b & 0x0F) << 24) | int.from_bytes(self._exact(3), "big")
        return int.from_bytes(self._exact(4), "big")

    def sentence(self):
        words = []
        while True:
            n = self._length()
            if n == 0:
                return words
            if n > 4 * 1024 * 1024:
                raise ConnectionError("word too long")
            words.append(self._exact(n).decode("utf-8", "replace"))


class Command:
    """Parsed request: path + verb, =attributes, ?queries, .tag, .proplist."""

    def __init__(self, words):
        self.raw = words
        head = words[0] if words else ""
        self.path, _, self.verb = head.rpartition("/")
        self.path = self.path or "/"
        self.attrs, self.queries, self.tag, self.proplist = {}, [], None, None
        for w in words[1:]:
            if w.startswith("=.proplist="):
                self.proplist = [p for p in w[11:].split(",") if p]
            elif w.startswith("="):
                k, sep, v = w[1:].partition("=")
                self.attrs[k] = v if sep else ""
            elif w.startswith("?"):
                self.queries.append(w[1:])
            elif w.startswith(".tag="):
                self.tag = w[5:]
            elif w.startswith(".proplist="):
                self.proplist = [p for p in w[10:].split(",") if p]

    def matches(self, row):
        """Supports ?k=v, ?k (has), ?-k (has not), ?>k=v, ?<k=v and the ?#| / ?#& / ?#! stack ops."""
        if not self.queries:
            return True
        stack = []
        for q in self.queries:
            if q.startswith("#"):
                for op in q[1:]:
                    if op == "!" and stack:
                        stack.append(not stack.pop())
                    elif op in "|&" and len(stack) >= 2:
                        b, a = stack.pop(), stack.pop()
                        stack.append((a or b) if op == "|" else (a and b))
                    elif op.isdigit() and int(op) < len(stack):
                        stack.append(stack[-1 - int(op)])
                continue
            if q.startswith("-"):
                stack.append(q[1:] not in row)
            elif q.startswith(">") or q.startswith("<"):
                k, _, v = q[1:].partition("=")
                try:
                    a, b = float(row.get(k, 0) or 0), float(v)
                    stack.append(a > b if q[0] == ">" else a < b)
                except ValueError:
                    stack.append(False)
            elif "=" in q:
                k, _, v = q.partition("=")
                stack.append(str(row.get(k, "")) == v)
            else:
                stack.append(q in row)
        return all(stack)


class Trap(Exception):
    def __init__(self, message, category=None):
        super().__init__(message)
        self.message, self.category = message, category
