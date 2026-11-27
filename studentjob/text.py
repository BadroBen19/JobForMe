import hashlib
import re
import unicodedata
from html.parser import HTMLParser


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fragments = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag in ("p", "li", "div", "br", "h2", "h3", "tr"):
            self.fragments.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        if tag in ("p", "li", "div"):
            self.fragments.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.fragments.append(data)


def clean(s):
    parser = PlainText()
    parser.feed(s or "")
    parser.close()
    value = "".join(parser.fragments)
    value = "".join(c for c in value if c in "\n\t" or unicodedata.category(c)[0] != "C")
    return "\n".join(v for line in value.splitlines() if (v := " ".join(line.split())))


def norm(value):
    text = unicodedata.normalize("NFKD", value or "").casefold().replace("œ", "oe")
    return " ".join(
        re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c)))
    )


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()
